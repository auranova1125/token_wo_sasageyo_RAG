from collections.abc import Iterator
from contextlib import contextmanager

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
def open_rag_chain(config: RagConfig) -> Iterator[Runnable[RagState, RagResult]]:
    """검증한 설정으로 재사용할 동기 RAG 체인을 열고 종료 시 API 연결을 닫는다.

    `with open_rag_chain(config) as chain` 안에서 run_rag()를 반복 호출한다.
    초기화·질문 처리 실패와 KeyboardInterrupt에도 클라이언트를 닫고 예외를 전달한다.
    """
    collection = open_collection(config.retrieval)
    api_client = OpenAI(timeout=60.0, max_retries=2)
    try:
        model = create_model(config.generation, client=api_client)
        retrieval_step = RunnableLambda(
            lambda state: retrieve_chunks(
                state["question"],
                config=config.retrieval,
                collection=collection,
                client=api_client,
            )
        )
        context_step = RunnableLambda(
            lambda state: build_context(
                state["chunks"], config.context, project_root=config.project_root
            )
        )
        answer_step = RunnableLambda(
            lambda state: generate_answer(
                state["question"], state["context"], model=model
            )
        )
        yield (
            RunnablePassthrough.assign(chunks=retrieval_step)
            | RunnablePassthrough.assign(context=context_step)
            | RunnablePassthrough.assign(answer=answer_step)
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
