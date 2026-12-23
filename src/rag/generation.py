import logging

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import Runnable, RunnableBranch, RunnableLambda
from langchain_openai import ChatOpenAI

from src.common.logging_utils import log_event

from .config import GenerationConfig
from .prompts import PROMPT_VERSION, SYSTEM_PROMPT
from .schemas import RagState

NO_EVIDENCE_ANSWER = "현재 제공된 자료에서 답변 근거를 확인할 수 없습니다."


def build_messages(state: RagState) -> list[BaseMessage]:
    """질문과 content만 모델 메시지로 구성한다. sources와 대화 이력은 전달하지 않는다."""
    question = state["question"]
    context = state["context"]
    if not question.strip():
        raise ValueError("질문은 비어 있을 수 없습니다.")
    if not context.content:
        raise ValueError("모델에 전달할 컨텍스트가 없습니다.")
    return [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(
            content_blocks=[
                {"type": "text", "text": f"사용자 질문:\n{question}\n\n참고자료:"},
                *context.content,
            ]
        ),
    ]


def _check_answer(answer: str) -> str:
    """비어 있는 모델 응답을 정상 답변으로 처리하지 않는다."""
    if not answer.strip():
        raise ValueError("모델의 답변이 비어 있습니다.")
    return answer


def build_answer_chain(config: GenerationConfig) -> Runnable[RagState, str]:
    """메시지 구성·모델·문자열 파서를 연결한다. 모델은 여러 질문에서 재사용한다."""
    try:
        model = ChatOpenAI(
            model=config.model,
            use_responses_api=True,
            store=False,
            timeout=60.0,
            max_retries=2,
        )
    except Exception as error:
        log_event(
            __name__,
            "generation_initialization_failed",
            level=logging.ERROR,
            model=config.model,
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        raise

    answer_chain = (
        RunnableLambda(build_messages)
        | model
        | StrOutputParser()
        | RunnableLambda(_check_answer)
    )
    chain = RunnableBranch(
        (
            lambda state: not state["context"].sources,
            RunnableLambda(lambda state: NO_EVIDENCE_ANSWER),
        ),
        answer_chain,
    )
    log_event(
        __name__,
        "generation_ready",
        model=config.model,
        prompt_version=PROMPT_VERSION,
        api="responses",
        store=False,
    )
    # LCEL의 시작·종료·오류 이벤트로 기록한다. 오류는 상위 파이프라인에 전달한다.
    return chain.with_listeners(
        on_start=lambda run: log_event(
            __name__,
            "generation_started",
            question=run.inputs.get("question"),
            model=config.model,
            prompt_version=PROMPT_VERSION,
        ),
        on_end=lambda run: log_event(
            __name__,
            "generation_completed",
            question=run.inputs.get("question"),
            model=config.model,
            used_model=bool(run.inputs["context"].sources),
            answer=(run.outputs or {}).get("output"),
        ),
        on_error=lambda run: log_event(
            __name__,
            "generation_failed",
            level=logging.ERROR,
            question=run.inputs.get("question"),
            model=config.model,
            reason=run.error,
        ),
    )
