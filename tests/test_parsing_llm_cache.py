"""LLM 캐시 재사용 시 API 호출과 토큰 사용량이 중복 집계되지 않는지 검사한다."""

from types import SimpleNamespace
from unittest.mock import Mock

from src.parsing import model_requests


def test_cache_reuse_preserves_response_and_counts_only_new_api_usage(
    tmp_path, monkeypatch, caplog
):
    response = SimpleNamespace(
        model="test-model",
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=5,
            output_tokens_details=SimpleNamespace(reasoning_tokens=2),
        ),
        output_parsed=SimpleNamespace(model_dump=lambda: {"headings": []}),
    )
    parse = Mock(return_value=response)
    monkeypatch.setattr(
        model_requests,
        "get_client",
        lambda: SimpleNamespace(responses=SimpleNamespace(parse=parse)),
    )
    caplog.set_level("INFO", logger="src.parsing")
    first = model_requests.request_structured_response(
        "sections",
        "F000",
        "prompt",
        "input",
        object(),
        model="test-model",
        cache=tmp_path,
    )
    cache_file = tmp_path / "sections/F000.json"
    original = cache_file.read_bytes()
    second = model_requests.request_structured_response(
        "sections",
        "F000",
        "prompt",
        "input",
        object(),
        model="test-model",
        cache=tmp_path,
    )
    assert first == second
    assert cache_file.read_bytes() == original
    parse.assert_called_once()
    events = [record.event_payload for record in caplog.records]
    usages = [event for event in events if event["event"] == "token_usage"]
    assert len(usages) == 1
    assert usages[0]["usage"]["total_tokens"] == 15
    assert sum(event["event"] == "parsing_llm_cache_hit" for event in events) == 1
