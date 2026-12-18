import json
from pathlib import Path
from typing import cast

from pydantic import TypeAdapter

from .schemas import ParsedDocument


_DOCUMENT_ADAPTER = TypeAdapter(ParsedDocument)


def load_documents(path: str | Path) -> list[ParsedDocument]:
    """JSON 문서 한 건을 읽고 문서 목록으로 반환한다."""
    with Path(path).open(encoding="utf-8-sig") as file:
        data = json.load(file)

    document = validate_document(data)
    return [document]


def validate_document(data: object) -> ParsedDocument:
    """타입과 기본 규칙을 확인하고 원본 데이터를 반환한다."""
    # schemas.py의 필수 필드·타입을 검사한다.
    # strict=True: 문자열 숫자 등을 자동 변환하지 않는다.
    _DOCUMENT_ADAPTER.validate_python(data, strict=True)

    document = cast(ParsedDocument, data)

    for field in ("document_id", "source_path"):
        if not document[field].strip():
            raise ValueError(f"{field}는 비어 있을 수 없습니다.")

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
                raise ValueError(f"{block_id}: page_end가 있으면 page_start도 필요합니다.")

            if end < start:
                raise ValueError(f"{block_id}: page_end는 " "page_start보다 작을 수 없습니다.")

    return document
