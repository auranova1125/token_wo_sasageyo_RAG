"""파싱·데이터 준비·RAG가 공유하는 문서와 블록의 형식."""

from typing import Any, Literal, NotRequired, TypedDict

BlockType = Literal["text", "table", "schedule", "diagram", "image", "cover", "toc"]


class PositionInfo(TypedDict, total=False):
    """문서 내 블록의 위치와 연결된 이미지 경로."""

    page_start: int | None
    page_end: int | None
    section: str | None
    image_path: str | None


class ParsedBlock(TypedDict):
    """파서에서 전달받는 콘텐츠 블록"""

    block_id: str
    type: BlockType
    content: str
    position: NotRequired[PositionInfo]
    attributes: NotRequired[dict[str, Any]]


class DocumentMetadata(TypedDict):
    """모든 키를 전달하고 원본의 누락값은 None으로 표현한다."""

    notice_id: str | None
    notice_round: int | None
    project_name: str | None
    budget: int | None
    organization: list[str] | None
    published_date: str | None
    bid_start_date: str | None
    bid_end_date: str | None
    summary: str | None
    file_format: str | None
    file_name: str | None


class ParsedDocument(TypedDict):
    """원본 문서 한 건과 그 안의 블록 목록."""

    document_id: str  # F000~F099. 실제 문서와의 대응은 문서 목록 기준.
    source_path: str
    metadata: DocumentMetadata
    blocks: list[ParsedBlock]
