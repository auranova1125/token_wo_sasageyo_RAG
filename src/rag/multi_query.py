"""타입 유도 Multi-query와 RRF를 기존 RAG 단계에 연결한다."""

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import pandas as pd
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import Runnable, RunnableLambda, RunnablePassthrough
from openai import OpenAI

from src.common.logging_utils import log_event

from .config import GenerationConfig, RagConfig, RetrievalConfig
from .context import build_context
from .generation import create_model, generate_answer
from .multi_query_prompts import TYPE_PROMPT, TYPE_PROMPT_VERSION
from .retrieval import open_collection, retrieve_chunks
from .rrf import fuse_rankings
from .schemas import RagResult, RagState

QUERY_COUNT = 3
TOP_K = 10
RRF_C = 60


def generate_search_queries(question: str, *, model: Any) -> list[str]:
    """원본과 재표현 질문 3개를 반환한다. 오류 시 기존 중복 검사 정책을 따른다."""
    if not question.strip():
        raise ValueError("질문은 비어 있을 수 없습니다.")
    message = model.invoke([SystemMessage(content=TYPE_PROMPT), HumanMessage(content=question)])
    usage = message.usage_metadata
    log_event(
        __name__,
        "token_usage",
        api="responses",
        model=getattr(model, "model_name", None),
        usage_source="api" if usage is not None else "unavailable",
        usage=usage,
    )
    content = message.content
    if not isinstance(content, str):
        content = "".join(
            block.get("text", "") for block in content if isinstance(block, dict)
        )
    variants = json.loads(content)
    if (
        not isinstance(variants, list)
        or len(variants) != QUERY_COUNT
        or not all(isinstance(q, str) and q.strip() for q in variants)
    ):
        raise ValueError("재표현 응답은 비어 있지 않은 질문 3개의 JSON 배열이어야 합니다.")
    queries = [question, *(q.strip() for q in variants)]
    if len({" ".join(q.split()).casefold() for q in queries}) != len(queries):
        raise ValueError("원본 또는 재표현 질문이 중복되었습니다.")
    log_event(
        __name__,
        "multi_query_generated",
        prompt_version=TYPE_PROMPT_VERSION,
        model=getattr(model, "model_name", None),
        queries=queries,
    )
    return queries


def retrieve_multi_query_chunks(
    question: str,
    *,
    config: RetrievalConfig,
    collection: Any,
    client: OpenAI,
    model: Any,
    document_ids: Sequence[str] | None = None,
) -> pd.DataFrame:
    """선택한 문서에서 질문별 상위 k개를 검색해 RRF로 합친다."""
    queries = generate_search_queries(question, model=model)
    # 독립 멀티쿼리 실험은 기존의 고정 k=10을 사용한다.
    k = config.top_k if config.multi_query else TOP_K
    search_config = replace(config, top_k=k)
    rankings = []
    searches = []
    for query in queries:
        found = retrieve_chunks(
            query,
            config=search_config,
            collection=collection,
            client=client,
            document_ids=document_ids,
        )
        rankings.append(found)
        entries = [
            {"chunk_id": row["chunk_id"], "rank": int(row["rank"]), "distance": row["distance"]}
            for row in found.to_dict(orient="records")
        ]
        searches.append({"query": query, "results": entries})
    chunks, fused = fuse_rankings(rankings, constant=RRF_C, top_k=k)
    log_event(
        __name__,
        "multi_query_details",
        prompt_version=TYPE_PROMPT_VERSION,
        document_ids=document_ids,
        rrf_constant=RRF_C,
        model=getattr(model, "model_name", None),
        searches=searches,
        fused=fused,
    )
    return chunks


@contextmanager
def open_multi_query_chain(
    config: RagConfig,
    *,
    capture: dict[str, Any] | None = None,
    rephrase_model: str | None = None,
) -> Iterator[Runnable[RagState, RagResult]]:
    """기존 RAG와 동일한 컨텍스트·답변 단계를 가진 독립 체인을 연다.

    REPHRASE_MODEL에 해당하는 rephrase_model을 생략하면 답변 생성 모델을
    함께 사용한다. API 클라이언트는 체인 종료 시 닫는다. 질의마다 capture를
    비우는 것은 호출자의 책임이다.
    """
    collection = open_collection(config.retrieval)
    api_client = OpenAI(timeout=60.0, max_retries=2)
    try:
        answer_model = create_model(config.generation, client=api_client)
        query_model = answer_model
        if rephrase_model is not None and rephrase_model != config.generation.model:
            if not rephrase_model.strip():
                raise ValueError("재표현 모델은 비어 있을 수 없습니다.")
            query_model = create_model(
                GenerationConfig(model=rephrase_model), client=api_client
            )

        def retrieval_step(state):
            chunks = retrieve_multi_query_chunks(
                state["question"],
                config=config.retrieval,
                collection=collection,
                client=api_client,
                model=query_model,
            )
            if capture is not None:
                capture["chunks"] = chunks
            return chunks

        def context_step(state):
            context = build_context(
                state["chunks"], config.context, project_root=config.project_root
            )
            if capture is not None:
                capture["context"] = context
            return context

        def answer_step(state):
            answer = generate_answer(state["question"], state["context"], model=answer_model)
            if capture is not None:
                capture["answer"] = answer
            return answer

        yield (
            RunnablePassthrough.assign(chunks=RunnableLambda(retrieval_step))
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
