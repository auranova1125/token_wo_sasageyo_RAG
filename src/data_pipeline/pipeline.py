import logging

import pandas as pd

from src.common.logging_utils import log_event

from .chunking import chunk_document
from .config import PipelineConfig
from .document_input import load_documents
from .embedding import embed_chunks
from .schemas import PipelineResult
from .storage import save_chunks


def run_pipeline(config: PipelineConfig) -> PipelineResult:
    """입력 → 청킹 → 임베딩 → 저장 → 결과 반환을 연결한다."""
    log_event(__name__, "pipeline_started", input_path=config.input_path)
    stage = "input"
    try:
        # 1. 파싱 결과 읽기·검증
        documents = load_documents(config.input_path)

        # 2. 문서별 청킹
        stage = "chunking"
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
        stage = "embedding"
        chunks = embed_chunks(chunks, config.embedding)
        log_event(
            __name__,
            "embedding_completed",
            chunk_count=len(chunks),
            failed_chunk_count=int(chunks["embedding"].isna().sum()),
        )

        # 4. Chroma에 검색용 청크·벡터·메타데이터 저장
        stage = "storage"
        index_path = save_chunks(chunks, config.storage)
    except Exception as error:
        log_event(
            __name__,
            "pipeline_failed",
            level=logging.ERROR,
            stage=stage,
            input_path=config.input_path,
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        raise

    log_event(
        __name__,
        "pipeline_completed",
        chunk_count=len(chunks),
        index_path=index_path,
    )

    # 5. 확인할 청크와 이번 실행의 저장 경로 반환
    return PipelineResult(
        chunks=chunks,
        index_path=index_path,
    )
