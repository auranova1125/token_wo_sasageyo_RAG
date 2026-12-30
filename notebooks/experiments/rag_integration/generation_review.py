"""저장된 검색 결과를 고정한 답변 생성·인용 검수 비교 실험."""

from pathlib import Path
from time import perf_counter

from dotenv import load_dotenv
from openai import OpenAI

from src.common.logging_utils import capture_events, log_run, summarize_token_usage
from src.evaluation.answer import judge_answer
from src.evaluation.prompts import JUDGE_SYSTEM_PROMPT, load_rubric
from src.evaluation.results import fingerprint, load_json, load_snapshot, save_json
from src.rag.config import load_config
from src.rag.generation import create_model, generate_answer
from src.rag.prompts import SYSTEM_PROMPT
from src.rag.prompts import TRIAL_PROMPT as PROMPT
from src.rag.prompts import TRIAL_VERSION as PROMPT_VERSION
from src.rag.schemas import RagContext

from .citation_review_v1 import REVIEW_PROMPT, REVIEW_VERSION, review_citations

SOURCE = Path("artifacts/experiments/261231_0033_00d61769")
BASELINE = SOURCE / "evaluations/5b5580f0"
OUTPUT = Path("artifacts/experiments/generation_review/v5")


def replay(row, model, *, draft=None):
    """검색을 재실행하지 않고 저장한 텍스트·이미지와 출처를 그대로 사용한다."""
    context = RagContext(**row["context"])
    question = row["question"]
    stage = "draft" if draft is None else "review"
    started = perf_counter()
    with (
        capture_events() as events,
        log_run(__name__, stage, question_id=row["question_id"]),
    ):
        if draft is None:
            answer = generate_answer(
                question,
                context,
                model=model,
                prompt_version=PROMPT_VERSION,
            )
        else:
            answer = review_citations(question, context, draft, model=model)
    usages = [event["usage"] for event in events if event["event"] == "token_usage"]
    return {
        "answer": answer,
        "elapsed_seconds": round(perf_counter() - started, 3),
        **summarize_token_usage(usages),
        "events": events,
    }


def run(output=OUTPUT):
    """답변·검수·채점을 문항별로 저장한다. 같은 설정으로 재개할 때 완료 건은 재사용한다."""
    manifest, questions, runs, docs = load_snapshot(SOURCE)
    baseline = load_json(BASELINE / "manifest.json")
    config = load_config("configs/rag.yaml", project_root=Path.cwd())
    assert manifest["system_prompt"] == SYSTEM_PROMPT
    assert (
        baseline["system_prompt"] == JUDGE_SYSTEM_PROMPT
        and baseline["rubric"] == load_rubric()
    )
    assert baseline["dataset_sha256"] == manifest["dataset_sha256"]
    rows = runs.set_index("question_id").to_dict("index")
    questions = questions.set_index("question_id", drop=False).to_dict("index")
    grades = {r["question_id"]: r for r in load_json(BASELINE / "evaluations.json")}
    assert rows.keys() == questions.keys() == grades.keys()
    assert all(r["status"] == "completed" for r in grades.values())
    settings = {
        "source": str(SOURCE),
        "evaluation": str(BASELINE),
        "model": config.generation.model,
        "prompt_version": PROMPT_VERSION,
        "prompt": PROMPT,
        "review_version": REVIEW_VERSION,
        "review_prompt": REVIEW_PROMPT,
        "judge_model": baseline["model"],
        "source_hash": fingerprint(rows),
        "grade_hash": fingerprint(grades),
    }
    path = output / "manifest.json"
    if path.exists() and load_json(path) != settings:
        raise ValueError("실험 설정이 달라졌습니다. 새 결과 폴더를 지정하세요.")
    save_json(path, settings)
    load_dotenv()
    with OpenAI(timeout=90, max_retries=2) as client:
        model = create_model(config.generation, client=client)
        for qid, row in rows.items():
            row["question_id"] = qid
            file = output / f"{qid}.json"
            case = (
                load_json(file)
                if file.exists()
                else {
                    "question_id": qid,
                    "question": row["question"],
                    "baseline": row["answer"],
                    "baseline_grade": grades[qid]["judgment"],
                }
            )
            for stage in ("draft", "review"):
                if stage in case:
                    continue
                draft = case["draft"]["answer"] if stage == "review" else None
                case[stage] = replay(row, model, draft=draft)
                save_json(file, case)
            for stage in ("draft", "review"):
                trial = case[stage]
                if "grade" in trial:
                    continue
                if stage == "review" and trial["answer"] == case["draft"]["answer"]:
                    trial["grade"] = case["draft"]["grade"]
                    trial["reused_grade"] = True
                else:
                    record = {
                        "expected_behaviors": questions[qid]["expected_behaviors"]
                    }
                    judge_answer(
                        record,
                        questions[qid],
                        {**row, "answer": trial["answer"]},
                        docs,
                        SOURCE,
                        client=client,
                        model=baseline["model"],
                        instructions=JUDGE_SYSTEM_PROMPT + "\n" + load_rubric(),
                    )
                    if record["status"] != "completed":
                        raise RuntimeError(f"{qid} 채점 실패: {record['error']}")
                    trial["grade"] = record["judgment"]
                    trial["judge_tokens"] = record["total_tokens"]
                save_json(file, case)
            print(
                qid,
                "검수 후 변경" if not case["review"].get("reused_grade") else "유지",
                flush=True,
            )


def review_previous_errors(output=OUTPUT):
    """기존 오인용 두 건에 검수만 실행하고 별도 기록한다. 30문항 점수에는 합치지 않는다."""
    settings = load_json(output / "manifest.json")
    _, _, runs, _ = load_snapshot(SOURCE)
    rows = runs.set_index("question_id").to_dict("index")
    assert settings["source_hash"] == fingerprint(rows)
    assert settings["review_prompt"] == REVIEW_PROMPT
    config = load_config("configs/rag.yaml", project_root=Path.cwd())
    assert settings["model"] == config.generation.model
    load_dotenv()
    with OpenAI(timeout=90, max_retries=2) as client:
        model = create_model(config.generation, client=client)
        for qid in ("Q13", "Q16"):
            path = output / "previous_errors" / f"{qid}.json"
            if not path.exists():
                row = {**rows[qid], "question_id": qid}
                save_json(path, replay(row, model, draft=row["answer"]))
            result = load_json(path)
            print(qid, result["events"][-1]["changes"])


if __name__ == "__main__":
    run()
