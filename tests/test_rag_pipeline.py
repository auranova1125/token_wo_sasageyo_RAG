import json
import logging
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pandas as pd
import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from openai import APIConnectionError

from src.common.logging_utils import log_event
from src.rag import generation, pipeline
from src.rag.config import ContextConfig, GenerationConfig, RagConfig, RetrievalConfig
from src.rag.prompts import PROMPT_VERSION, TRIAL_PROMPT, TRIAL_VERSION
from src.rag.schemas import RagContext, RagResult
from src.rag.search import tool


@pytest.fixture
def config(tmp_path):
    return RagConfig(
        project_root=tmp_path,
        retrieval=RetrievalConfig(
            tmp_path / "chroma", "rfp_chunks", "text-embedding-3-small", 5
        ),
        context=ContextConfig(
            metadata_fields=("budget",), image_directory=Path("data/images")
        ),
        generation=GenerationConfig(model="gpt-6-luna"),
    )


@pytest.fixture
def components(monkeypatch):
    calls = []
    source = {
        "citation_id": "C1",
        "evidence_type": "image",
        "document_id": "F000",
        "file_name": None,
        "source_path": "data/raw/documents/example.hwp",
        "chunk_id": "chunk-001",
        "block_id": "image-001",
        "image_path": "data/images/F000/PRIVATE_SOURCE_ONLY.png",
    }

    def retrieve(question, **kwargs):
        calls.append("retrieve")
        return pd.DataFrame({"chunk_id": ["chunk-001"], "content": [question]})

    def context(chunks, config, *, project_root):
        calls.append("context")
        return RagContext(
            content=[
                {"type": "text", "text": "[C1] " + chunks.iloc[0]["content"]},
                {"type": "image", "base64": "AA==", "mime_type": "image/png"},
            ],
            sources=[source],
        )

    def answer(messages):
        calls.append("model")
        question = messages[1].content_blocks[0]["text"]
        assert "[C1]" in messages[1].content_blocks[1]["text"]
        assert messages[1].content_blocks[2]["base64"] == "AA=="
        assert "PRIVATE_SOURCE_ONLY" not in str(messages)
        return AIMessage(content=[{"type": "text", "text": question + " 답변 [C1]"}])

    respond = Mock(side_effect=answer)
    model = RunnableLambda(lambda messages: respond(messages))
    model.model_name = "gpt-6-luna"
    resources = SimpleNamespace(
        open_collection=Mock(return_value=Mock()),
        client=Mock(),
        retrieve=Mock(side_effect=retrieve),
        context=Mock(side_effect=context),
        create_model=Mock(return_value=model),
        respond=respond,
        calls=calls,
        source=source,
    )
    resources.client_factory = Mock(return_value=resources.client)
    monkeypatch.setattr(tool, "open_collection", resources.open_collection)
    monkeypatch.setattr(tool, "OpenAI", resources.client_factory)
    monkeypatch.setattr(tool, "retrieve_chunks", resources.retrieve)
    monkeypatch.setattr(pipeline, "build_ranked_context", resources.context)
    monkeypatch.setattr(tool, "create_model", resources.create_model)
    return resources


def test_pipeline_keeps_question_sources_and_reuses_resources(
    config, components, caplog, open_chain
):
    with caplog.at_level(logging.INFO, logger="src.rag.generation"):
        chain = open_chain(config)
        assert components.calls == []
        for question in ("제출 기한은?", "사업 예산은?"):
            result = pipeline.run_rag(question, chain)
            assert isinstance(result, RagResult)
            assert question in result.answer
            assert result.sources == [components.source]
    assert components.calls == ["retrieve", "context", "model"] * 2
    components.open_collection.assert_called_once_with(config.retrieval)
    components.client_factory.assert_called_once_with(timeout=60.0, max_retries=2)
    components.create_model.assert_called_once_with(
        config.generation.model, client=components.client
    )
    for call in components.retrieve.call_args_list:
        assert call.kwargs["collection"] is components.open_collection.return_value
        assert call.kwargs["client"] is components.client
    for call in components.context.call_args_list:
        assert call.args[1] is config.context
        assert call.kwargs["project_root"] == config.project_root
    for call in components.respond.call_args_list:
        assert len(call.args[0]) == 2
    events = [record.event_payload for record in caplog.records]
    assert events[0]["prompt_version"] == PROMPT_VERSION
    completed = [event for event in events if event["event"] == "generation_completed"]
    assert len(completed) == 2
    assert all(event["model_used"] for event in completed)
    assert all("used_model" not in event for event in events)
    assert "PRIVATE_SOURCE_ONLY" not in json.dumps(events)
    assert "AA==" not in json.dumps(events)


def test_trial_prompt_and_review_are_opt_in(config, components, monkeypatch):
    review = Mock(return_value="검수 결과 [C1]")
    monkeypatch.setattr(pipeline, "review_citations", review)
    config = replace(
        config,
        generation=replace(
            config.generation, prompt_version=TRIAL_VERSION, citation_review=True
        ),
    )
    capture = {}
    with pipeline.open_rag_chain(config, capture=capture) as chain:
        result = pipeline.run_rag("질문", chain)
    assert components.respond.call_args.args[0][0].content == TRIAL_PROMPT
    review.assert_called_once()
    assert result.answer == capture["answer"] == "검수 결과 [C1]"


def test_no_sources_returns_guidance_without_model_call(
    config, components, caplog, open_chain
):
    components.context.side_effect = None
    components.context.return_value = RagContext(
        content=[{"type": "text", "text": "자료 누락 안내(답변 근거 아님)"}], sources=[]
    )
    chain = open_chain(config)
    with caplog.at_level(logging.INFO, logger="src.rag.generation"):
        result = pipeline.run_rag("질문", chain)
    assert result == RagResult(answer=generation.NO_EVIDENCE_ANSWER, sources=[])
    components.respond.assert_not_called()
    assert caplog.records[-1].event_payload["model_used"] is False


def test_api_failure_is_logged_and_same_chain_handles_next_question(
    config, components, caplog, open_chain
):
    components.respond.side_effect = [
        APIConnectionError(
            request=httpx.Request("POST", "https://example.invalid/responses")
        ),
        AIMessage(content="확인했습니다. [C1]"),
    ]
    chain = open_chain(config)
    with pytest.raises(APIConnectionError):
        pipeline.run_rag("첫 질문", chain)
    error = caplog.records[-1].event_payload
    assert error["event"] == "rag_run_failed"
    assert error["question"] == "첫 질문"
    assert "APIConnectionError" in error["reason"]
    assert pipeline.run_rag("다음 질문", chain).answer == "확인했습니다. [C1]"
    components.create_model.assert_called_once()


@pytest.mark.parametrize("answer", ["", " "])
def test_empty_model_output_is_logged_as_failure(
    config, components, caplog, answer, open_chain
):
    components.respond.side_effect = None
    components.respond.return_value = AIMessage(content=answer)
    chain = open_chain(config)
    with pytest.raises(ValueError, match="답변이 비어"):
        pipeline.run_rag("질문", chain)
    assert caplog.records[-1].event_payload["event"] == "rag_run_failed"


def test_search_failure_does_not_call_model(config, components, open_chain):
    chain = open_chain(config)
    components.retrieve.side_effect = RuntimeError("검색 실패")
    with pytest.raises(RuntimeError, match="검색 실패"):
        pipeline.run_rag("질문", chain)
    components.context.assert_not_called()
    components.respond.assert_not_called()


def test_model_initialization_failure_closes_embedding_client(
    config, components, open_chain
):
    components.create_model.side_effect = ValueError("모델 초기화 실패")
    with pytest.raises(ValueError, match="초기화 실패"):
        open_chain(config)
    components.client.close.assert_called_once()


def test_missing_collection_does_not_create_api_clients(config, components, open_chain):
    components.open_collection.side_effect = FileNotFoundError("DB 없음")
    with pytest.raises(FileNotFoundError):
        open_chain(config)
    components.client_factory.assert_not_called()
    components.create_model.assert_not_called()


def test_full_pipeline_with_real_chroma_and_context(
    config, monkeypatch, open_chain, caplog
):
    from src.common.schemas import DocumentMetadata
    from src.data_pipeline.chunking import chunk_document
    from src.data_pipeline.config import StorageConfig
    from src.data_pipeline.storage import save_chunks

    metadata = {field: None for field in DocumentMetadata.__annotations__}
    metadata["project_name"] = "가상 사업"
    metadata["budget"] = 100000000
    document = {
        "document_id": "F000",
        "source_path": "data/raw/documents/가상.hwp",
        "metadata": metadata,
        "blocks": [
            {
                "block_id": "text-001",
                "type": "text",
                "content": "전자조달시스템으로 제출합니다.",
            }
        ],
    }
    chunks = chunk_document(document, chunk_size=100, chunk_overlap=10)
    chunks["embedding_text"] = chunks["content"]
    chunks["embedding"] = [[1.0, 0.0]]
    chunks["embedding_model"] = config.retrieval.embedding_model
    chunks["library_versions"] = "{}"
    save_chunks(
        chunks,
        StorageConfig(
            config.retrieval.persist_directory, config.retrieval.collection_name
        ),
    )

    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])],
        usage=SimpleNamespace(prompt_tokens=12, total_tokens=12),
    )
    monkeypatch.setattr(tool, "OpenAI", Mock(return_value=client))

    def answer(messages):
        text = "\n".join(block["text"] for block in messages[1].content_blocks)
        assert "제출 방식은?" in text
        assert "전자조달시스템으로 제출합니다." in text
        assert "[D1] 문서 메타데이터" in text
        assert "[C1] 청크 원문" in text
        return AIMessage(
            content="전자조달시스템으로 제출합니다. [C1]",
            response_metadata={"model_name": config.generation.model},
            usage_metadata={
                "input_tokens": 100,
                "output_tokens": 30,
                "total_tokens": 130,
            },
        )

    model = RunnableLambda(answer)
    model.model_name = config.generation.model
    monkeypatch.setattr(tool, "create_model", Mock(return_value=model))
    chain = open_chain(config)
    with caplog.at_level(logging.INFO, logger="src.rag"):
        result = pipeline.run_rag("제출 방식은?", chain)
    assert result.answer == "전자조달시스템으로 제출합니다. [C1]"
    assert [source["evidence_type"] for source in result.sources] == [
        "metadata",
        "content",
    ]
    assert result.sources[1]["document_id"] == "F000"
    assert result.sources[1]["block_id"] == "text-001"
    client.embeddings.create.assert_called_once()
    usage_records = [
        r for r in caplog.records if r.event_payload["event"] == "token_usage"
    ]
    assert {r.event_payload["api"] for r in usage_records} == {
        "embeddings",
        "responses",
    }
    assert sum(r.event_payload["usage"]["total_tokens"] for r in usage_records) == 142
    assert len({r.run_id for r in usage_records}) == 1
    assert usage_records[0].run_id is not None
    completed = next(
        r.event_payload
        for r in caplog.records
        if r.event_payload["event"] == "rag_run_completed"
    )
    assert completed["input_tokens"] == 112
    assert completed["output_tokens"] == 30
    assert completed["total_tokens"] == 142
    assert completed["token_usage_complete"] is True


def test_run_id_reaches_lcel_workers_and_question_answer_are_not_repeated(
    config, components, caplog, open_chain
):
    retrieve = components.retrieve.side_effect

    def logged_retrieve(question, **kwargs):
        log_event("src.rag.retrieval", "retrieval_started")
        return retrieve(question, **kwargs)

    components.retrieve.side_effect = logged_retrieve
    chain = open_chain(config)
    with caplog.at_level(logging.INFO, logger="src.rag"):
        for question in (
            "검수중 요구사항 충족하지 않으면 어떤 절차를 거치나요?",
            "예산은?",
        ):
            result = pipeline.run_rag(
                question, chain, run_id="test-run" if question == "예산은?" else None
            )
            assert question in result.answer
    records = [record for record in caplog.records if hasattr(record, "event_payload")]
    run_ids = {record.run_id for record in records}
    assert "test-run" in run_ids
    assert len(run_ids) == 2
    assert None not in run_ids
    for run_id in run_ids:
        events = [r.event_payload for r in records if r.run_id == run_id]
        assert events[0]["event"] == "rag_run_started"
        assert events[-1]["event"] == "rag_run_completed"
        assert sum("question" in event for event in events) == 1
        assert sum("answer" in event for event in events) == 1
        assert "retrieval_started" in [event["event"] for event in events]
        assert events[-1]["elapsed_seconds"] >= 0


@pytest.fixture
def open_chain():
    with ExitStack() as resources:
        yield lambda config: resources.enter_context(pipeline.open_rag_chain(config))


@pytest.mark.parametrize("failure", [None, RuntimeError("실패"), KeyboardInterrupt()])
def test_open_chain_closes_owned_client_on_exit(config, components, failure):
    def execute():
        with pipeline.open_rag_chain(config) as chain:
            components.client.close.assert_not_called()
            if failure is not None:
                raise failure
            assert pipeline.run_rag("질문", chain).answer

    if failure is None:
        execute()
    else:
        with pytest.raises(type(failure)):
            execute()
    components.client.close.assert_called_once()


def test_optional_capture_keeps_actual_intermediates(config, components):
    capture = {}
    with pipeline.open_rag_chain(config, capture=capture) as chain:
        result = pipeline.run_rag("평가 질문", chain)
    assert capture["chunks"].iloc[0]["content"] == "평가 질문"
    assert capture["context"].content[1]["base64"] == "AA=="
    assert capture["answer"] == result.answer
