"""vLLM의 로컬 Chat Completions 연결과 구조화 응답 변환."""

import json
import logging
from time import perf_counter
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
from openai import OpenAI

from .logging_utils import log_event

QWEN_MODEL = "Qwen/Qwen3-VL-8B-Instruct-FP8"
QWEN_REVISION = "9cdc6310a8cb770ce18efaf4e9935334512aee45"


def validate_endpoint(endpoint: str) -> str:
    """외부 호스트나 프록시를 통해 문서가 전송되지 않도록 루프백만 허용한다."""
    url = urlsplit(endpoint)
    if (
        url.scheme != "http"
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.netloc != f"127.0.0.1:{url.port}"
        or url.path.rstrip("/") != "/v1"
        or url.query
        or url.fragment
    ):
        raise ValueError(
            "로컬 모델 주소는 http://127.0.0.1:<port>/v1 형식이어야 합니다."
        )
    return endpoint.rstrip("/")


class LocalVLMClient(OpenAI):
    """외부 API 키와 시스템 프록시를 사용하지 않는 로컬 모델 전용 클라이언트."""

    def __init__(self, endpoint: str, *, transport=None):
        base = validate_endpoint(endpoint)

        def request_started(request):
            if str(request.url) != f"{base}/chat/completions":
                raise ValueError(
                    "로컬 모델의 Chat Completions 경로만 사용할 수 있습니다."
                )
            payload = json.loads(request.content)
            if payload["model"] != QWEN_MODEL:
                raise ValueError("설정한 로컬 모델과 요청 모델이 다릅니다.")
            images = [
                item["image_url"]["url"]
                for message in payload["messages"]
                if isinstance(message["content"], list)
                for item in message["content"]
                if item["type"] == "image_url"
            ]
            if any(not url.startswith("data:image/") for url in images):
                raise ValueError("로컬 원본 이미지의 데이터 URL만 허용합니다.")
            if "response_format" not in payload and payload.get("stream"):
                raise ValueError("로컬 질답은 단일 완성 응답을 사용합니다.")
            request.extensions["started"] = perf_counter()
            log_event(
                __name__,
                "local_vlm_request",
                endpoint=base,
                payload_bytes=len(request.content),
                image_count=len(images),
            )

        def response_received(response):
            log_event(
                __name__,
                "local_vlm_response",
                endpoint=base,
                status=response.status_code,
                elapsed_seconds=perf_counter() - response.request.extensions["started"],
            )

        http = httpx.Client(
            trust_env=False,
            follow_redirects=False,
            transport=transport,
            event_hooks={"request": [request_started], "response": [response_received]},
        )
        super().__init__(
            api_key="local-vllm",
            base_url=base,
            http_client=http,
            timeout=300.0,
            max_retries=0,
        )


def model_api(model):
    """공통 모델의 실제 전송 방식에 맞춰 로그에 API 이름을 남긴다."""
    return (
        "chat.completions"
        if isinstance(getattr(model, "root_client", None), LocalVLMClient)
        else "responses"
    )


def parse_structured(client, *, model, instructions, input, text_format):
    """필터와 인용 검수에서 기존 Responses API와 로컬 JSON 스키마 응답을 연결한다."""
    if not isinstance(client, LocalVLMClient):
        return client.responses.parse(
            model=model,
            store=False,
            instructions=instructions,
            input=input,
            text_format=text_format,
        )

    if isinstance(input, str):
        content = input
    else:
        content = []
        for item in input[0]["content"]:
            if item["type"] == "input_text":
                content.append({"type": "text", "text": item["text"]})
            elif item["type"] == "input_image" and item["image_url"].startswith(
                "data:image/"
            ):
                content.append(
                    {"type": "image_url", "image_url": {"url": item["image_url"]}}
                )
            else:
                raise ValueError("원본 이미지와 텍스트만 허용합니다.")
    result = None
    try:
        result = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": instructions},
                {"role": "user", "content": content},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": text_format.__name__,
                    "schema": text_format.model_json_schema(),
                },
            },
            temperature=0.0,
            max_tokens=4096,
        )
        choice = result.choices[0]
        if choice.finish_reason != "stop":
            raise ValueError(
                f"구조화 응답이 완성되지 않았습니다: {choice.finish_reason}"
            )
        parsed = text_format.model_validate_json(choice.message.content)
    except Exception as error:
        if result is not None and result.usage is not None:
            log_event(
                __name__,
                "token_usage",
                api="chat.completions",
                model=result.model,
                usage_source="api",
                usage={
                    "input_tokens": result.usage.prompt_tokens,
                    "output_tokens": result.usage.completion_tokens,
                    "total_tokens": result.usage.total_tokens,
                },
            )
        log_event(
            __name__,
            "local_vlm_structured_failed",
            level=logging.ERROR,
            schema=text_format.__name__,
            error_type=type(error).__name__,
        )
        raise
    usage = result.usage
    return SimpleNamespace(
        model=result.model,
        output_parsed=parsed,
        usage=SimpleNamespace(
            input_tokens=usage.prompt_tokens,
            output_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
        ),
    )
