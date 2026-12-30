import json
import logging
from copy import deepcopy
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI
from openai import OpenAI

from src.common import model as common_model
from src.rag import generation
from src.rag.config import GenerationConfig
from src.rag.generation import SYSTEM_PROMPT
from src.rag.schemas import RagContext

CONFIG = GenerationConfig(model="gpt-6-luna")


@pytest.fixture
def context():
    return RagContext(
        content=[
            {"type": "text", "text": "[C1] 원본 이미지\n문서 F000, 블록 image-001"},
            {"type": "image", "base64": "AA==", "mime_type": "image/png"},
        ],
        sources=[
            {
                "citation_id": "C1",
                "evidence_type": "image",
                "document_id": "F000",
                "file_name": "예시.hwp",
                "source_path": "data/raw/documents/예시.hwp",
                "block_id": "image-001",
                "image_path": "data/images/F000/PRIVATE_SOURCE_ONLY.png",
            }
        ],
    )


def test_messages_include_question_and_original_image_but_not_sources(context):
    before = deepcopy(context)
    messages = generation.build_messages("제출 방식은 무엇인가요?", context)
    assert len(messages) == 2
    assert isinstance(messages[0], SystemMessage)
    assert messages[0].content == SYSTEM_PROMPT
    assert isinstance(messages[1], HumanMessage)
    assert "제출 방식은 무엇인가요?" in messages[1].content_blocks[0]["text"]
    assert messages[1].content_blocks[1:] == context.content
    assert "PRIVATE_SOURCE_ONLY" not in str(messages)
    assert context == before


def test_create_model_only_initializes_resource_and_logs_settings(monkeypatch, caplog):
    constructor = Mock()
    monkeypatch.setattr(common_model, "ChatOpenAI", constructor)
    with caplog.at_level(logging.INFO, logger="src.common.model"):
        client = Mock()
        model = common_model.create_model(CONFIG.model, client=client)
    assert model is constructor.return_value
    constructor.assert_called_once_with(
        model="gpt-6-luna",
        use_responses_api=True,
        store=False,
        timeout=60.0,
        max_retries=2,
        client=client.chat.completions,
        root_client=client,
        api_key=client.api_key,
    )
    constructor.return_value.invoke.assert_not_called()
    event = caplog.records[-1].event_payload
    assert event["event"] == "generation_ready"
    assert event["model"] == CONFIG.model


def test_initialization_failure_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(
        common_model, "ChatOpenAI", Mock(side_effect=ValueError("모델 설정 오류"))
    )
    with pytest.raises(ValueError, match="설정 오류"):
        common_model.create_model(CONFIG.model, client=Mock())
    assert (
        caplog.records[-1].event_payload["event"] == "generation_initialization_failed"
    )


@pytest.mark.parametrize("has_sources", [True, False])
def test_generate_answer_owns_evidence_branch_and_logs(context, caplog, has_sources):
    if not has_sources:
        context.sources = []
    respond = Mock(return_value=AIMessage(content="답변입니다. [C1]"))
    model = RunnableLambda(lambda messages: respond(messages))
    model.model_name = CONFIG.model

    with caplog.at_level(logging.INFO, logger="src.rag.generation"):
        answer = generation.generate_answer("질문", context, model=model)

    if has_sources:
        assert answer == "답변입니다. [C1]"
        respond.assert_called_once()
    else:
        assert answer == generation.NO_EVIDENCE_ANSWER
        respond.assert_not_called()
    events = [record.event_payload for record in caplog.records]
    expected = ["generation_started", "generation_completed"]
    if has_sources:
        expected.insert(1, "token_usage")
    assert [event["event"] for event in events] == expected
    assert events[-1]["model_used"] is has_sources
    assert all(record.name == "src.rag.generation" for record in caplog.records)


@pytest.mark.parametrize("answer", ["", "  "])
def test_empty_model_output_is_not_accepted(answer):
    with pytest.raises(ValueError, match="답변이 비어"):
        common_model.validate_answer(answer)


@pytest.mark.parametrize("invalid", ["question", "content"])
def test_invalid_messages_are_rejected(context, invalid):
    question = "제출 방식은?"
    if invalid == "question":
        question = " "
    else:
        context.content = []
    with pytest.raises(ValueError):
        generation.build_messages(question, context)


def test_chatopenai_serializes_original_image_for_responses_api(context):
    model = ChatOpenAI(
        model=CONFIG.model, api_key="test-key", use_responses_api=True, store=False
    )
    payload = model._get_request_payload(
        generation.build_messages("제출 방식은?", context)
    )
    assert payload["model"] == CONFIG.model
    assert payload["store"] is False
    assert "previous_response_id" not in payload
    assert "temperature" not in payload
    assert "max_output_tokens" not in payload
    user_input = next(item for item in payload["input"] if item["role"] == "user")
    image = next(
        block for block in user_input["content"] if block["type"] == "input_image"
    )
    assert image["image_url"] == "data:image/png;base64,AA=="
    assert "PRIVATE_SOURCE_ONLY" not in json.dumps(payload, ensure_ascii=False)


def test_generation_reuses_caller_client_for_responses_without_opening_another(context):
    with OpenAI(api_key="test-key") as client:
        model = common_model.create_model(CONFIG.model, client=client)
        assert model.root_client is client
        payload = model._get_request_payload(
            generation.build_messages("이미지 설명은?", context)
        )
        assert payload["model"] == CONFIG.model
        assert payload["store"] is False
        assert "temperature" not in payload
        assert not client.is_closed()
    assert client.is_closed()


@pytest.mark.parametrize("empty_answer", [False, True])
def test_response_usage_is_preserved_before_parsing_or_validation(
    context, caplog, empty_answer
):
    usage = {
        "input_tokens": 200,
        "output_tokens": 80,
        "total_tokens": 280,
        "input_token_details": {"cache_read": 160},
        "output_token_details": {"reasoning": 60},
    }
    message = AIMessage(
        content="" if empty_answer else "답변입니다. [C1]",
        response_metadata={"model_name": CONFIG.model},
        usage_metadata=usage,
    )
    model = RunnableLambda(lambda _: message)
    model.model_name = CONFIG.model
    with caplog.at_level(logging.INFO, logger="src.rag.generation"):
        if empty_answer:
            with pytest.raises(ValueError, match="답변이 비어"):
                generation.generate_answer("질문", context, model=model)
        else:
            assert (
                generation.generate_answer("질문", context, model=model)
                == message.content
            )
    event = next(
        r.event_payload
        for r in caplog.records
        if r.event_payload["event"] == "token_usage"
    )
    assert event["api"] == "responses"
    assert event["model"] == CONFIG.model
    assert event["usage_source"] == "api"
    assert event["usage"] == usage


def test_missing_response_usage_is_not_reported_as_zero(context, caplog):
    model = RunnableLambda(lambda _: AIMessage(content="답변입니다."))
    model.model_name = CONFIG.model
    with caplog.at_level(logging.INFO, logger="src.rag.generation"):
        generation.generate_answer("질문", context, model=model)
    event = next(
        r.event_payload
        for r in caplog.records
        if r.event_payload["event"] == "token_usage"
    )
    assert event["usage_source"] == "unavailable"
    assert event["usage"] is None


def test_responses_sdk_usage_reaches_log_through_chatopenai(context, caplog):
    response = {
        "id": "resp_test",
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "model": CONFIG.model,
        "error": None,
        "incomplete_details": None,
        "output": [
            {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": "답변입니다. [C1]",
                        "annotations": [],
                    }
                ],
            }
        ],
        "usage": {
            "input_tokens": 200,
            "output_tokens": 80,
            "total_tokens": 280,
            "input_tokens_details": {"cached_tokens": 160, "cache_write_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 60},
        },
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=response))
    with OpenAI(
        api_key="test-key", http_client=httpx.Client(transport=transport)
    ) as client:
        model = common_model.create_model(CONFIG.model, client=client)
        with caplog.at_level(logging.INFO, logger="src.rag.generation"):
            assert (
                generation.generate_answer("질문", context, model=model)
                == "답변입니다. [C1]"
            )
    event = next(
        r.event_payload
        for r in caplog.records
        if r.event_payload["event"] == "token_usage"
    )
    assert event["model"] == CONFIG.model
    assert event["usage"]["input_tokens"] == 200
    assert event["usage"]["output_tokens"] == 80
    assert event["usage"]["total_tokens"] == 280
    assert event["usage"]["input_token_details"]["cache_read"] == 160
    assert event["usage"]["output_token_details"]["reasoning"] == 60
