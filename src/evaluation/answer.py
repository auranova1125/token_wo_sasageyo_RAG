"""저장된 답변과 모델에 전달한 근거를 바탕으로 문항별 판정을 생성한다."""

import base64
import json
import logging
from pathlib import Path
from time import perf_counter

from openai import OpenAI
from PIL import Image

from src.common.logging_utils import (
    capture_events,
    log_event,
    log_run,
    summarize_token_usage,
)

from .schemas import AnswerJudgment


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
    if run.get("prior_turns"):
        payload["prior_turns"] = run["prior_turns"]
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


def _apply_judgment(record: dict, judgment: AnswerJudgment) -> None:
    """실제 행동을 기대 행동과 대조하고 답변이 없는 보류의 점수 규칙을 적용한다."""
    observed = judgment.observed_behavior
    expected = record["expected_behaviors"]
    record["behavior_match"] = observed in expected
    if observed == "abstain" and "answer" in expected and not record["behavior_match"]:
        for item in judgment.criteria:
            if item.criterion == "accuracy":
                item.score = None
                item.reason = "요청한 핵심 답변이 없어 정확성을 평가할 수 없습니다."
                item.issues = []
                item.evidence = []
            elif item.criterion == "completeness":
                item.score = 0
                item.reason = "답변이 필요한 질문에서 핵심 답변을 보류했습니다."
                item.issues = ["incomplete_answer"]
                item.evidence = []
    record.update(status="completed", judgment=judgment.model_dump())


def judge_answer(
    record: dict,
    question: dict,
    run: dict,
    documents,
    experiment_directory: Path,
    *,
    client: OpenAI,
    model: str,
    instructions: str,
) -> None:
    """완료된 답변 한 건을 평가하고 기존 검색·컨텍스트 결과에 판정을 추가한다."""
    started = perf_counter()
    with capture_events("src") as events:
        try:
            with log_run(
                __name__, "answer_evaluation", question_id=question["question_id"]
            ) as run_id:
                record["run_id"] = run_id
                response = client.responses.parse(
                    model=model,
                    store=False,
                    instructions=instructions,
                    input=_judge_input(question, run, documents, experiment_directory),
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
                record["model"] = response.model
                _apply_judgment(
                    record, AnswerJudgment.model_validate(response.output_parsed)
                )
        except KeyboardInterrupt:
            record.update(status="interrupted", error="사용자 중단")
            raise
        except Exception as error:  # noqa: BLE001 - 문항별 채점 실패를 기록하고 다음 문항으로 진행한다.
            record.update(status="error", error=f"{type(error).__name__}: {error}")
            log_event(
                __name__,
                "answer_evaluation_failed",
                level=logging.ERROR,
                question_id=question["question_id"],
                reason=str(error),
            )
        finally:
            usages = [
                event.get("usage")
                for event in events
                if event["event"] == "token_usage"
            ]
            record.update(
                elapsed_seconds=round(perf_counter() - started, 3),
                events=events,
                **summarize_token_usage(usages),
            )
            if record["status"] != "completed" and not usages:
                record.update(
                    input_tokens=None,
                    output_tokens=None,
                    total_tokens=None,
                    token_usage_complete=False,
                )
