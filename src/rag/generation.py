import logging

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_openai import ChatOpenAI
from openai import OpenAI

from src.common.logging_utils import log_event

from .config import GenerationConfig
from .prompts import ANSWER_PROMPTS, PROMPT_VERSION, SYSTEM_PROMPT
from .schemas import RagContext

NO_EVIDENCE_ANSWER = "현재 제공된 자료에서 답변 근거를 확인할 수 없습니다."


def build_messages(
    question: str, context: RagContext, *, system_prompt: str = SYSTEM_PROMPT
) -> list[BaseMessage]:
    """질문과 RagContext.content로 시스템·사용자 메시지 두 개를 반환한다.

    content 안의 인용 정보와 실제 이미지를 포함한다. sources와 대화 이력은 별도로 넣지 않는다.
    빈 질문이나 빈 content는 ValueError로 알린다.
    """
    if not question.strip():
        raise ValueError("질문은 비어 있을 수 없습니다.")
    if not context.content:
        raise ValueError("모델에 전달할 컨텍스트가 없습니다.")
    return [
        SystemMessage(content=system_prompt),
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


def _log_token_usage(message: AIMessage) -> AIMessage:
    """문자열 변환 전에 API 사용량을 기록하고 같은 메시지를 다음 단계로 반환한다."""
    usage = message.usage_metadata
    log_event(
        __name__,
        "token_usage",
        api="responses",
        model=message.response_metadata.get("model_name"),
        usage_source="api" if usage is not None else "unavailable",
        usage=usage,
    )
    return message


def create_model(config: GenerationConfig, *, client: OpenAI) -> ChatOpenAI:
    """호출자가 소유한 동기 클라이언트로 답변 모델을 준비한다. API는 호출하지 않는다.

    반환 모델은 질문마다 재사용하며 클라이언트 종료는 open_rag_chain()이 담당한다.
    """
    try:
        model = ChatOpenAI(
            model=config.model,
            use_responses_api=True,
            store=False,
            timeout=60.0,
            max_retries=2,
            client=client.chat.completions,
            root_client=client,
            api_key=client.api_key,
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
        prompt_version=config.prompt_version,
        api="responses",
        store=False,
    )
    return model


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
            answer_chain = (
                (
                    lambda question: build_messages(
                        question, context, system_prompt=ANSWER_PROMPTS[prompt_version]
                    )
                )
                | model
                | _log_token_usage
                | StrOutputParser()
                | validate_answer
            )
            answer = answer_chain.invoke(question)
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
