import json
import logging
from pathlib import Path

import chromadb
import pandas as pd
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings
from chromadb.errors import ChromaError

from .config import StorageConfig
from .schemas import DocumentMetadata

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


def _chroma_metadata(chunk: pd.Series) -> dict[str, str | int | float | bool | None]:
    """중첩 필드는 JSON 문자열로 보존하고 문서 메타데이터는 필터 필드로도 전달한다."""
    metadata = {
        "document_id": chunk["document_id"],
        "block_id": chunk["block_id"],
        "sequence_in_block": int(chunk["sequence_in_block"]),
        "type": chunk["type"],
        "content": chunk["content"],
        "source_path": chunk["source_path"],
        "parsed_document_file": f"{chunk['document_id']}.json",
    }
    for field in ("metadata", "position", "attributes"):
        metadata[field] = json.dumps(
            chunk[field], ensure_ascii=False, sort_keys=True, allow_nan=False
        )
    for field in DocumentMetadata.__annotations__:
        # upsert의 None은 이전 필터 값을 제거한다. 원래 null은 위 JSON에 보존된다.
        metadata[field] = chunk["metadata"][field]
    return metadata


def _upsert_batches(
    collection: Collection, rows: pd.DataFrame, batch_size: int
) -> None:
    for start in range(0, len(rows), batch_size):
        batch = rows.iloc[start : start + batch_size]
        collection.upsert(
            ids=batch["chunk_id"].tolist(),
            documents=batch["embedding_text"].tolist(),
            embeddings=batch["embedding"].tolist(),
            metadatas=batch["chroma_metadata"].tolist(),
        )


def save_index(chunks: pd.DataFrame, config: StorageConfig) -> Path | None:
    """완료된 문서만 Chroma에 교체 저장한다. 저장한 문서가 없으면 None을 반환한다."""
    chunks = select_storage_chunks(chunks)
    if chunks.empty:
        return None

    client = chromadb.PersistentClient(
        path=str(config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    collection = client.get_or_create_collection(
        name=config.collection_name, embedding_function=None
    )
    batch_size = client.get_max_batch_size()
    saved = False

    for document_id, document in chunks.groupby("document_id", sort=False):
        try:
            if document["chunk_id"].duplicated().any():
                raise ValueError("같은 문서에 중복된 청크 ID가 있습니다.")
            if document["embedding"].map(len).nunique() != 1:
                raise ValueError("같은 문서의 벡터 차원이 서로 다릅니다.")

            rows = document[["chunk_id", "embedding_text", "embedding"]].copy()
            rows["chroma_metadata"] = document.apply(_chroma_metadata, axis=1)
            existing = collection.get(
                ids=rows["chunk_id"].tolist(), include=["metadatas"]
            )
            if any(
                (metadata or {}).get("document_id") != document_id
                for metadata in existing["metadatas"]
            ):
                raise ValueError("다른 문서가 사용하는 청크 ID가 있습니다.")

            stored = collection.get(
                where={"document_id": document_id},
                include=["documents", "embeddings", "metadatas"],
            )
            previous = pd.DataFrame(
                {
                    "chunk_id": stored["ids"],
                    "embedding_text": stored["documents"],
                    "embedding": list(stored["embeddings"]),
                    "chroma_metadata": stored["metadatas"],
                }
            )
        except (ChromaError, TypeError, ValueError) as error:
            logger.error(
                "문서 저장 보류: document_id=%s, reason=%s", document_id, error
            )
            continue

        try:
            _upsert_batches(collection, rows, batch_size)
            obsolete = previous.loc[
                ~previous["chunk_id"].isin(rows["chunk_id"]), "chunk_id"
            ].tolist()
            for start in range(0, len(obsolete), batch_size):
                collection.delete(ids=obsolete[start : start + batch_size])
        except (ChromaError, TypeError, ValueError) as error:
            logger.error(
                "문서 저장 실패: document_id=%s, reason=%s", document_id, error
            )
            try:
                collection.delete(where={"document_id": document_id})
                _upsert_batches(collection, previous, batch_size)
            except (ChromaError, TypeError, ValueError) as restore_error:
                logger.exception("기존 문서 복구 실패: document_id=%s", document_id)
                raise RuntimeError(
                    f"{document_id}: 기존 저장 결과를 복구하지 못했습니다."
                ) from restore_error
            continue

        saved = True
        logger.info("문서 저장 완료: document_id=%s, chunks=%s", document_id, len(rows))

    return config.persist_directory if saved else None
