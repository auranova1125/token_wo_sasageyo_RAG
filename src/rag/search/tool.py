"""문서 범위를 적용해 순위표를 반환하는 공통 검색 도구."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Literal

import pandas as pd
from chromadb.api.models.Collection import Collection
from langchain_openai import ChatOpenAI
from openai import OpenAI

from src.common.logging_utils import log_event
from src.common.model import create_model
from src.data_pipeline.storage import decode_chunk_metadata

from ..config import RagConfig
from ..schemas import RetrievedChunk, SearchResult, SourceReference
from .guided_search import check_section_vectors, retrieve_guided_chunks
from .metadata_filter import DocumentSelection, MetadataFilter, SearchScope
from .multi_query import retrieve_multi_query_chunks
from .reranking import CANDIDATE_K, rerank_chunks
from .retrieval import open_collection, retrieve_chunks
from .type_aware_rrf import augment_rrf_candidates


@dataclass
class RagSearch:
    """질문마다 재사용하는 검색 자원과 검색 도구."""

    config: RagConfig
    client: OpenAI
    collection: Collection | None
    metadata_filter: MetadataFilter | None
    query_model: ChatOpenAI
    retriever: Callable[[str], pd.DataFrame] | None
    rerank_model: ChatOpenAI | None = None

    def read_source(self, source: SourceReference) -> dict | None:
        """직전 인용의 문서 또는 청크를 임베딩 없이 다시 읽는다."""
        if self.collection is None:
            raise ValueError("원본 출처 조회에는 컬렉션이 필요합니다.")
        if "chunk_id" in source:
            stored = self.collection.get(
                ids=[source["chunk_id"]], include=["metadatas"]
            )
        else:
            stored = self.collection.get(
                where={"document_id": source["document_id"]},
                limit=1,
                include=["metadatas"],
            )
        if not stored["ids"]:
            return None
        row = decode_chunk_metadata(stored["metadatas"][0])
        if row["document_id"] != source["document_id"]:
            return None
        row["chunk_id"] = stored["ids"][0]
        return row

    def search(
        self,
        question: str,
        *,
        search_round: int = 1,
        scope: SearchScope | Literal["fixed"] | None = None,
        document_ids: tuple[str, ...] | None = None,
        candidates: tuple[str, ...] = (),
    ) -> SearchResult:
        """문서 선택 후 단일 검색 또는 멀티쿼리·RRF를 수행한다.

        scope가 생략되면 명시한 문서 ID를 사용하거나 기존 단일 질문 필터를 실행한다.
        fixed는 전체 문서(None)도 재검색에서 그대로 유지한다.
        저장된 순위표를 주입한 실험에서는 필터와 DB를 건너뛴다.
        """

        def log_skip(reason: str, result_count: int) -> None:
            log_event(
                __name__,
                "reranking_skipped",
                number=search_round,
                method="rag",
                reason=reason,
                result_count=result_count,
            )

        if self.retriever is not None:
            chunks = self.retriever(question)
            log_event(__name__, "retrieval_reused", result_count=len(chunks))
            log_skip("retrieval_reused", len(chunks))
            return SearchResult(None, chunks)

        if scope is None:
            scope = "fixed" if document_ids is not None else "all"
        selection = None
        if scope == "fixed":
            if document_ids == ():
                raise ValueError("검색할 문서 목록이 비어 있습니다.")
            selection = DocumentSelection("확정한 문서 범위", document_ids)
        elif self.metadata_filter is not None:
            selection = self.metadata_filter.select(
                question,
                scope=scope,
                previous=document_ids or (),
                candidates=candidates,
            )
            document_ids = selection.document_ids
            if selection.message is not None:
                log_skip("document_selection_stopped", 0)
                return SearchResult(
                    selection,
                    pd.DataFrame(columns=list(RetrievedChunk.__annotations__)),
                )

        options = {
            "config": self.config.retrieval,
            "collection": self.collection,
            "client": self.client,
            "document_ids": document_ids,
        }
        if self.config.retrieval.multi_query:
            retrieval = self.config.retrieval
            if retrieval.rerank:
                options["config"] = replace(retrieval, top_k=CANDIDATE_K)
            search = (
                retrieve_guided_chunks
                if retrieval.guided_search
                else retrieve_multi_query_chunks
            )
            chunks = search(question, model=self.query_model, **options)
            if retrieval.rerank:
                if retrieval.rerank_types:
                    chunks = augment_rrf_candidates(
                        question,
                        chunks,
                        enabled=retrieval.rerank_types,
                        model=self.query_model,
                        collection=self.collection,
                        client=self.client,
                        embedding_model=retrieval.embedding_model,
                        document_ids=document_ids,
                    )
                chunks = rerank_chunks(
                    question,
                    chunks,
                    model=self.rerank_model
                    if self.rerank_model is not None
                    else self.query_model,
                    search_round=search_round,
                )
            else:
                log_skip("rerank_disabled", len(chunks))
        else:
            chunks = retrieve_chunks(question, **options)
            log_skip("single_query", len(chunks))
        return SearchResult(selection, chunks)


@contextmanager
def open_rag_search(
    config: RagConfig,
    *,
    retriever: Callable[[str], pd.DataFrame] | None = None,
    rephrase_model: str | None = None,
) -> Generator[tuple[RagSearch, ChatOpenAI], None, None]:
    """검색 도구와 답변 모델을 별도로 반환하고 종료 시 API 연결을 닫는다."""
    collection = open_collection(config.retrieval) if retriever is None else None
    if collection is not None and config.retrieval.guided_search:
        check_section_vectors(collection)
    client = OpenAI(timeout=60.0, max_retries=2)
    try:
        models = {}

        def stage_model(name: str) -> ChatOpenAI:
            if name not in models:
                models[name] = create_model(name, client=client)
            return models[name]

        model = stage_model(config.generation.model)
        if rephrase_model is not None and not rephrase_model.strip():
            raise ValueError("재표현 모델은 비어 있을 수 없습니다.")
        query_name = (
            rephrase_model or config.retrieval.query_model or config.generation.model
        )
        query_model = stage_model(query_name)
        rerank_model = None
        if config.retrieval.rerank:
            rerank_model = stage_model(config.retrieval.rerank_model or query_name)
        metadata_filter = None
        if (
            retriever is None
            and config.metadata_filter is not None
            and config.metadata_filter.enabled
        ):
            metadata_filter = MetadataFilter(config.metadata_filter, client=client)
        tool = RagSearch(
            config,
            client,
            collection,
            metadata_filter,
            query_model,
            retriever,
            rerank_model,
        )
        yield tool, model
    finally:
        client.close()
