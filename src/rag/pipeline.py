"""단일 질문과 독립 멀티쿼리 실험의 실행 경로."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pandas as pd
from langchain_core.runnables import Runnable, RunnableLambda, RunnablePassthrough

from src.common.logging_utils import log_event, log_run

from .citation_review import review_citations
from .config import ContextConfig, RagConfig
from .context import build_context, document_rows
from .generation import generate_answer
from .schemas import RagContext, RagResult, RagState
from .search.multi_query import TOP_K
from .search.tool import open_rag_search


def build_ranked_context(
    chunks: pd.DataFrame, config: ContextConfig, *, project_root: Path
) -> RagContext:
    """단일 검색에서 문서 등장 순서와 원래 청크 순위로 출처 번호를 매긴다."""
    documents = document_rows(chunks, config)
    document_citations = {
        row["document_id"]: f"D{index}" for index, row in enumerate(documents, 1)
    }
    chunk_citations = {
        row.chunk_id: f"C{row.rank}" for row in chunks.itertuples(index=False)
    }
    return build_context(
        chunks,
        config,
        project_root=project_root,
        document_citations=document_citations,
        chunk_citations=chunk_citations,
    )


@contextmanager
def open_rag_chain(
    config: RagConfig,
    *,
    capture: dict[str, Any] | None = None,
    retriever: Callable[[str], pd.DataFrame] | None = None,
    rephrase_model: str | None = None,
) -> Generator[Runnable[RagState, RagResult], None, None]:
    """독립 질문용 체인을 연다. capture는 각 단계의 결과를 담으며 호출자가 비운다."""
    with open_rag_search(
        config, retriever=retriever, rephrase_model=rephrase_model
    ) as (tool, model):

        def search_step(state):
            result = tool.search(state["question"])
            if capture is not None:
                capture["chunks"] = result.chunks
            return result

        def context_step(state):
            result = state["search"]
            if result.selection and result.selection.message is not None:
                context = RagContext(content=[], sources=[])
            else:
                context = build_ranked_context(
                    result.chunks, config.context, project_root=config.project_root
                )
            if capture is not None:
                capture["context"] = context
            return context

        def answer_step(state):
            selection = state["search"].selection
            answer = selection.message if selection else None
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
            return RagResult(answer=answer, sources=state["context"].sources)

        yield (
            RunnablePassthrough.assign(search=RunnableLambda(search_step))
            | RunnablePassthrough.assign(context=RunnableLambda(context_step))
            | RunnableLambda(answer_step)
        )


@contextmanager
def open_multi_query_chain(
    config: RagConfig,
    *,
    capture: dict[str, Any] | None = None,
    rephrase_model: str | None = None,
) -> Generator[Runnable[RagState, RagResult], None, None]:
    """독립 멀티쿼리 실험의 필터 제외와 k 설정을 유지하며 공통 체인을 사용한다."""
    k = config.retrieval.top_k if config.retrieval.multi_query else TOP_K
    experiment = replace(
        config,
        metadata_filter=None,
        retrieval=replace(
            config.retrieval,
            multi_query=True,
            top_k=k,
            guided_search=False,
            rerank=False,
            rerank_types=(),
        ),
    )
    with open_rag_chain(
        experiment, capture=capture, rephrase_model=rephrase_model
    ) as chain:
        yield chain


def run_rag(question: str, chain: Runnable[RagState, RagResult]) -> RagResult:
    """준비한 체인에 독립적인 질문 한 건을 전달한다. 예외는 호출자에게 전달한다."""
    with log_run(__name__, "rag_run", question=question):
        result = chain.invoke({"question": question})
        log_event(__name__, "rag_answer", answer=result.answer, sources=result.sources)
        return result
