import json
import logging

import pandas as pd

logger = logging.getLogger(__name__)


def select_storage_chunks(chunks: pd.DataFrame) -> pd.DataFrame:
    """문서 전체의 임베딩이 성공한 행만 선택한다. 보류한 문서는 로그로 기록한다."""
    if chunks.empty:
        return chunks.copy()

    ready = chunks["embedding"].notna() & chunks["embedding_text"].notna()
    complete = ready.groupby(chunks["document_id"], sort=False).transform("all")
    for document_id, document in chunks.loc[~complete].groupby(
        "document_id", sort=False
    ):
        logger.error(
            json.dumps(
                {
                    "event": "storage_document_deferred",
                    "document_id": document_id,
                    "reason": "incomplete_embedding",
                    "chunk_ids": document.loc[
                        ~ready.loc[document.index], "chunk_id"
                    ].tolist(),
                },
                ensure_ascii=False,
            )
        )

    return chunks.loc[complete].copy()
