"""기존 평가 세트의 로컬 질답과 별도 채점. VM과 로컬 PC는 같은 기록을 읽는다."""

import platform
import shutil
import subprocess
from argparse import ArgumentParser
from pathlib import Path

from src.common.local_vlm import QWEN_MODEL
from src.common.logging_utils import configure_logging
from src.data_pipeline.config import load_config as load_data_config
from src.rag.config import load_config as load_rag_config

from .config import load_config
from .execution import inspect_index
from .kure import validate_inputs
from .results import load_answers, load_json, load_snapshot, save_json


def vm_status(root: Path) -> dict:
    """VM의 GPU 상태와 파일시스템 여유를 읽는다."""
    import psutil

    def nvidia(fields):
        return (
            subprocess.check_output(
                [
                    "nvidia-smi",
                    f"--query-gpu={fields}",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=10,
            )
            .strip()
            .split(", ")
        )

    name, driver, total, used, utilization = nvidia(
        "name,driver_version,memory.total,memory.used,utilization.gpu"
    )
    return {
        "platform": platform.platform(),
        "gpu": name,
        "driver": driver,
        "gpu_total_mib": int(total),
        "gpu_used_mib": int(used),
        "gpu_utilization": int(utilization),
        "disk_free_bytes": shutil.disk_usage(root).free,
        "ram_total_bytes": psutil.virtual_memory().total,
        "ram_available_bytes": psutil.virtual_memory().available,
    }


def verify_local_events(events, endpoint: str):
    """발신 기록과 응답 기록을 대조해 로컬 질답에서 외부 API 혼입을 검출한다."""
    requests = [e for e in events if e["event"] == "local_vlm_request"]
    replies = [e for e in events if e["event"] == "local_vlm_response"]
    usage = [e for e in events if e["event"] == "token_usage"]
    if any(e["endpoint"] != endpoint for e in requests + replies):
        raise ValueError("로컬 모델 주소와 다른 요청이 있습니다.")
    if any(e["api"] != "chat.completions" or e["model"] != QWEN_MODEL for e in usage):
        raise ValueError("질답에 로컬 모델 이외의 호출이 기록됐습니다.")
    if len(replies) != len(requests) or any(e["status"] != 200 for e in replies):
        raise ValueError("로컬 모델의 요청과 응답이 일치하지 않습니다.")
    if len(usage) != len(requests):
        raise ValueError("모델 사용량에 대응하는 로컬 호출 기록이 없습니다.")
    return len(requests)


def run_local(config, rag, dialogues, directory):
    """로컬 질답을 실행하고 실제 호출 경로 및 실패를 저장한다."""
    from .agent import run_agent_experiment

    record = directory / "runs.json"
    ids = load_json(record) if record.exists() else {}
    checks = []
    for scope, path in (("independent", None), ("dialogues", dialogues)):
        if scope not in ids:
            run = run_agent_experiment(config, dialogue_path=path, progress=print)
            ids[scope] = {"experiment_id": run.name}
            save_json(record, ids)
        run = config.output_directory / ids[scope]["experiment_id"]
        for row in load_answers(run).to_dict(orient="records"):
            try:
                calls = verify_local_events(
                    row["events"], rag.generation.local_endpoint
                )
                error = None
            except ValueError as exc:
                calls, error = None, str(exc)
            checks.append(
                {
                    "set": scope,
                    "question_id": row["question_id"],
                    "status": row["status"],
                    "local_requests": calls,
                    "error": error,
                }
            )
    save_json(directory / "local_calls.json", checks)
    if any(row["error"] for row in checks):
        raise ValueError("로컬 요청 검증 실패. local_calls.json을 확인하세요.")


def verify_snapshots(config, directory):
    """API 호출 없이 두 세트의 채점 입력을 재구성하고 검색 지표를 저장한다."""
    from .agent import load_dialogues
    from .answer import _judge_input
    from .prompts import load_rubric
    from .retrieval import evaluate_retrieval

    ids = load_json(directory / "runs.json")
    checks = load_json(directory / "local_calls.json")
    if len(checks) != 57 or any(row["error"] for row in checks):
        raise ValueError("로컬 질답 검증 기록을 확인하세요.")
    if set(ids) != {"independent", "dialogues"}:
        raise ValueError("독립 문항과 대화 기록이 모두 필요합니다.")
    load_rubric()
    for scope, expected in (("independent", 30), ("dialogues", 27)):
        run = config.output_directory / ids[scope]["experiment_id"]
        manifest, questions, answers, documents = load_snapshot(run)
        rag = manifest["settings"]["rag"]
        if rag["generation"]["model"] != QWEN_MODEL:
            raise ValueError("저장된 모델이 Qwen과 다릅니다.")
        if len(questions) != expected or len(answers) != expected:
            raise ValueError(f"{scope} 문항 수가 맞지 않습니다.")
        if manifest["status"] != "completed" or any(
            value is None for value in manifest["images"].values()
        ):
            raise ValueError("실행이 미완료됐거나 이미지가 누락됐습니다.")
        if scope == "dialogues":
            # 원본 스냅샷을 보존하고, 같은 질문의 수정된 근거만 평가에 사용한다.
            revised, _, _ = load_dialogues(
                config.questions_path.with_name("agent_questions_v2.json"),
                documents.reset_index().to_dict(orient="records"),
            )
            if not revised[["question_id", "question"]].equals(
                questions[["question_id", "question"]]
            ):
                raise ValueError("저장한 대화와 현재 질문 ID 또는 원문이 다릅니다.")
            questions = revised
            save_json(
                directory / "dialogues_questions.json",
                questions.to_dict(orient="records"),
            )
        rows = answers.set_index("question_id").to_dict(orient="index")
        ready = 0
        for question in questions.to_dict(orient="records"):
            answer = rows[question["question_id"]]
            verify_local_events(answer["events"], rag["generation"]["local_endpoint"])
            if answer["status"] == "completed" and answer["answer"]:
                _judge_input(question, answer, documents, run)
                ready += 1
        metrics = evaluate_retrieval(questions, answers, documents, ks=(1, 3, 10))
        save_json(directory / f"{scope}_retrieval.json", metrics)
        print(f"{scope} 채점 입력 {ready}/{expected}건 확인")
    return ids


def score_local(config, directory):
    """저장된 로컬 질답만 채점한다. 완료한 세트는 다시 보내지 않는다."""
    from dotenv import load_dotenv

    from .pipeline import evaluate_experiment

    ids = verify_snapshots(config, directory)
    load_dotenv(config.project_root / ".env", override=False)
    for scope, info in ids.items():
        if "evaluation_id" in info:
            continue
        run = config.output_directory / info["experiment_id"]
        evaluation = evaluate_experiment(
            run,
            model=config.judge_model,
            questions_path=directory / "dialogues_questions.json"
            if scope == "dialogues"
            else None,
            progress=print,
        )
        info["evaluation_id"] = evaluation.name
        save_json(directory / "runs.json", ids)


def main():
    parser = ArgumentParser(description="로컬 멀티모달 에이전트 검증")
    parser.add_argument("stage", choices=("status", "run", "verify", "score"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    config = load_config("configs/evaluation_local_vlm.yaml", project_root=root)
    rag = load_rag_config(config.rag_config_path, project_root=root)
    if not rag.generation.local_endpoint:
        raise ValueError("로컬 모델 주소를 지정하세요.")
    directory = config.output_directory / "local_vlm"
    configure_logging(root / "artifacts/logs/local_vlm.jsonl", logger_name="src")
    if args.stage == "status":
        status = vm_status(root)
        print(status)
        save_json(directory / "vm_status.json", status)
        return
    if args.stage == "verify":
        verify_snapshots(config, directory)
        return
    if args.stage == "score":
        score_local(config, directory)
        return
    data = load_data_config("configs/data_pipeline_kure.yaml", project_root=root)
    documents, dialogues, _ = validate_inputs(config, data, rag)
    inspect_index(rag, documents)
    run_local(config, rag, dialogues, directory)


if __name__ == "__main__":
    main()
