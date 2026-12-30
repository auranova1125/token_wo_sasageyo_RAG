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
    """검증된 설정으로 입력 → 청킹 → 임베딩 → 저장을 한 번 실행한다.

    PipelineResult에 실패 행을 포함한 chunks와 이번에 저장한 DB 경로를 반환한다.
    임베딩의 행별 오류는 계속 처리하며, 단계를 중단하는 오류는 로그 후 전달한다.
    """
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
                    table_max_chars=config.chunking.table_max_chars,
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

    return PipelineResult(
        chunks=chunks,
        index_path=index_path,
    )
