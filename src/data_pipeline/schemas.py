from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

import pandas as pd

from src.common.schemas import BlockType, DocumentMetadata, PositionInfo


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
