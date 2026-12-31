from dataclasses import dataclass
from typing import Any, Literal, NotRequired, TypedDict

import pandas as pd
from langchain_core.messages.content import ImageContentBlock, TextContentBlock

from src.common.schemas import BlockType, DocumentMetadata, PositionInfo

from .search.metadata_filter import DocumentSelection


@dataclass
class SearchResult:
    """한 번의 검색에서 선택한 문서와 최종 순위표. 중단 시 청크는 비어 있다."""

    selection: DocumentSelection | None
    chunks: pd.DataFrame


class RetrievedChunk(TypedDict):
    """검색 결과 DataFrame 한 행. 벡터 대신 본문과 원본 연결 정보를 유지한다."""

    rank: int  # 검색 순위, 1부터 시작
    distance: float  # 베이스라인: 1 - cosine_similarity. 작을수록 가깝다.
    chunk_id: str
    document_id: str
    block_id: str
    type: BlockType
    sequence_in_block: int
    content: str
    embedding_text: str
    source_path: str
    parsed_document_file: str
    metadata: DocumentMetadata
    position: PositionInfo
    attributes: dict[str, Any]


class SourceReference(TypedDict):
    """컨텍스트의 인용 식별자와 원본 연결 정보. 메타데이터는 블록에 귀속하지 않는다."""

    citation_id: str  # D1, D2, ...는 문서 메타데이터, C1, C2, ...는 청크 식별자
    evidence_type: Literal["content", "metadata", "image"]
    document_id: str
    file_name: str | None
    source_path: str
    chunk_id: NotRequired[str]
    block_id: NotRequired[str]
    block_type: NotRequired[BlockType]
    position: NotRequired[PositionInfo]
    printed_page_range: NotRequired[PositionInfo]
    # 컨텍스트가 조합한 상대 경로. 코드·로그용이며 모델에는 미전달.
    image_path: NotRequired[str]


@dataclass
class RagContext:
    """질문과 결합할 텍스트·실제 이미지 입력 및 제공한 근거의 출처 목록."""

    content: list[TextContentBlock | ImageContentBlock]
    sources: list[SourceReference]


@dataclass
class RagResult:
    """실행 진입점에 반환할 답변과 제공한 근거의 출처. 처리 통계는 로그로 남긴다."""

    answer: str
    sources: list[SourceReference]


class RagState(TypedDict):
    """LCEL assign이 단계별 결과를 추가하는 내부 상태. 질문 사이에는 공유하지 않는다."""

    question: str
    search: NotRequired[SearchResult]
    context: NotRequired[RagContext]
