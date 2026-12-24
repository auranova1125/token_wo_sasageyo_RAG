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


def build_rag_chain(config: RagConfig) -> Runnable[RagState, RagResult]:
    """리소스를 한 번 준비하고 검색·컨텍스트·답변 생성 단계를 연결한다."""
    collection = open_collection(config.retrieval)
    embedding_client = OpenAI(timeout=60.0, max_retries=2)
    try:
        model = create_model(config.generation)
    except Exception:
        embedding_client.close()
        raise

    retrieval_step = RunnableLambda(
        lambda state: retrieve_chunks(
            state["question"],
            config=config.retrieval,
            collection=collection,
            client=embedding_client,
        )
    )
    context_step = RunnableLambda(
        lambda state: build_context(
            state["chunks"], config.context, project_root=config.project_root
        )
    )
    answer_step = RunnableLambda(
        lambda state: generate_answer(state["question"], state["context"], model=model)
    )
    return (
        RunnablePassthrough.assign(chunks=retrieval_step)
        | RunnablePassthrough.assign(context=context_step)
        | RunnablePassthrough.assign(answer=answer_step)
        | RunnableLambda(
            lambda state: RagResult(
                answer=state["answer"], sources=state["context"].sources
            )
        )
    )


def run_rag(question: str, chain: Runnable[RagState, RagResult]) -> RagResult:
    """준비한 체인에 독립적인 질문 한 건을 전달한다. 예외는 호출자에게 전달한다."""
    with log_run(__name__, "rag_run", question=question):
        result = chain.invoke({"question": question})
        log_event(__name__, "rag_answer", answer=result.answer, sources=result.sources)
        return result
