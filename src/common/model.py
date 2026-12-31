"""Responses API 모델과 텍스트·이미지 메시지 처리."""

import logging

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.messages.content import ImageContentBlock, TextContentBlock
from langchain_core.output_parsers import StrOutputParser
from langchain_openai import ChatOpenAI
from openai import OpenAI

from .local_vlm import QWEN_MODEL, LocalVLMClient
from .logging_utils import log_event


def build_messages(
    question: str,
    content: list[TextContentBlock | ImageContentBlock],
    *,
    system_prompt: str,
) -> list[BaseMessage]:
    """질문과 텍스트·이미지 블록으로 시스템·사용자 메시지를 구성한다.

    content 안의 인용 정보와 실제 이미지를 포함한다. sources와 대화 이력은 별도로 넣지 않는다.
    빈 질문이나 빈 content는 ValueError로 알린다.
    """
    if not question.strip():
        raise ValueError("질문은 비어 있을 수 없습니다.")
    if not content:
        raise ValueError("모델에 전달할 컨텍스트가 없습니다.")
    return [
        SystemMessage(content=system_prompt),
        HumanMessage(
            content_blocks=[
                {"type": "text", "text": f"사용자 질문:\n{question}\n\n참고자료:"},
                *content,
            ]
        ),
    ]


def validate_answer(answer: str) -> str:
    """비어 있는 모델 응답을 정상 답변으로 처리하지 않는다."""
    if not answer.strip():
        raise ValueError("모델의 답변이 비어 있습니다.")
    return answer


def log_token_usage(message: AIMessage, *, module_name: str) -> AIMessage:
    """문자열 변환 전에 API 사용량을 기록하고 같은 메시지를 다음 단계로 반환한다."""
    usage = message.usage_metadata
    log_event(
        module_name,
        "token_usage",
        api="chat.completions"
        if message.response_metadata.get("model_name") == QWEN_MODEL
        else "responses",
        model=message.response_metadata.get("model_name"),
        usage_source="api" if usage is not None else "unavailable",
        usage=usage,
    )
    return message


def create_model(model_name: str, *, client: OpenAI) -> ChatOpenAI:
    """호출자가 소유한 동기 클라이언트로 답변 모델을 준비한다. API는 호출하지 않는다.

    클라이언트의 수명은 호출자가 관리한다.
    """
    try:
        local = isinstance(client, LocalVLMClient)
        model = ChatOpenAI(
            model=model_name,
            use_responses_api=not local,
            store=None if local else False,
            timeout=300.0 if local else 60.0,
            max_retries=0 if local else 2,
            **(
                {
                    "base_url": str(client.base_url),
                    "temperature": 0.0,
                    "max_tokens": 4096,
                }
                if local
                else {}
            ),
            client=client.chat.completions,
            root_client=client,
            api_key=client.api_key,
        )
    except Exception as error:
        log_event(
            __name__,
            "generation_initialization_failed",
            level=logging.ERROR,
            model=model_name,
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        raise

    log_event(
        __name__,
        "generation_ready",
        model=model_name,
        api="chat.completions" if local else "responses",
        store=False,
    )
    return model


def generate_text(
    messages: list[BaseMessage], *, model: ChatOpenAI, module_name: str
) -> str:
    """모델 응답의 토큰을 기록하고 비어 있지 않은 텍스트만 반환한다."""
    chain = (
        model
        | (lambda message: log_token_usage(message, module_name=module_name))
        | StrOutputParser()
        | validate_answer
    )
    return chain.invoke(messages)
