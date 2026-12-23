import logging

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_openai import ChatOpenAI

from src.common.logging_utils import log_event

from .config import GenerationConfig
from .prompts import PROMPT_VERSION, SYSTEM_PROMPT
from .schemas import RagContext

NO_EVIDENCE_ANSWER = "현재 제공된 자료에서 답변 근거를 확인할 수 없습니다."


def build_messages(question: str, context: RagContext) -> list[BaseMessage]:
    """질문과 content만 모델 메시지로 구성한다. sources와 대화 이력은 전달하지 않는다."""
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


def validate_answer(answer: str) -> str:
    """비어 있는 모델 응답을 정상 답변으로 처리하지 않는다."""
    if not answer.strip():
        raise ValueError("모델의 답변이 비어 있습니다.")
    return answer


def create_model(config: GenerationConfig) -> ChatOpenAI:
    """여러 질문에서 재사용할 답변 모델을 준비한다."""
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

    log_event(
        __name__,
        "generation_ready",
        model=config.model,
        prompt_version=PROMPT_VERSION,
        api="responses",
        store=False,
    )
    return model


def generate_answer(question: str, context: RagContext, *, model: ChatOpenAI) -> str:
    """질문과 컨텍스트로 답변을 생성하고 근거 없음 분기·검증·로그를 처리한다."""
    log_event(
        __name__,
        "generation_started",
        question=question,
        model=model.model_name,
        prompt_version=PROMPT_VERSION,
    )
    try:
        if not context.sources:
            answer = NO_EVIDENCE_ANSWER
        else:
            answer_chain = (
                (lambda question: build_messages(question, context))
                | model
                | StrOutputParser()
                | validate_answer
            )
            answer = answer_chain.invoke(question)
    except Exception as error:
        log_event(
            __name__,
            "generation_failed",
            level=logging.ERROR,
            question=question,
            model=model.model_name,
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        raise

    log_event(
        __name__,
        "generation_completed",
        question=question,
        model=model.model_name,
        model_used=bool(context.sources),
        answer=answer,
    )
    return answer
