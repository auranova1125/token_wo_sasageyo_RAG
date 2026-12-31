import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import chromadb
import pandas as pd
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings
from chromadb.errors import ChromaError

from src.common import kure
from src.common.logging_utils import log_event
from src.common.schemas import DocumentMetadata

from .config import StorageConfig
from .schemas import StoredChunk

_STORED_COLUMNS = [*StoredChunk.__annotations__, *DocumentMetadata.__annotations__]


def decode_chunk_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
    """Chroma의 중첩 JSON 세 필드를 딕셔너리로 복원한 복사본을 반환한다.

    필드 누락·잘못된 JSON·객체가 아닌 값은 예외로 알린다. 조회·검색 호출자가 실패 정책을 정한다.
    이전 DB의 기관명 문자열은 목록으로 복원하되 DB 자체를 변경하거나 쉼표로 분리하지 않는다.
    """
    chunk = dict(metadata)
    for field in ("metadata", "position", "attributes"):
        value = json.loads(chunk[field])
        if not isinstance(value, dict):
            raise TypeError(f"저장된 {field}는 JSON 객체여야 합니다.")
        chunk[field] = value
    organization = chunk["metadata"].get("organization")
    if isinstance(organization, str):
        if organization.strip():
            organizations = [organization]
        else:
            organizations = None
        chunk["metadata"]["organization"] = organizations
        if "organization" in chunk:
            chunk["organization"] = organizations
    return chunk


def select_storage_chunks(chunks: pd.DataFrame) -> pd.DataFrame:
    """문서 전체의 임베딩이 성공한 행만 선택한다. 보류한 문서는 로그로 기록한다."""
    if chunks.empty:
        return chunks.copy()

    ready = chunks["embedding"].notna() & chunks["embedding_text"].notna()
    complete = ready.groupby(chunks["document_id"], sort=False).transform("all")
    for document_id, document in chunks.loc[~complete].groupby(
        "document_id", sort=False
    ):
        log_event(
            __name__,
            "storage_document_deferred",
            level=logging.ERROR,
            document_id=document_id,
            reason="incomplete_embedding",
            chunk_ids=document.loc[~ready.loc[document.index], "chunk_id"].tolist(),
        )

    return chunks.loc[complete].copy()


def _chroma_metadata(
    chunk: pd.Series,
) -> dict[str, str | int | float | bool | list[str] | None]:
    """중첩 필드는 JSON 문자열로 보존하고 문서 메타데이터는 필터 필드로도 전달한다."""
    metadata = {
        "document_id": chunk["document_id"],
        "block_id": chunk["block_id"],
        "sequence_in_block": int(chunk["sequence_in_block"]),
        "type": chunk["type"],
        "content": chunk["content"],
        "source_path": chunk["source_path"],
        "parsed_document_file": f"{chunk['document_id']}.json",
        "parsed_document_sha256": chunk["parsed_document_sha256"],
        "chunk_size": int(chunk["chunk_size"]),
        "chunk_overlap": int(chunk["chunk_overlap"]),
        "embedding_model": chunk["embedding_model"],
        "library_versions": chunk["library_versions"],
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


def save_chunks(chunks: pd.DataFrame, config: StorageConfig) -> Path | None:
    """완료된 문서만 Chroma에 교체 저장한다. 저장한 문서가 없으면 None을 반환한다."""
    chunks = select_storage_chunks(chunks)
    if chunks.empty:
        return None

    required = {
        "parsed_document_sha256",
        "chunk_size",
        "chunk_overlap",
        "embedding_model",
        "library_versions",
    }
    if not required.issubset(chunks.columns):
        raise ValueError("저장 대상에 재현 조건 컬럼이 없습니다.")
    models = chunks["embedding_model"].unique()
    dimensions = chunks["embedding"].map(len).unique()
    if (
        len(models) != 1
        or len(dimensions) != 1
        or not isinstance(models[0], str)
        or not models[0].strip()
        or dimensions[0] <= 0
    ):
        raise ValueError(
            "저장 대상에는 하나의 유효한 임베딩 모델과 벡터 차원이 필요합니다."
        )
    index_metadata = {
        "embedding_model": str(models[0]),
        "embedding_dimensions": int(dimensions[0]),
    }
    if models[0] == kure.KURE_MODEL:
        if (
            dimensions[0] != kure.KURE_DIMENSIONS
            or "embedding_revision" not in chunks
            or not chunks["embedding_revision"].eq(kure.KURE_REVISION).all()
        ):
            raise ValueError("KURE 모델의 리비전 또는 벡터 차원이 일치하지 않습니다.")
        index_metadata.update(kure.KURE_METADATA)
    # 섹션 벡터를 섞지 않은 DB에는 값을 남기지 않아 이전 DB와 그대로 호환한다.
    weights = {0.0}
    if "section_weight" in chunks:
        weights = set(chunks["section_weight"])
    if len(weights) != 1:
        raise ValueError("저장 대상의 섹션 벡터 비율이 서로 다릅니다.")
    section_weight = float(weights.pop())
    if section_weight:
        index_metadata["section_weight"] = section_weight

    client = chromadb.PersistentClient(
        path=str(config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    collection = client.get_or_create_collection(
        name=config.collection_name,
        embedding_function=None,
        metadata=index_metadata,
        configuration={"hnsw": {"space": config.distance_metric}},
    )
    stored_weight = (collection.metadata or {}).get("section_weight", 0.0)
    if stored_weight != section_weight:
        raise ValueError(
            "기존 컬렉션의 섹션 벡터 비율이 설정과 다릅니다. 다른 저장 경로를 사용해주세요. "
            f"설정: {section_weight}, 컬렉션: {stored_weight}"
        )
    if any(
        (collection.metadata or {}).get(key) != value
        for key, value in index_metadata.items()
    ):
        raise ValueError(
            "기존 컬렉션의 임베딩 모델·차원이 일치하지 않거나 해당 정보가 없습니다."
        )
    distance_metric = (collection.configuration.get("hnsw") or {}).get("space")
    if distance_metric != config.distance_metric:
        raise ValueError(
            "기존 컬렉션의 거리 기준이 설정과 일치하지 않습니다. "
            f"설정: {config.distance_metric}, 컬렉션: {distance_metric}"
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
            log_event(
                __name__,
                "storage_document_deferred",
                level=logging.ERROR,
                document_id=document_id,
                reason=f"{type(error).__name__}: {error}",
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
            log_event(
                __name__,
                "storage_document_failed",
                level=logging.ERROR,
                document_id=document_id,
                reason=f"{type(error).__name__}: {error}",
            )
            try:
                collection.delete(where={"document_id": document_id})
                _upsert_batches(collection, previous, batch_size)
            except (ChromaError, TypeError, ValueError) as restore_error:
                log_event(
                    __name__,
                    "storage_restore_failed",
                    level=logging.ERROR,
                    document_id=document_id,
                    reason=str(restore_error),
                    exc_info=True,
                )
                raise RuntimeError(
                    f"{document_id}: 기존 저장 결과를 복구하지 못했습니다."
                ) from restore_error
            log_event(__name__, "storage_document_restored", document_id=document_id)
            continue

        saved = True
        log_event(
            __name__,
            "storage_document_saved",
            document_id=document_id,
            chunk_count=len(rows),
            distance_metric=distance_metric,
        )

    if saved:
        return config.persist_directory
    return None


def read_chunks(
    config: StorageConfig,
    *,
    document_ids: list[str] | None = None,
    chunk_ids: list[str] | None = None,
    limit: int = 20,
) -> pd.DataFrame:
    """문서 ID 또는 청크 ID로 StoredChunk 행과 필터 컬럼을 최대 limit개 조회한다.

    조건은 하나 이상 필요하며 둘 다 지정하면 교집합을 조회한다. 빈 ID 목록은 빈 결과다.
    metadata·position·attributes는 dict이며 빈 결과도 같은 컬럼을 갖는다.
    DB 누락·저장 형식 오류는 호출자에게 전달한다. 벡터와 임베딩 API는 사용하지 않는다.
    """
    if document_ids is None and chunk_ids is None:
        raise ValueError("document_ids 또는 chunk_ids 조회 조건이 필요합니다.")
    if document_ids == [] or chunk_ids == []:
        return pd.DataFrame(columns=_STORED_COLUMNS)
    if not (config.persist_directory / "chroma.sqlite3").is_file():
        raise FileNotFoundError(
            f"Chroma DB를 찾을 수 없습니다: {config.persist_directory}"
        )
    client = chromadb.PersistentClient(
        path=str(config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    collection = client.get_collection(config.collection_name, embedding_function=None)
    where = None
    if document_ids is not None:
        where = {"document_id": {"$in": document_ids}}
    stored = collection.get(
        ids=chunk_ids,
        where=where,
        include=["documents", "metadatas"],
        limit=limit,
    )
    chunks = []
    for chunk_id, metadata, text in zip(
        stored["ids"], stored["metadatas"], stored["documents"], strict=True
    ):
        chunk = decode_chunk_metadata(metadata)
        chunk.update(chunk_id=chunk_id, embedding_text=text)
        chunks.append(chunk)
    return pd.DataFrame(chunks, columns=_STORED_COLUMNS)
