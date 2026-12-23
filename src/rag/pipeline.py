from __future__ import annotations

from langchain_core.runnables import Runnable, RunnablePassthrough

from .config import RagConfig
from .schemas import RagResult, RagState

# 각 모듈 구현 후 연결할 import
# from .context import build_context
# from .generation import build_answer_chain
# from .retrieval import open_collection, retrieve_chunks
# from src.common.logging_utils import log_event
# from langchain_core.runnables import RunnableLambda


def _compose_chain(
    *,
    retrieval_step: Runnable,
    context_step: Runnable,
    answer_chain: Runnable,
    result_builder: Runnable,
) -> Runnable[RagState, RagResult]:
    """질문·검색 청크·컨텍스트를 보존하면서 단계별 결과를 추가한다."""
    return (
        RunnablePassthrough.assign(chunks=retrieval_step)
        | RunnablePassthrough.assign(context=context_step)
        | RunnablePassthrough.assign(answer=answer_chain)
        | result_builder
    )


def build_rag_chain(config: RagConfig) -> Runnable[RagState, RagResult]:
    """설정으로 구성 요소를 준비하고 재사용할 체인을 만든다. 현재는 연결 골격이다."""
    # 초기화할 때 한 번만 구성한다. 설정·모델·검색 클라이언트도 이때 준비한다.
    # embedding_client = OpenAI(timeout=60.0, max_retries=2)
    # collection = open_collection(config.retrieval)
    # retrieval_step = RunnableLambda(
    #     lambda state: retrieve_chunks(
    #         state["question"], config=config.retrieval,
    #         collection=collection, client=embedding_client,
    #     )
    # )
    # context_step = RunnableLambda(
    #     lambda state: build_context(
    #         state["chunks"], config.context, project_root=config.project_root
    #     )
    # )
    # answer_chain = build_answer_chain(config.generation)
    # generation 모듈에서 메시지 구성 | ChatOpenAI | 출력 파서로 조합한다.
    # result_builder = RunnableLambda(
    #     lambda state: RagResult(
    #         answer=state["answer"], sources=state["context"].sources
    #     )
    # )
    # return _compose_chain(
    #     retrieval_step=retrieval_step, context_step=context_step,
    #     answer_chain=answer_chain, result_builder=result_builder,
    # )

    # 위 조합은 정상 경로다. 반환 형식과 로깅 구현 후 아래 분기·예외 처리를 연결한다.
    # - 검색 결과나 사용 가능한 근거가 없으면 모델 호출 없이 확인 불가 안내 반환
    # - 일부 이미지 실패는 컨텍스트 구성에서 기록하고 다른 근거로 진행
    # - 검색·모델 API 예외는 단계·사유를 기록하고 실패 안내 반환
    raise NotImplementedError(
        "LCEL 구성 요소는 아직 구현 전입니다. 검색·컨텍스트·생성 모듈을 연결해야 합니다."
    )


def run_rag(question: str, chain: Runnable[RagState, RagResult]) -> RagResult:
    """준비된 체인에 독립적인 질문 한 건을 전달한다."""
    return chain.invoke({"question": question})
