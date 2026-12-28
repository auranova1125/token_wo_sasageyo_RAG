from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

import pandas as pd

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


class Chunk(TypedDict):
    """청크 DataFrame 한 행의 필드와 원본 블록 연결 정보."""

    chunk_id: str
    document_id: str
    block_id: str
    type: BlockType
    sequence_in_block: int  # 해당 블록 안에서 0부터 시작
    content: str
    source_path: str
    metadata: DocumentMetadata
    position: PositionInfo
    attributes: dict[str, Any]
    parsed_document_sha256: str
    chunk_size: int
    chunk_overlap: int


class StoredChunk(Chunk):
    """DB 조회 행. 중첩 필드는 딕셔너리이며 벡터는 반환하지 않는다."""

    embedding_text: str
    parsed_document_file: str
    embedding_model: str
    library_versions: str  # 저장 당시 라이브러리 버전의 JSON 문자열


@dataclass
class PipelineResult:
    """파이프라인이 터미널·노트북 진입점에 전달하는 결과."""

    chunks: pd.DataFrame
    index_path: Path | None
