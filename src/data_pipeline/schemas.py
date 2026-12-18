from dataclasses import dataclass
from typing import Any, Literal, NotRequired, TypedDict

BlockType = Literal["text", "table", "diagram", "image", "cover", "toc"]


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


class ParsedDocument(TypedDict):
    """원본 문서 한 건과 그 안의 블록 목록."""

    document_id: str
    source_path: str
    metadata: dict[str, Any]
    blocks: list[ParsedBlock]


class Chunk(TypedDict):
    """검색용 청크와 원본 블록의 연결 정보."""

    chunk_id: str
    document_id: str
    block_id: str
    type: BlockType
    sequence_in_block: int  # 해당 블록 안에서 0부터 시작
    content: str
    source_path: str
    metadata: dict[str, Any]
    position: PositionInfo
    attributes: dict[str, Any]


@dataclass
class PipelineResult:
    """파이프라인이 호출자(main.py)에 전달하는 결과."""

    chunks: list[Chunk]
