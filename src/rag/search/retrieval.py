import logging
from collections.abc import Sequence

import chromadb
import pandas as pd
import tiktoken
from chromadb.api.models.Collection import Collection
from chromadb.api.types import QueryResult
from chromadb.config import Settings
from openai import OpenAI
from pydantic import TypeAdapter, ValidationError

from src.common import kure
from src.common.embedding import MAX_INPUT_TOKENS, embed_texts
from src.common.logging_utils import log_event
from src.data_pipeline.storage import decode_chunk_metadata

from ..config import RetrievalConfig
from ..schemas import RetrievedChunk

_CHUNK_ADAPTER = TypeAdapter(RetrievedChunk)


def open_collection(config: RetrievalConfig) -> Collection:
    """기존 컬렉션의 모델·차원·거리 기준을 검사한다. 초기화 때 한 번 호출한다."""
    try:
        if not (config.persist_directory / "chroma.sqlite3").is_file():
            raise FileNotFoundError(
                f"Chroma DB를 찾을 수 없습니다: {config.persist_directory}"
            )
        database = chromadb.PersistentClient(
            path=str(config.persist_directory),
            settings=Settings(anonymized_telemetry=False),
        )
        collection = database.get_collection(
            config.collection_name, embedding_function=None
        )
        metadata = collection.metadata or {}
        if metadata.get("embedding_model") != config.embedding_model:
            raise ValueError("컬렉션의 임베딩 모델이 설정과 다르거나 정보가 없습니다.")
        dimensions = metadata.get("embedding_dimensions")
        if type(dimensions) is not int or dimensions <= 0:
            raise ValueError("컬렉션에 유효한 임베딩 차원 정보가 없습니다.")
        if config.embedding_model == kure.KURE_MODEL and (
            dimensions != kure.KURE_DIMENSIONS
            or any(
                metadata.get(key) != value for key, value in kure.KURE_METADATA.items()
            )
        ):
            raise ValueError(
                "KURE 컬렉션의 리비전, 입력 형식 또는 벡터 차원이 다릅니다."
            )
        distance_metric = (collection.configuration.get("hnsw") or {}).get("space")
        if distance_metric != config.distance_metric:
            raise ValueError(
                "컬렉션의 거리 기준이 설정과 일치하지 않습니다. "
                f"설정: {config.distance_metric}, 컬렉션: {distance_metric}"
            )
    except Exception as error:
        log_event(
            __name__,
            "retriever_initialization_failed",
            level=logging.ERROR,
            persist_directory=config.persist_directory,
            collection_name=config.collection_name,
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        raise

    log_event(
        __name__,
        "retriever_ready",
        persist_directory=config.persist_directory,
        collection_name=config.collection_name,
        embedding_model=config.embedding_model,
        embedding_dimensions=dimensions,
        distance_metric=distance_metric,
        search_method="dense",
    )
    return collection


def _parse_query_result(result: QueryResult) -> pd.DataFrame:
    """검색 응답의 열별 목록과 JSON 문자열을 청크 DataFrame으로 변환한다."""
    chunks: list[RetrievedChunk] = []
    for rank, (chunk_id, metadata, text, distance) in enumerate(
        zip(
            result["ids"][0],
            result["metadatas"][0],
            result["documents"][0],
            result["distances"][0],
            strict=True,
        ),
        start=1,
    ):
        try:
            row = decode_chunk_metadata(metadata)
            row.update(
                chunk_id=chunk_id, embedding_text=text, rank=rank, distance=distance
            )
            chunk = _CHUNK_ADAPTER.validate_python(row, strict=True)
        except (KeyError, TypeError, ValueError) as error:
            reason = (
                error.errors(include_input=False, include_url=False)
                if isinstance(error, ValidationError)
                else f"{type(error).__name__}: {error}"
            )
            log_event(
                __name__,
                "retrieval_chunk_skipped",
                level=logging.ERROR,
                chunk_id=chunk_id,
                rank=rank,
                reason=reason,
            )
            continue
        chunks.append(chunk)
        log_event(
            __name__,
            "retrieval_hit",
            context=chunk,
            rank=rank,
            distance=distance,
        )
    return pd.DataFrame(chunks, columns=list(RetrievedChunk.__annotations__))


def search_vector(
    vector: Sequence[float],
    *,
    collection: Collection,
    top_k: int,
    document_ids: Sequence[str] | None = None,
    preferred_types: Sequence[str] = (),
    bonus: float = 0.0,
    contains: Sequence[str] = (),
) -> pd.DataFrame:
    """벡터 하나로 검색한다. preferred_types의 청크는 cosine 점수에 bonus를 더해 정렬한다.

    가산점은 순위에만 쓰고 distance에는 원래 거리를 남긴다. contains를 주면 그중 하나라도
    본문에 적힌 청크만 찾는다. 가산점이 같은 청크끼리는 거리순이 바뀌지 않으므로, 선호 타입과
    나머지에서 top_k개씩 찾아 합치면 전체를 채점한 상위 top_k개와 같다.
    """
    scope = []
    if document_ids is not None:
        scope.append({"document_id": {"$in": list(document_ids)}})
    text_filter = None
    if contains:
        terms = [{"$contains": term} for term in contains]
        text_filter = terms[0] if len(terms) == 1 else {"$or": terms}
    searches = [(scope, 0.0)]
    if preferred_types and bonus:
        types = list(preferred_types)
        searches = [
            ([*scope, {"type": {"$in": types}}], bonus),
            ([*scope, {"type": {"$nin": types}}], 0.0),
        ]

    limit = min(top_k, collection.count())
    fields = ("ids", "metadatas", "documents", "distances")
    found = []
    for conditions, added in searches if limit else ():
        where = None
        if conditions:
            where = conditions[0] if len(conditions) == 1 else {"$and": conditions}
        result = collection.query(
            query_embeddings=[list(vector)],
            n_results=limit,
            where=where,
            where_document=text_filter,
            include=["documents", "metadatas", "distances"],
        )
        for row in zip(*(result[field][0] for field in fields), strict=True):
            found.append((row[-1] - added, row))
    found.sort(key=lambda item: item[0])
    rows = [row for _, row in found[:top_k]]
    return _parse_query_result(
        {field: [[row[i] for row in rows]] for i, field in enumerate(fields)}
    )


def retrieve_chunks(
    question: str,
    *,
    config: RetrievalConfig,
    collection: Collection,
    client: OpenAI,
    document_ids: Sequence[str] | None = None,
) -> pd.DataFrame:
    """질문을 임베딩해 상위 k개의 RetrievedChunk 행을 검색 순서로 반환한다.

    document_ids를 주면 그 문서 안에서만 찾는다. None이면 전체에서 찾는다.

    rank는 1부터 시작하며 distance는 컬렉션의 거리 기준을 따른다(기본 cosine).
    손상된 개별 행은 로그 후 제외한다. 질문·API·DB 오류는 호출자에게 전달한다.
    """
    # 아래 try에서 예외가 나면 실패한 작업명을 로그에 남긴다.
    stage = "question"
    log_event(
        __name__,
        "retrieval_started",
        top_k=config.top_k,
        search_method="dense",
        distance_metric=config.distance_metric,
    )
    try:
        if not question.strip():
            raise ValueError("질문은 비어 있을 수 없습니다.")
        if document_ids is not None and not document_ids:
            raise ValueError("검색할 문서 목록은 비어 있을 수 없습니다.")
        if config.embedding_model == kure.KURE_MODEL:
            token_count = kure.token_count(question)
        else:
            token_count = len(
                tiktoken.encoding_for_model(config.embedding_model).encode(
                    question, disallowed_special=()
                )
            )
        if token_count > MAX_INPUT_TOKENS:
            raise ValueError(
                f"질문이 임베딩 입력 한도를 초과했습니다: {token_count} 토큰"
            )

        stage = "search"
        count = collection.count()
        if count == 0:
            chunks = pd.DataFrame(columns=list(RetrievedChunk.__annotations__))
        else:
            stage = "embedding"
            vector = embed_texts(
                [question],
                client=client,
                model=config.embedding_model,
                log_module=__name__,
            )[0]
            if len(vector) != collection.metadata["embedding_dimensions"]:
                raise ValueError("질문 벡터의 차원이 컬렉션과 일치하지 않습니다.")
            stage = "search"
            # 거리 계산은 컬렉션 생성 시 지정한 metric을 따른다.
            # cosine 컬렉션의 distances는 1 - cosine_similarity이며 작을수록 가깝다.
            result = collection.query(
                query_embeddings=[vector],
                n_results=min(config.top_k, count),
                where=(
                    {"document_id": {"$in": list(document_ids)}}
                    if document_ids is not None
                    else None
                ),
                include=["documents", "metadatas", "distances"],
            )
            stage = "parse_result"
            chunks = _parse_query_result(result)
    except Exception as error:
        log_event(
            __name__,
            "retrieval_failed",
            level=logging.ERROR,
            stage=stage,
            reason=f"{type(error).__name__}: {error}",
        )
        raise

    log_event(
        __name__,
        "retrieval_completed",
        result_count=len(chunks),
    )
    return chunks
