import json
import logging
from copy import deepcopy
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI
from openai import APIConnectionError

from src.rag import generation
from src.rag.config import GenerationConfig
from src.rag.prompts import PROMPT_VERSION, SYSTEM_PROMPT
from src.rag.schemas import RagContext

CONFIG = GenerationConfig(model="gpt-6-luna")


@pytest.fixture
def state():
    return {
        "question": "제출 방식은 무엇인가요?",
        "context": RagContext(
            content=[
                {
                    "type": "text",
                    "text": "[C1] 원본 이미지\n문서 F000, 블록 image-001\n제안서 제출 방식",
                },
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
        ),
    }


@pytest.fixture
def model(monkeypatch):
    respond = Mock(
        return_value=AIMessage(
            content=[{"type": "text", "text": "전자 제출입니다. [C1]"}]
        )
    )
    constructor = Mock(return_value=RunnableLambda(lambda messages: respond(messages)))
    monkeypatch.setattr(generation, "ChatOpenAI", constructor)
    return constructor, respond


def test_messages_include_question_and_original_image_but_not_sources(state):
    before = deepcopy(state)
    messages = generation.build_messages(state)
    assert len(messages) == 2
    assert isinstance(messages[0], SystemMessage)
    assert messages[0].content == SYSTEM_PROMPT
    assert isinstance(messages[1], HumanMessage)
    assert state["question"] in messages[1].content_blocks[0]["text"]
    assert messages[1].content_blocks[1:] == state["context"].content
    assert "PRIVATE_SOURCE_ONLY" not in str(messages)
    assert state == before


def test_answer_chain_reuses_model_and_logs_independent_questions(state, model, caplog):
    constructor, respond = model
    with caplog.at_level(logging.INFO, logger="src.rag.generation"):
        chain = generation.build_answer_chain(CONFIG)
        respond.assert_not_called()
        first = chain.invoke(state)
        second = chain.invoke({**state, "question": "마감일은 언제인가요?"})
    assert first == second == "전자 제출입니다. [C1]"
    constructor.assert_called_once_with(
        model="gpt-6-luna",
        use_responses_api=True,
        store=False,
        timeout=60.0,
        max_retries=2,
    )
    assert respond.call_count == 2
    for call, question in zip(
        respond.call_args_list, [state["question"], "마감일은 언제인가요?"], strict=True
    ):
        messages = call.args[0]
        assert len(messages) == 2
        assert question in messages[1].content_blocks[0]["text"]
    assert state["question"] == "제출 방식은 무엇인가요?"
    events = [json.loads(record.getMessage()) for record in caplog.records]
    assert events[0]["prompt_version"] == PROMPT_VERSION
    completed = [event for event in events if event["event"] == "generation_completed"]
    assert len(completed) == 2
    assert all(event["used_model"] for event in completed)
    assert completed[0]["answer"] == first
    assert "PRIVATE_SOURCE_ONLY" not in json.dumps(events)
    assert "AA==" not in json.dumps(events)


def test_no_sources_skips_model_even_when_content_contains_failure_notice(
    state, model, caplog
):
    _, respond = model
    state["context"] = RagContext(
        content=[
            {"type": "text", "text": "자료 누락 안내(답변 근거 아님): 원본 이미지 없음"}
        ],
        sources=[],
    )
    with caplog.at_level(logging.INFO, logger="src.rag.generation"):
        chain = generation.build_answer_chain(CONFIG)
        assert chain.invoke(state) == generation.NO_EVIDENCE_ANSWER
    respond.assert_not_called()
    assert json.loads(caplog.records[-1].getMessage())["used_model"] is False


def test_api_failure_is_logged_and_next_question_can_use_same_chain(
    state, model, caplog
):
    _, respond = model
    respond.side_effect = [
        APIConnectionError(
            request=httpx.Request("POST", "https://example.invalid/responses")
        ),
        AIMessage(content="전자 제출입니다. [C1]"),
    ]
    chain = generation.build_answer_chain(CONFIG)
    with pytest.raises(APIConnectionError):
        chain.invoke(state)
    error = json.loads(caplog.records[-1].getMessage())
    assert error["event"] == "generation_failed"
    assert error["question"] == state["question"]
    assert "APIConnectionError" in error["reason"]
    assert (
        chain.invoke({**state, "question": "다시 확인해 주세요."})
        == "전자 제출입니다. [C1]"
    )


@pytest.mark.parametrize("answer", ["", "  "])
def test_empty_model_output_is_not_reported_as_success(state, model, caplog, answer):
    _, respond = model
    respond.return_value = AIMessage(content=answer)
    chain = generation.build_answer_chain(CONFIG)
    with pytest.raises(ValueError, match="답변이 비어"):
        chain.invoke(state)
    assert json.loads(caplog.records[-1].getMessage())["event"] == "generation_failed"


def test_initialization_failure_is_logged(model, caplog):
    constructor, _ = model
    constructor.side_effect = ValueError("모델 설정 오류")
    with pytest.raises(ValueError, match="설정 오류"):
        generation.build_answer_chain(CONFIG)
    assert (
        json.loads(caplog.records[-1].getMessage())["event"]
        == "generation_initialization_failed"
    )


@pytest.mark.parametrize("invalid", ["question", "content"])
def test_invalid_messages_do_not_call_model(state, model, invalid):
    _, respond = model
    if invalid == "question":
        state["question"] = " "
    else:
        state["context"].content = []
    chain = generation.build_answer_chain(CONFIG)
    with pytest.raises(ValueError):
        chain.invoke(state)
    respond.assert_not_called()


def test_chatopenai_serializes_original_image_for_responses_api(state):
    model = ChatOpenAI(
        model=CONFIG.model, api_key="test-key", use_responses_api=True, store=False
    )
    payload = model._get_request_payload(generation.build_messages(state))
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
