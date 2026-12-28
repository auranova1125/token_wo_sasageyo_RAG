"""빈 글 블록을 정리하고 출력 문서에서 재사용할 블록 ID를 부여한다."""

from ..schemas import ExtractedBlock


def remove_empty_text(blocks: list[ExtractedBlock]) -> None:
    """공백뿐인 text 블록을 목록에서 제자리 제거한다."""
    blocks[:] = [b for b in blocks if b["type"] != "text" or b["text"].strip()]


def assign_block_ids(blocks: list[ExtractedBlock], document_id: str) -> None:
    """표지·목차에는 통합 ID, 본문에는 읽기 순서의 ID를 제자리 부여한다."""
    number = 0
    for block in blocks:
        if block["part"] == "body":
            number += 1
            block["block_id"] = f"{document_id}-b{number:04d}"
        else:
            block["block_id"] = f"{document_id}-{block['part']}"
