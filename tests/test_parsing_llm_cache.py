"""LLM 캐시 재사용 시 API 호출과 토큰 사용량이 중복 집계되지 않는지 검사한다."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.parsing import model_requests
from src.parsing.diagrams import diagram_conversion
from src.parsing.images import captions
from src.parsing.postprocessing import heading_detection


@pytest.mark.parametrize("with_image", [False, True])
def test_cache_reuse_preserves_response_and_counts_only_new_api_usage(
    tmp_path, monkeypatch, caplog, with_image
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
    image = Mock(return_value=b"png") if with_image else None
    first = model_requests.request_structured_response(
        "sections",
        "F000",
        "prompt",
        "input",
        object(),
        model="test-model",
        cache=tmp_path,
        image=image,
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
        image=image,
    )
    assert first == second
    assert cache_file.read_bytes() == original
    parse.assert_called_once()
    if image is not None:
        image.assert_called_once()
    events = [record.event_payload for record in caplog.records]
    usages = [event for event in events if event["event"] == "token_usage"]
    assert len(usages) == 1
    assert usages[0]["usage"]["total_tokens"] == 15
    assert sum(event["event"] == "parsing_llm_cache_hit" for event in events) == 1


def test_three_parsing_requests_use_selected_model_and_cache(tmp_path, monkeypatch):
    model = "gpt-6.1-terra"
    cache = tmp_path / "terra-cache"
    heading_request = Mock(return_value={"answer": {"headings": []}, "usage": {}})
    diagram_request = Mock(return_value={"answer": {}})
    caption_request = Mock(return_value={"answer": {"generated_image_caption": "설명"}})
    monkeypatch.setattr(
        heading_detection, "request_structured_response", heading_request
    )
    monkeypatch.setattr(
        diagram_conversion, "request_structured_response", diagram_request
    )
    monkeypatch.setattr(captions, "request_structured_response", caption_request)

    heading_detection.assign_model_headings(
        [], "F000", "sample.hwp", bookmark_entries=[], model=model, cache=cache
    )
    diagram_conversion.request_diagram("F000-b1", [], model=model, cache=cache)
    image = tmp_path / "sample.png"
    image.write_bytes(b"synthetic image")
    captions.caption_image(image, "F000-b2", model=model, cache=cache)

    for request in (heading_request, diagram_request, caption_request):
        assert request.call_args.kwargs["model"] == model
        assert request.call_args.kwargs["cache"] == cache
