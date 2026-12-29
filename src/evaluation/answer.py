"""저장된 답변을 동일 기준으로 사람이 검토하거나 모델로 채점한다."""

import base64
import json
import logging
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter

import pandas as pd
from openai import OpenAI
from PIL import Image

from src.common.logging_utils import (
    capture_events,
    log_event,
    log_run,
    summarize_token_usage,
)

from .prompts import JUDGE_PROMPT_VERSION, JUDGE_SYSTEM_PROMPT, load_rubric
from .reports import write_automatic_report
from .results import create_evaluation, load_snapshot, save_json, update_manifest
from .schemas import CRITERIA, AnswerJudgment


def create_human_reviews(
    experiment_directory: str | Path, *, question_ids=None
) -> pd.DataFrame:
    """완료된 답변의 사람 평가 입력표를 반환한다. 빈 점수·이유는 미검토 상태다."""
    _, questions, runs, _ = load_snapshot(experiment_directory)
    selected = _select_questions(questions, question_ids)
    completed = runs.loc[runs["status"].eq("completed"), "question_id"]
    rows = [
        {
            "question_id": question["question_id"],
            "question": question["question"],
            "criterion": criterion,
            "score": None,
            "reason": "",
            "evidence": [],
            "issues": [],
            "observed_behavior": "",
        }
        for question in selected.to_dict(orient="records")
        if question["question_id"] in set(completed)
        for criterion in CRITERIA
    ]
    return pd.DataFrame(
        rows,
        columns=[
            "question_id",
            "question",
            "criterion",
            "score",
            "reason",
            "evidence",
            "issues",
            "observed_behavior",
        ],
    )


def _select_questions(questions: pd.DataFrame, question_ids) -> pd.DataFrame:
    if question_ids is None:
        return questions
    unknown = set(question_ids) - set(questions["question_id"])
    if unknown:
        raise ValueError(f"없는 질문 ID: {sorted(unknown)}")
    return questions.loc[questions["question_id"].isin(question_ids)]


def _evaluation_manifest(manifest, kind, **details):
    return {
        "experiment_id": manifest["experiment_id"],
        "dataset_sha256": manifest["dataset_sha256"],
        "corpus_sha256": manifest["corpus_sha256"],
        "kind": kind,
        **details,
    }


def save_human_reviews(
    experiment_directory: str | Path, reviews: pd.DataFrame, *, reviewer: str
) -> Path:
    """검토한 질문의 다섯 항목을 검증하고 새 사람 평가 폴더에 저장한다."""
    if not reviewer.strip():
        raise ValueError("평가자 이름이 필요합니다.")
    manifest, questions, runs, _ = load_snapshot(experiment_directory)
    if reviews.empty or not {
        "question_id",
        "criterion",
        "score",
        "reason",
        "evidence",
        "issues",
        "observed_behavior",
    }.issubset(reviews.columns):
        raise ValueError("사람 평가 입력표가 비었거나 필수 컬럼이 없습니다.")
    _select_questions(questions, reviews["question_id"].tolist())
    completed = set(runs.loc[runs["status"].eq("completed"), "question_id"])
    records = []
    for question_id, group in reviews.groupby("question_id", sort=False):
        if group["score"].isna().all() and group["reason"].eq("").all():
            continue
        if question_id not in completed:
            raise ValueError(f"{question_id}: 실행 완료된 답변만 평가할 수 있습니다.")
        behaviors = group["observed_behavior"].unique()
        if len(behaviors) != 1:
            raise ValueError(
                f"{question_id}: 관찰한 응답 행동은 질문 내에서 같아야 합니다."
            )
        criteria = (
            group[["criterion", "score", "reason", "evidence", "issues"]]
            .astype(object)
            .where(
                group[["criterion", "score", "reason", "evidence", "issues"]].notna(),
                None,
            )
            .to_dict(orient="records")
        )
        judgment = AnswerJudgment.model_validate(
            {"observed_behavior": behaviors[0], "criteria": criteria}
        )
        records.append(
            {
                "question_id": question_id,
                "status": "completed",
                "judgment": judgment.model_dump(),
                "error": None,
            }
        )
    if not records:
        raise ValueError("저장할 검토 완료 질문이 없습니다.")
    directory = create_evaluation(experiment_directory, "human")
    save_json(
        directory / "manifest.json",
        _evaluation_manifest(
            manifest, "human", reviewer=reviewer, rubric=load_rubric()
        ),
    )
    save_json(directory / "cases.json", records)
    return directory


def _judge_input(question, run, documents, directory: Path):
    evidence, gold_images = [], []
    for group in question["evidence_groups"]:
        for reference in group["alternatives"]:
            document = documents.loc[reference["document_id"]]
            if reference["kind"] == "metadata":
                evidence.append(
                    {**reference, "value": document["metadata"][reference["field"]]}
                )
                continue
            block = next(
                block
                for block in document["blocks"]
                if block["block_id"] == reference["block_id"]
            )
            if reference["kind"] == "block":
                evidence.append({**reference, "original_content": block["content"]})
            else:
                path = (
                    directory / "images" / reference["document_id"] / block["content"]
                )
                evidence.append(
                    {**reference, "original_image_available": path.is_file()}
                )
                if path.is_file() and path not in gold_images:
                    gold_images.append(path)
    context = run.get("context") or {"content": [], "sources": []}
    text_content = [item for item in context["content"] if item["type"] != "image"]
    payload = {
        "question": question,
        "gold_evidence": evidence,
        "actual_context": {"content": text_content, "sources": context["sources"]},
        "answer": run["answer"],
    }
    content = [{"type": "input_text", "text": json.dumps(payload, ensure_ascii=False)}]
    previous_reference = ""
    for image in context["content"]:
        if image["type"] == "text":
            previous_reference = image["text"].split("\n", 1)[0]
            continue
        content.extend(
            [
                {
                    "type": "input_text",
                    "text": f"실제 전달 컨텍스트 이미지: {previous_reference}",
                },
                {
                    "type": "input_image",
                    "image_url": f"data:{image['mime_type']};base64,{image['base64']}",
                },
            ]
        )
    for path in gold_images:
        with Image.open(path) as image:
            mime = Image.MIME[image.format]
        content.extend(
            [
                {
                    "type": "input_text",
                    "text": f"정답 원본 이미지: {path.parent.name}/{path.name}",
                },
                {
                    "type": "input_image",
                    "image_url": f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}",
                },
            ]
        )
    return [{"role": "user", "content": content}]


def evaluate_answers(
    experiment_directory: str | Path,
    *,
    model: str | None = None,
    question_ids=None,
    progress=None,
) -> Path:
    """저장된 답변을 명시적으로 API 채점하고 새 평가 경로를 반환한다. RAG는 재실행하지 않는다."""
    experiment_directory = Path(experiment_directory)
    manifest, questions, runs, documents = load_snapshot(experiment_directory)
    selected = _select_questions(questions, question_ids)
    if selected.empty:
        raise ValueError("평가할 질문을 하나 이상 선택해주세요.")
    model = model or manifest["settings"]["evaluation"].get(
        "judge_model", manifest["settings"]["rag"]["generation"]["model"]
    )
    rubric = load_rubric()
    directory = create_evaluation(experiment_directory, "automatic")
    save_json(
        directory / "manifest.json",
        _evaluation_manifest(
            manifest,
            "automatic",
            model=model,
            prompt_version=JUDGE_PROMPT_VERSION,
            system_prompt=JUDGE_SYSTEM_PROMPT,
            rubric=rubric,
            status="running",
        ),
    )
    records = []
    items = selected.to_dict(orient="records")
    run_records = runs.to_dict(orient="records")
    write_automatic_report(directory, items, run_records, records)
    try:
        with ExitStack() as resources:
            client = None
            for question in items:
                matching = runs.loc[runs["question_id"].eq(question["question_id"])]
                run = matching.iloc[0].to_dict() if not matching.empty else {}
                record = {
                    "question_id": question["question_id"],
                    "status": "skipped",
                    "judgment": None,
                    "error": None,
                }
                started = perf_counter()
                if run.get("status") != "completed" or not run.get("answer"):
                    record["error"] = "실행 완료된 답변이 없습니다."
                    records.append(record)
                    save_json(directory / "cases.json", records)
                    write_automatic_report(directory, items, run_records, records)
                    if progress is not None:
                        progress(question["question_id"], record["status"])
                    continue
                if client is None:
                    client = resources.enter_context(
                        OpenAI(timeout=60.0, max_retries=2)
                    )
                with capture_events("src") as events:
                    try:
                        with log_run(
                            __name__,
                            "answer_evaluation",
                            question_id=question["question_id"],
                        ) as run_id:
                            record["run_id"] = run_id
                            response = client.responses.parse(
                                model=model,
                                store=False,
                                instructions=JUDGE_SYSTEM_PROMPT + "\n" + rubric,
                                input=_judge_input(
                                    question, run, documents, experiment_directory
                                ),
                                text_format=AnswerJudgment,
                            )
                            usage = None
                            if response.usage is not None:
                                usage = {
                                    "input_tokens": response.usage.input_tokens,
                                    "output_tokens": response.usage.output_tokens,
                                    "total_tokens": response.usage.input_tokens
                                    + response.usage.output_tokens,
                                }
                            log_event(
                                __name__,
                                "token_usage",
                                api="responses",
                                model=response.model,
                                usage=usage,
                            )
                            judgment = AnswerJudgment.model_validate(
                                response.output_parsed
                            )
                            record.update(
                                status="completed",
                                judgment=judgment.model_dump(),
                                model=response.model,
                            )
                    except KeyboardInterrupt:
                        record.update(status="interrupted", error="사용자 중단")
                        raise
                    except Exception as error:  # noqa: BLE001 - 자동 채점 실패를 보관하고 다음 질문을 평가한다.
                        record.update(
                            status="error", error=f"{type(error).__name__}: {error}"
                        )
                        log_event(
                            __name__,
                            "answer_evaluation_failed",
                            level=logging.ERROR,
                            question_id=question["question_id"],
                            reason=str(error),
                        )
                    finally:
                        record.update(
                            elapsed_seconds=round(perf_counter() - started, 3),
                            events=events,
                            **summarize_token_usage(
                                [
                                    event.get("usage")
                                    for event in events
                                    if event["event"] == "token_usage"
                                ]
                            ),
                        )
                        if record["status"] != "completed" and not any(
                            event["event"] == "token_usage" for event in events
                        ):
                            record.update(
                                input_tokens=None,
                                output_tokens=None,
                                total_tokens=None,
                                token_usage_complete=False,
                            )
                        records.append(record)
                        save_json(directory / "cases.json", records)
                        write_automatic_report(directory, items, run_records, records)
                if progress is not None:
                    progress(question["question_id"], record["status"])
    except KeyboardInterrupt:
        update_manifest(directory, status="interrupted")
        raise
    except Exception as error:
        update_manifest(
            directory, status="failed", error=f"{type(error).__name__}: {error}"
        )
        raise
    update_manifest(directory, status="completed")
    return directory
