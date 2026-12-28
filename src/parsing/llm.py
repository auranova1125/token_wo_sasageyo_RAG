"""LLM 공통 호출. 절 제목(llm_headings)과 도식(llm_diagrams)이 함께 쓴다.

- API 키는 프로젝트 루트의 .env(OPENAI_API_KEY)에서 읽는다. 코드에 키를 적지 않는다.
- 응답은 data/processed/llm_sections/{task}/{document_id}.json에 저장한다 (data/는 Git 제외).
  모델·지시문·입력이 같으면 저장한 답을 쓰고 API를 부르지 않는다 (비용·재현성).
- store=False: OpenAI 쪽에 응답을 남기지 않는다 (RFP 비밀유지).
실험 노트북: notebooks/ai_section.ipynb (같은 저장 위치·같은 열쇠라 저장한 답을 함께 쓴다)
"""

import base64
import hashlib
import json
from pathlib import Path

from src.common.logging_utils import log_event

ROOT = Path(__file__).resolve().parents[2]
MODEL = "gpt-6-luna"
CACHE = ROOT / "data" / "processed" / "llm_sections"

_client = None


def client():
    """OpenAI 클라이언트를 처음 부를 때 만든다 (키가 없어도 이 모듈은 import된다).
    출력: openai.OpenAI"""
    global _client
    if _client is None:
        from dotenv import load_dotenv
        from openai import OpenAI

        load_dotenv(ROOT / ".env")
        _client = OpenAI()
    return _client


def call_llm(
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
    """LLM 답을 schema(pydantic) 모양으로 받아 cache/{task}/{document_id}.json에 저장한다.
    입력: task 작업 이름("sections"/"diagrams"), document_id, instructions 지시문, text 입력, schema pydantic 클래스,
          force True면 저장한 답을 무시하고 다시 부름,
          image PNG bytes(또는 그것을 만드는 함수)를 주면 그림 다음에 text를 붙여 보낸다 (도식의 칸 그림).
                함수는 저장한 답이 없어 API를 부를 때만 불린다,
          key_text 열쇠에 text 대신 쓸 글 (그림 바이트는 환경·글꼴마다 달라 열쇠에 쓰지 않으므로, 그림의 바탕 글을 준다)
          document_id 자리에는 저장 파일 이름이 들어간다 (도식은 block_id)
    출력: dict {"key", "model", "usage": {input, output, reasoning}, "answer": 답}"""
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
    r = client().responses.parse(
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
