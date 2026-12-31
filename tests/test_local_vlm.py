import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from src.agent.decision import AgentModel
from src.common.local_vlm import QWEN_MODEL, LocalVLMClient, validate_endpoint
from src.common.logging_utils import capture_events
from src.common.model import create_model
from src.data_pipeline.config import load_config as load_data_config
from src.evaluation.config import load_config as load_evaluation_config
from src.evaluation.local_vlm import verify_local_events
from src.rag.citation_review import review_citations
from src.rag.config import load_config
from src.rag.generation import generate_answer
from src.rag.schemas import RagContext
from src.rag.search.metadata_filter import QueryConditions, extract_conditions
from src.rag.search.type_aware_rrf import detect_types

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "http://127.0.0.1:18443/v1"


def test_local_settings_preserve_main_pipeline():
    """저장 위치와 모델 관련 설정을 제외한 실행 조건이 기본 경로와 같아야 한다."""
    base = load_config("configs/rag.yaml", project_root=ROOT)
    local = load_config("configs/rag_local_vlm.yaml", project_root=ROOT)
    assert local == replace(
        base,
        retrieval=replace(
            base.retrieval,
            persist_directory=local.retrieval.persist_directory,
            embedding_model=local.retrieval.embedding_model,
        ),
        metadata_filter=replace(base.metadata_filter, model=QWEN_MODEL),
        generation=replace(base.generation, model=QWEN_MODEL, local_endpoint=ENDPOINT),
    )
    data = load_data_config("configs/data_pipeline.yaml", project_root=ROOT)
    kure = load_data_config("configs/data_pipeline_kure.yaml", project_root=ROOT)
    assert kure == replace(
        data,
        embedding=replace(
            data.embedding,
            model=local.retrieval.embedding_model,
            device="cuda",
            batch_size=kure.embedding.batch_size,
        ),
        storage=replace(
            data.storage, persist_directory=local.retrieval.persist_directory
        ),
    )
    evaluation = load_evaluation_config("configs/evaluation.yaml", project_root=ROOT)
    assert load_evaluation_config(
        "configs/evaluation_local_vlm.yaml", project_root=ROOT
    ) == replace(evaluation, rag_config_path=ROOT / "configs/rag_local_vlm.yaml")


@pytest.mark.parametrize(
    "address",
    [
        "https://api.openai.com/v1",
        "http://0.0.0.0:8000/v1",
        "http://127.0.0.1:18443/v1?redirect=1",
        "http://127.0.0.1:8000.example.org/v1",
    ],
)
def test_reject_remote_vlm(address):
    with pytest.raises(ValueError):
        validate_endpoint(address)


def test_local_structured_and_multimodal_calls():
    config = load_config("configs/rag_local_vlm.yaml", project_root=ROOT)
    assert config.generation.local_endpoint == ENDPOINT
    requests = []

    def response(request):
        payload = json.loads(request.content)
        requests.append(payload)
        assert str(request.url) == f"{ENDPOINT}/chat/completions"
        assert request.headers["authorization"] == "Bearer local-vllm"
        schema = payload.get("response_format", {}).get("json_schema", {}).get("name")
        values = {
            "QueryConditions": {key: None for key in QueryConditions.model_fields},
            "Plan": {
                "question": "예산",
                "scope": "new",
                "citation_ids": [],
                "reason": "사업 확인",
                "clarification": "",
            },
            "Decision": {
                "action": "answer",
                "reason": "근거 확보",
                "query": "",
                "clarification": "",
                "method": "rag",
                "missing": "",
                "keywords": [],
                "anchor": "",
            },
            "QuestionTypes": {"types": ["diagram"]},
            "Review": {
                "checks": [
                    {
                        "target": "R1",
                        "claim": "조직도",
                        "verdict": "supported",
                        "reason": "원본",
                        "evidence": [{"source_id": "C1", "quote": "조직도"}],
                    }
                ]
            },
        }
        values["QueryConditions"]["organizations"] = ["기관 A"]
        content = json.dumps(values[schema]) if schema else "조직도입니다. [C1]"
        return httpx.Response(
            200,
            json={
                "id": "local",
                "model": QWEN_MODEL,
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 4,
                    "total_tokens": 16,
                },
            },
        )

    context = RagContext(
        content=[
            {"type": "text", "text": "[C1] 조직도"},
            {"type": "image", "mime_type": "image/png", "base64": "YWJj"},
        ],
        sources=[
            {"citation_id": "C1", "document_id": "F007", "evidence_type": "image"}
        ],
    )
    with LocalVLMClient(ENDPOINT, transport=httpx.MockTransport(response)) as client:
        model = create_model(QWEN_MODEL, client=client)
        agent = AgentModel(model)
        with capture_events("src") as events:
            conditions = extract_conditions(
                "기관 A의 예산", instructions="조건", client=client, model=QWEN_MODEL
            )
            assert conditions.organizations == ["기관 A"]
            assert agent.plan({}).scope == "new"
            assert agent.decide({}, context).action == "answer"
            assert detect_types("조직도", model=model) == ["diagram"]
            answer = generate_answer("조직도", context, model=model)
            assert review_citations("조직도", context, answer, model=model) == answer
    assert verify_local_events(events, ENDPOINT) == len(requests) == 6
    assert requests[0]["messages"] == [
        {"role": "system", "content": "조건"},
        {"role": "user", "content": "기관 A의 예산"},
    ]
    for request in (requests[2], requests[4], requests[5]):
        assert (
            request["messages"][-1]["content"][-1]["image_url"]["url"]
            == "data:image/png;base64,YWJj"
        )


def test_local_run_rejects_cloud_usage():
    with pytest.raises(ValueError):
        verify_local_events(
            [{"event": "token_usage", "model": "gpt-6-luna", "api": "responses"}],
            ENDPOINT,
        )
