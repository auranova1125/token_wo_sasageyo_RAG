import json
import logging
import re
from pathlib import Path

import pandas as pd
from pydantic import TypeAdapter

from src.common.logging_utils import log_event
from src.data_pipeline.document_input import load_documents
from src.data_pipeline.schemas import ParsedDocument

from .schemas import EvaluationQuestion, EvidenceReference

_QUESTIONS_ADAPTER = TypeAdapter(list[EvaluationQuestion])


def _require_text(value: str, name: str) -> None:
    if not value.strip():
        raise ValueError(f"{name}는 비어 있을 수 없습니다.")


def _validate_reference(reference: EvidenceReference, *, question_id: str) -> None:
    if not re.fullmatch(r"F0[0-9]{2}", reference["document_id"]):
        raise ValueError(
            f"{question_id}: 근거 document_id는 F000~F099 범위여야 합니다."
        )
    if reference["kind"] == "metadata":
        _require_text(reference["field"], f"{question_id}: metadata.field")
        return
    _require_text(reference["block_id"], f"{question_id}: block_id")
    if reference["kind"] == "block":
        if not reference["quotes"]:
            raise ValueError(
                f"{question_id}: 블록 근거에는 하나 이상의 quotes가 필요합니다."
            )
        for quote in reference["quotes"]:
            _require_text(quote, f"{question_id}: quote")


def validate_questions(data: object) -> list[EvaluationQuestion]:
    """질문 목록의 필드·타입·중복 ID·근거 그룹을 검사해 질문 목록을 반환한다.

    값을 자동 변환하지 않고 알 수 없는 필드는 거부한다. 원본 문서와의 일치 검사는
    load_questions()가 담당한다. 근거 없는 질문은 검색 지표에서 미적용 대상으로 둔다.
    """
    questions = _QUESTIONS_ADAPTER.validate_python(data, strict=True)
    if not questions:
        raise ValueError("평가 질문은 하나 이상이어야 합니다.")
    seen_ids = set()
    for question in questions:
        question_id = question["question_id"]
        for field in ("question_id", "question", "reference_answer"):
            _require_text(question[field], field)
        if question_id in seen_ids:
            raise ValueError(f"중복된 question_id: {question_id}")
        seen_ids.add(question_id)
        for field in ("tags", "expected_behaviors"):
            values = question[field]
            if not values or len(values) != len(set(values)):
                raise ValueError(
                    f"{question_id}: {field}는 비어 있거나 중복될 수 없습니다."
                )
            for value in values:
                _require_text(value, f"{question_id}: {field}")
        if (
            "answer" in question["expected_behaviors"]
            and not question["evidence_groups"]
        ):
            raise ValueError(
                f"{question_id}: 답변 가능한 질문에는 정답 근거가 필요합니다."
            )
        for group in question["evidence_groups"]:
            _require_text(group["description"], f"{question_id}: 근거 설명")
            if not group["alternatives"]:
                raise ValueError(
                    f"{question_id}: 근거 그룹의 alternatives는 비어 있을 수 없습니다."
                )
            for reference in group["alternatives"]:
                _validate_reference(reference, question_id=question_id)
    return questions


def _check_source(
    reference: EvidenceReference, document: pd.Series, *, question_id: str
) -> None:
    document_id = reference["document_id"]
    if reference["kind"] == "metadata":
        field = reference["field"]
        if field not in document["metadata"] or document["metadata"][field] is None:
            raise ValueError(
                f"{question_id}: {document_id}의 metadata.{field}에 값이 없습니다."
            )
        return

    block = next(
        (
            block
            for block in document["blocks"]
            if block["block_id"] == reference["block_id"]
        ),
        None,
    )
    if block is None:
        raise ValueError(
            f"{question_id}: 없는 블록 근거: {document_id}/{reference['block_id']}"
        )
    if reference["kind"] == "image":
        if block["type"] != "image":
            raise ValueError(
                f"{question_id}: 이미지 근거는 image 블록을 참조해야 합니다."
            )
        return
    if block["type"] == "image":
        raise ValueError(
            f"{question_id}: 이미지 파일명은 원문 구절로 사용할 수 없습니다."
        )
    for quote in reference["quotes"]:
        if quote not in block["content"]:
            raise ValueError(
                f"{question_id}: {document_id}/{reference['block_id']}에 없는 근거 구절: {quote!r}"
            )


def load_questions(
    path: str | Path, *, documents_directory: str | Path
) -> pd.DataFrame:
    """평가 JSON 배열을 검증하고 질문 한 건을 한 행으로 반환한다.

    참조한 문서·블록·원문 구절·메타데이터 값의 존재 여부를 함께 검사한다.
    중첩 근거 그룹은 list·dict로 보존하며, API·DB는 호출하지 않는다.
    이미지의 실제 파일과 시각적 정답은 별도 검수가 필요하다.
    """
    path = Path(path)
    documents_directory = Path(documents_directory)
    try:
        with path.open(encoding="utf-8-sig") as file:
            questions = validate_questions(json.load(file))
        document_ids = {
            reference["document_id"]
            for question in questions
            for group in question["evidence_groups"]
            for reference in group["alternatives"]
        }
        documents = pd.DataFrame(
            [
                load_documents(documents_directory / f"{document_id}.json")[0]
                for document_id in sorted(document_ids)
            ],
            columns=list(ParsedDocument.__annotations__),
        ).set_index("document_id")
        for question in questions:
            for group in question["evidence_groups"]:
                for reference in group["alternatives"]:
                    _check_source(
                        reference,
                        documents.loc[reference["document_id"]],
                        question_id=question["question_id"],
                    )
    except (OSError, TypeError, ValueError) as error:
        log_event(
            __name__,
            "question_dataset_load_failed",
            level=logging.ERROR,
            questions_path=path,
            reason=f"{type(error).__name__}: {error}",
        )
        raise
    log_event(
        __name__,
        "question_dataset_loaded",
        questions_path=path,
        question_count=len(questions),
        document_count=len(documents),
    )
    return pd.DataFrame(questions, columns=list(EvaluationQuestion.__annotations__))
