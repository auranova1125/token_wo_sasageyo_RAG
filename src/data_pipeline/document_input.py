import json
import logging
import re
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import cast

from pydantic import TypeAdapter

from src.common.logging_utils import log_event

from .schemas import ParsedBlock, ParsedDocument

_DOCUMENT_ADAPTER = TypeAdapter(ParsedDocument)


def _validate_metadata_dates(document: ParsedDocument) -> None:
    for field in ("published_date", "bid_start_date", "bid_end_date"):
        value = document["metadata"][field]
        if value is None:
            continue

        message = (
            f"metadata.{field}는 YYYY-MM-DD 또는 날짜·시각 형식의 "
            "유효한 값이어야 합니다."
        )
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ].+)?", value):
            raise ValueError(message)
        try:
            datetime.fromisoformat(value)
        except ValueError as error:
            raise ValueError(message) from error


def validate_image_filename(filename: str) -> None:
    """이미지 content는 디렉터리·드라이브 없이 파일명만 허용한다."""
    if (
        not isinstance(filename, str)
        or not filename.strip()
        or filename in {".", ".."}
        or "\x00" in filename
        or Path(filename).name != filename
        or PureWindowsPath(filename).name != filename
    ):
        raise ValueError("이미지 content에는 경로 없이 파일명만 지정해야 합니다.")


def _validate_image_block(document_id: str, block: ParsedBlock) -> None:
    """이미지 오류는 기록하고 원본 블록을 유지한다."""
    reasons = []
    try:
        validate_image_filename(block["content"])
    except ValueError:
        reasons.append("invalid_image_filename")

    caption = block.get("attributes", {}).get("generated_image_caption")
    if not isinstance(caption, str) or not caption.strip():
        reasons.append("invalid_generated_image_caption")

    for reason in reasons:
        log_event(
            __name__,
            "image_validation_failed",
            level=logging.ERROR,
            context=block,
            document_id=document_id,
            reason=reason,
        )


def load_documents(path: str | Path) -> list[ParsedDocument]:
    """UTF-8 JSON 한 파일을 읽어 검증된 ParsedDocument 한 건의 목록을 반환한다.

    파일명은 document_id.json이어야 한다. 파일·JSON·문서 규격 오류는 호출자에게 전달한다.
    """
    document_path = Path(path)
    with document_path.open(encoding="utf-8-sig") as file:
        data = json.load(file)

    document = validate_document(data)
    expected_filename = f"{document['document_id']}.json"
    if document_path.name != expected_filename:
        raise ValueError(
            "파싱 JSON 파일명은 {document_id}.json 형식이어야 합니다. "
            f"기대 파일명: {expected_filename}, 전달된 파일명: {document_path.name}"
        )

    log_event(
        __name__,
        "document_loaded",
        context=document,
        input_path=document_path,
        block_count=len(document["blocks"]),
    )
    return [document]


def validate_document(data: object) -> ParsedDocument:
    """schemas.py의 필수 필드·타입과 ID·날짜·블록 위치 규칙을 검사한다.

    자동 형 변환 없이 원본 ParsedDocument를 반환한다. 규격 오류는 예외로 알리되
    이미지 파일명·캡션 오류는 로그를 남기고 다음 단계의 행별 실패 처리로 넘긴다.
    """
    # schemas.py의 필수 필드·타입을 검사한다.
    # strict=True: 문자열 숫자 등을 자동 변환하지 않는다.
    _DOCUMENT_ADAPTER.validate_python(data, strict=True)

    document = cast(ParsedDocument, data)

    for field in ("document_id", "source_path"):
        if not document[field].strip():
            raise ValueError(f"{field}는 비어 있을 수 없습니다.")

    if not re.fullmatch(r"F0[0-9]{2}", document["document_id"]):
        raise ValueError("document_id는 F000~F099 범위여야 합니다.")

    source_path = document["source_path"]
    if Path(source_path).is_absolute() or PureWindowsPath(source_path).is_absolute():
        raise ValueError("source_path는 원본 파일의 상대 경로여야 합니다.")

    _validate_metadata_dates(document)

    if not document["blocks"]:
        raise ValueError("blocks에는 하나 이상의 블록이 필요합니다.")

    seen_block_ids: set[str] = set()

    for block in document["blocks"]:
        block_id = block["block_id"]

        if not block_id.strip():
            raise ValueError("block_id는 비어 있을 수 없습니다.")

        if block_id in seen_block_ids:
            raise ValueError(f"중복된 block_id: {block_id}")

        seen_block_ids.add(block_id)

        position = block.get("position", {})
        start = position.get("page_start")
        end = position.get("page_end")

        for field, page in (
            ("page_start", start),
            ("page_end", end),
        ):
            if page is not None and page < 1:
                raise ValueError(f"{block_id}: {field}는 1 이상이어야 합니다.")

        if end is not None:
            if start is None:
                raise ValueError(
                    f"{block_id}: page_end가 있으면 page_start도 필요합니다."
                )

            if end < start:
                raise ValueError(
                    f"{block_id}: page_end는 page_start보다 작을 수 없습니다."
                )

        if block["type"] == "image":
            _validate_image_block(document["document_id"], block)

    return document
