from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pandas as pd
from langchain_core.runnables import (
    Runnable,
    RunnableLambda,
    RunnablePassthrough,
)
from openai import OpenAI

from src.common.logging_utils import log_event, log_run

from .config import RagConfig
from .context import build_context
from .generation import create_model, generate_answer
from .retrieval import open_collection, retrieve_chunks
from .schemas import RagResult, RagState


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
    retriever를 지정하면 고정된 검색 결과로 컨텍스트와 답변을 생성한다.
    """
    collection = open_collection(config.retrieval) if retriever is None else None
    api_client = OpenAI(timeout=60.0, max_retries=2)
    try:
        model = create_model(config.generation, client=api_client)

        def retrieval_step(state):
            if retriever is None:
                chunks = retrieve_chunks(
                    state["question"],
                    config=config.retrieval,
                    collection=collection,
                    client=api_client,
                )
            else:
                chunks = retriever(state["question"])
                log_event(__name__, "retrieval_reused", result_count=len(chunks))
            if capture is not None:
                capture["chunks"] = chunks
            return chunks

        def context_step(state):
            context = build_context(
                state["chunks"],
                config.context,
                project_root=config.project_root,
            )
            if capture is not None:
                capture["context"] = context
            return context

        def answer_step(state):
            answer = generate_answer(state["question"], state["context"], model=model)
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


def run_rag(question: str, chain: Runnable[RagState, RagResult]) -> RagResult:
    """준비한 체인에 독립적인 질문 한 건을 전달한다. 예외는 호출자에게 전달한다."""
    with log_run(__name__, "rag_run", question=question):
        result = chain.invoke({"question": question})
        log_event(__name__, "rag_answer", answer=result.answer, sources=result.sources)
        return result
