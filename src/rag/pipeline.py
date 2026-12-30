from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import pandas as pd
from langchain_core.runnables import (
    Runnable,
    RunnableLambda,
    RunnablePassthrough,
)
from openai import OpenAI

from src.common.logging_utils import log_event, log_run

from .citation_review import review_citations
from .config import RagConfig
from .context import build_context
from .generation import create_model, generate_answer
from .guided_search import check_section_vectors, retrieve_guided_chunks
from .metadata_filter import MetadataFilter
from .multi_query import retrieve_multi_query_chunks
from .reranking import CANDIDATE_K, rerank_chunks
from .retrieval import open_collection, retrieve_chunks
from .schemas import RagContext, RagResult, RagState, RetrievedChunk
from .type_aware_rrf import augment_rrf_candidates


@contextmanager
def open_rag_chain(
    config: RagConfig,
    *,
    capture: dict[str, Any] | None = None,
    retriever: Callable[[str], pd.DataFrame] | None = None,
) -> Iterator[Runnable[RagState, RagResult]]:
    """검증한 설정으로 재사용할 동기 RAG 체인을 열고 종료 시 API 연결을 닫는다.

    `with open_rag_chain(config) as chain` 안에서 run_rag()를 반복 호출한다.
    초기화·질문 처리 실패와 KeyboardInterrupt에도 클라이언트를 닫고 예외를 전달한다.
    capture를 지정하면 완료한 단계의 중간값을 담는다. 반복 실행 전 호출자가 비운다.
    retriever를 지정하면 필터와 DB 검색을 건너뛰고 저장된 순위로 답변을 생성한다.
    메타데이터 필터를 켜면 고른 문서에서만 검색하고, 고르지 못하면 안내 문구로 답한다.
    멀티쿼리는 원본 질문으로 선택한 문서 범위에서 모든 검색을 수행한다.
    guided_search를 켜면 멀티쿼리 단계를 타입 가산점·문서별 검색어 방식으로 바꾼다.
    리랭킹을 켜면 RRF 후보를 유형별로 보강한 뒤 원본 질문으로 재정렬한다.
    """
    # 후보 검색 깊이만 늘리고 평가 설정의 최종 top_k는 유지한다.
    search_config = config.retrieval
    if config.retrieval.rerank:
        search_config = replace(
            config.retrieval, top_k=CANDIDATE_K, rerank=False, rerank_types=()
        )
    collection = open_collection(config.retrieval) if retriever is None else None
    guided = config.retrieval.multi_query and config.retrieval.guided_search
    if guided and collection is not None:
        check_section_vectors(collection)
    api_client = OpenAI(timeout=60.0, max_retries=2)
    try:
        model = create_model(config.generation, client=api_client)
        metadata_filter = None
        if (
            retriever is None
            and config.metadata_filter is not None
            and config.metadata_filter.enabled
        ):
            metadata_filter = MetadataFilter(config.metadata_filter, client=api_client)

        def selection_step(state):
            if metadata_filter is None:
                return None
            return metadata_filter.select(state["question"])

        def stop_message(state):
            """문서를 고르지 못했을 때의 안내 문구. 있으면 검색과 답변을 건너뛴다."""
            selection = state["selection"]
            return selection.message if selection is not None else None

        def retrieval_step(state):
            selection = state["selection"]
            if stop_message(state) is not None:
                chunks = pd.DataFrame(columns=list(RetrievedChunk.__annotations__))
            elif retriever is not None:
                chunks = retriever(state["question"])
                log_event(__name__, "retrieval_reused", result_count=len(chunks))
            else:
                options = {
                    "config": search_config,
                    "collection": collection,
                    "client": api_client,
                    "document_ids": selection.document_ids if selection else None,
                }
                if config.retrieval.multi_query:
                    search = (
                        retrieve_guided_chunks
                        if guided
                        else retrieve_multi_query_chunks
                    )
                    chunks = search(state["question"], model=model, **options)
                    if config.retrieval.rerank:
                        if config.retrieval.rerank_types:
                            chunks = augment_rrf_candidates(
                                state["question"],
                                chunks,
                                enabled=config.retrieval.rerank_types,
                                model=model,
                                collection=collection,
                                client=api_client,
                                embedding_model=config.retrieval.embedding_model,
                                document_ids=options["document_ids"],
                            )
                        chunks = rerank_chunks(state["question"], chunks, model=model)
                else:
                    chunks = retrieve_chunks(state["question"], **options)
            if capture is not None:
                capture["chunks"] = chunks
            return chunks

        def context_step(state):
            if stop_message(state) is not None:
                context = RagContext(content=[], sources=[])
            else:
                context = build_context(
                    state["chunks"],
                    config.context,
                    project_root=config.project_root,
                )
            if capture is not None:
                capture["context"] = context
            return context

        def answer_step(state):
            answer = stop_message(state)
            if answer is None:
                answer = generate_answer(
                    state["question"],
                    state["context"],
                    model=model,
                    prompt_version=config.generation.prompt_version,
                )
                if config.generation.citation_review and state["context"].sources:
                    answer = review_citations(
                        state["question"], state["context"], answer, model=model
                    )
            if capture is not None:
                capture["answer"] = answer
            return answer

        yield (
            RunnablePassthrough.assign(selection=RunnableLambda(selection_step))
            | RunnablePassthrough.assign(chunks=RunnableLambda(retrieval_step))
            | RunnablePassthrough.assign(context=RunnableLambda(context_step))
            | RunnablePassthrough.assign(answer=RunnableLambda(answer_step))
            | RunnableLambda(
                lambda state: RagResult(
                    answer=state["answer"], sources=state["context"].sources
                )
            )
        )
    finally:
        api_client.close()


def run_rag(question: str, chain: Runnable[RagState, RagResult]) -> RagResult:
    """준비한 체인에 독립적인 질문 한 건을 전달한다. 예외는 호출자에게 전달한다."""
    with log_run(__name__, "rag_run", question=question):
        result = chain.invoke({"question": question})
        log_event(__name__, "rag_answer", answer=result.answer, sources=result.sources)
        return result
