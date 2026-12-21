import pandas as pd

from .chunking import chunk_document
from .config import PipelineConfig
from .document_input import load_documents
from .embedding import embed_chunks
from .schemas import PipelineResult


def run_pipeline(config: PipelineConfig) -> PipelineResult:
    """입력 → 청킹 → 임베딩 → 저장 → 결과 반환을 연결한다."""
    # 1. 파싱 결과 읽기·검증
    documents = load_documents(config.input_path)

    # 2. 문서별 청킹
    chunks = pd.concat(
        [
            chunk_document(
                document,
                chunk_size=config.chunking.chunk_size,
                chunk_overlap=config.chunking.chunk_overlap,
            )
            for document in documents
        ],
        ignore_index=True,
    )

    # 3. 같은 청크 행에 임베딩 입력과 벡터 추가
    chunks = embed_chunks(chunks, config.embedding)

    # 4. Chroma에 검색용 청크·벡터·메타데이터 저장 — 후속 구현 의사코드
    # 원본 블록은 document_id와 block_id로 연결한다.
    # 의사코드: index_path = save_index(chunks, config.storage)

    # 5. 처리 건수와 확인할 청크 반환
    # 저장 연결 후 index_path도 반환 결과에 추가한다.
    return PipelineResult(
        chunks=chunks,
    )
