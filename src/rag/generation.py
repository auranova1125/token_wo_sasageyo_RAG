"""단일 질문에 대한 근거 기반 답변 생성."""

import logging

from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI
from openai import OpenAI

from src.common.logging_utils import log_event
from src.common.model import build_messages as prepare_messages
from src.common.model import create_model as create_shared_model
from src.common.model import generate_text

from .config import GenerationConfig
from .prompts import ANSWER_PROMPTS, PROMPT_VERSION, SYSTEM_PROMPT
from .schemas import RagContext

NO_EVIDENCE_ANSWER = "현재 제공된 자료에서 답변 근거를 확인할 수 없습니다."


def create_model(config: GenerationConfig, *, client: OpenAI) -> ChatOpenAI:
    """기존 실험에서 생성 설정으로 공통 모델을 준비한다."""
    return create_shared_model(config.model, client=client)


def build_messages(
    question: str, context: RagContext, *, system_prompt: str = SYSTEM_PROMPT
) -> list[BaseMessage]:
    """단일 질문용 프롬프트와 검색 근거를 결합한다."""
    return prepare_messages(question, context.content, system_prompt=system_prompt)


def generate_answer(
    question: str,
    context: RagContext,
    *,
    model: ChatOpenAI,
    prompt_version: str = PROMPT_VERSION,
) -> str:
    """질문과 컨텍스트로 답변 문자열을 반환하며 모델은 생성·종료하지 않는다.

    sources가 없으면 API 호출 없이 안내한다. 그 외에는 LCEL 체인으로 호출하고
    빈 답변·API 오류는 로그 후 전달한다. 질문·답변 전문은 run_rag()가 기록한다.
    """
    log_event(
        __name__,
        "generation_started",
        model=model.model_name,
        prompt_version=prompt_version,
    )
    try:
        if not context.sources:
            answer = NO_EVIDENCE_ANSWER
        else:
            messages = build_messages(
                question, context, system_prompt=ANSWER_PROMPTS[prompt_version]
            )
            answer = generate_text(messages, model=model, module_name=__name__)
    except Exception as error:
        log_event(
            __name__,
            "generation_failed",
            level=logging.ERROR,
            model=model.model_name,
            reason=f"{type(error).__name__}: {error}",
        )
        raise

    log_event(
        __name__,
        "generation_completed",
        model=model.model_name,
        model_used=bool(context.sources),
    )
    return answer
