"""제목 판단·도식 변환·이미지 캡션 생성에 사용하는 구조화 모델 요청·캐시·사용량 기록."""

import base64
import hashlib
import json
from pathlib import Path
from threading import Lock

from src.common.logging_utils import log_event

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL = "gpt-6-luna"
CACHE = PROJECT_ROOT / "data" / "processed" / "llm_sections"

_client = None
_client_lock = Lock()


def get_client():
    """처음 요청할 때 OpenAI 클라이언트를 만들고 이후 호출에서 재사용한다."""
    global _client
    with _client_lock:
        if _client is None:
            from dotenv import load_dotenv
            from openai import OpenAI

            load_dotenv(PROJECT_ROOT / ".env")
            _client = OpenAI()
    return _client


def request_structured_response(
    task,
    document_id,
    instructions,
    text,
    schema,
    force=False,
    model=MODEL,
    cache=CACHE,
    image=None,
    key_text=None,
):
    """구조화 LLM 응답을 반환하고 모델·지시문·입력 기준 캐시에 저장한다.

    캐시가 일치하면 API를 호출하지 않는다. image 함수는 새 요청에만 실행한다."""
    key = hashlib.sha256(
        (model + instructions + (text if key_text is None else key_text)).encode(
            "utf-8"
        )
    ).hexdigest()
    f = Path(cache) / task / f"{document_id}.json"
    if f.exists() and not force:
        saved = json.loads(f.read_text(encoding="utf-8"))
        if saved.get("key") == key:
            log_event(
                __name__,
                "parsing_llm_cache_hit",
                task=task,
                cache_path=f,
                model=saved["model"],
                cache_entry=document_id,
            )
            return saved
    if callable(image):
        image = image()
    if image is not None:
        url = "data:image/png;base64," + base64.b64encode(image).decode()
        text = [
            {
                "role": "user",
                "content": [{"type": "input_image", "image_url": url}]
                + ([{"type": "input_text", "text": text}] if text else []),
            }
        ]
    log_event(
        __name__,
        "parsing_llm_requested",
        task=task,
        model=model,
        cache_entry=document_id,
    )
    r = get_client().responses.parse(
        model=model,
        store=False,
        instructions=instructions,
        input=text,
        text_format=schema,
    )
    saved = {
        "key": key,
        "model": r.model,
        **({"input_kind": "image"} if image is not None else {}),
        "usage": {
            "input": r.usage.input_tokens,
            "output": r.usage.output_tokens,
            "reasoning": r.usage.output_tokens_details.reasoning_tokens,
        },
        "answer": r.output_parsed.model_dump(),
    }
    log_event(
        __name__,
        "token_usage",
        api="responses",
        task=task,
        model=r.model,
        cache_entry=document_id,
        usage_source="api",
        usage={
            "input_tokens": r.usage.input_tokens,
            "output_tokens": r.usage.output_tokens,
            "total_tokens": r.usage.input_tokens + r.usage.output_tokens,
        },
    )
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    return saved
