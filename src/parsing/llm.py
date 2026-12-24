"""LLM 공통 호출. 절 제목(llm_headings)과 나중의 도식(Mermaid) 작업이 함께 쓴다.

- API 키는 프로젝트 루트의 .env(OPENAI_API_KEY)에서 읽는다. 코드에 키를 적지 않는다.
- 응답은 data/processed/llm_sections/{task}/{document_id}.json에 저장한다 (data/는 Git 제외).
  모델·지시문·입력이 같으면 저장한 답을 쓰고 API를 부르지 않는다 (비용·재현성).
- store=False: OpenAI 쪽에 응답을 남기지 않는다 (RFP 비밀유지).
실험 노트북: notebooks/ai_section.ipynb (같은 저장 위치·같은 열쇠라 저장한 답을 함께 쓴다)
"""
import hashlib
import json
from pathlib import Path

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


def call_llm(task, document_id, instructions, text, schema, force=False, model=MODEL, cache=CACHE):
    """LLM 답을 schema(pydantic) 모양으로 받아 cache/{task}/{document_id}.json에 저장한다.
    입력: task 작업 이름("sections"/"diagrams"), document_id, instructions 지시문, text 입력, schema pydantic 클래스,
          force True면 저장한 답을 무시하고 다시 부름
    출력: dict {"key", "model", "usage": {input, output, reasoning}, "answer": 답}"""
    key = hashlib.sha256((model + instructions + text).encode("utf-8")).hexdigest()
    f = Path(cache) / task / f"{document_id}.json"
    if f.exists() and not force:
        saved = json.loads(f.read_text(encoding="utf-8"))
        if saved.get("key") == key:
            return saved
    r = client().responses.parse(model=model, store=False, instructions=instructions, input=text, text_format=schema)
    saved = {"key": key, "model": r.model,
             "usage": {"input": r.usage.input_tokens, "output": r.usage.output_tokens,
                       "reasoning": r.usage.output_tokens_details.reasoning_tokens},
             "answer": r.output_parsed.model_dump()}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    return saved
