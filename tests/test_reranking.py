"""v4 2절의 후보 번호와 RAG 체인 연결을 외부 호출 없이 확인한다."""

import json
from unittest.mock import Mock

import pandas as pd
import pytest
from langchain_core.messages import AIMessage

from src.common.logging_utils import capture_events
from src.rag import pipeline
from src.rag.config import ContextConfig, GenerationConfig, RagConfig, RetrievalConfig
from src.rag.schemas import RagContext
from src.rag.search import multi_query, tool
from src.rag.search.reranking import RERANK_PROMPT, rerank_chunks, validate_order


def test_configured_search_models_reach_each_stage(tmp_path, monkeypatch):
    config = RagConfig(
        tmp_path,
        RetrievalConfig(
            tmp_path,
            "collection",
            "embedding",
            10,
            multi_query=True,
            rerank=True,
            rerank_types=("table",),
            query_model="query",
            rerank_model="rank",
        ),
        ContextConfig(("project_name",), tmp_path),
        GenerationConfig("answer"),
    )
    models = {name: Mock(model_name=name) for name in ("query", "rank", "answer")}
    monkeypatch.setattr(tool, "OpenAI", Mock())
    monkeypatch.setattr(tool, "open_collection", Mock())
    monkeypatch.setattr(tool, "create_model", lambda name, **kw: models[name])
    retrieve = Mock(return_value=candidates(30))
    augment = Mock(return_value=candidates(30))
    monkeypatch.setattr(tool, "retrieve_multi_query_chunks", retrieve)
    monkeypatch.setattr(tool, "augment_rrf_candidates", augment)
    models["rank"].invoke.return_value = AIMessage(
        content=json.dumps(list(range(1, 11)))
    )
    with tool.open_rag_search(config) as (search, answer):
        search.search("검색 질문")
    assert answer is models["answer"]
    assert retrieve.call_args.kwargs["model"] is models["query"]
    assert augment.call_args.kwargs["model"] is models["query"]
    models["rank"].invoke.assert_called_once()
    models["answer"].invoke.assert_not_called()


def candidates(count):
    return pd.DataFrame(
        [
            {
                "chunk_id": f"chunk-{i:02d}",
                "document_id": "doc",
                "rank": i,
                "distance": i / 100,
                "type": "text",
                "content": f"근거 {i}",
                "metadata": {},
                "position": {},
                "attributes": {},
            }
            for i in range(1, count + 1)
        ],
        index=range(100, 100 + count),
    )


@pytest.mark.parametrize("count", [10, 17, 30, 31, 32, 33, 34])
def test_rerank_preserves_rows_and_uses_one_based_positions(count):
    frame = candidates(count)
    order = [count, *range(1, 10)]
    model = Mock(model_name="mock")
    model.invoke.return_value = AIMessage(
        content=[{"type": "text", "text": json.dumps(order)}]
    )
    result = rerank_chunks("원본", frame, model=model)
    model.invoke.assert_called_once()
    system, human = model.invoke.call_args.args[0]
    assert system.content == RERANK_PROMPT
    payload = json.loads(human.content)
    assert payload["question"] == "원본"
    assert payload["document_metadata"] == {"doc": {}}
    assert all("metadata" not in row for row in payload["candidates"])
    assert [r["number"] for r in payload["candidates"]] == list(range(1, count + 1))
    assert all("chunk_id" not in r and "id" not in r for r in payload["candidates"])
    assert result["chunk_id"].tolist() == [f"chunk-{i:02d}" for i in order]
    assert result["rank"].tolist() == list(range(1, 11))
    assert result.iloc[0]["distance"] == count / 100
    assert frame.iloc[-1]["rank"] == count


def test_reranking_shares_document_metadata_and_compacts_only_tables():
    frame = candidates(10)
    frame["metadata"] = [{"project_name": "사업 A"}] * len(frame)
    frame.at[101, "document_id"] = "other"
    frame.at[101, "metadata"] = {"project_name": "사업 B"}
    for idx, kind in [(100, "table"), (101, "schedule"), (102, "diagram")]:
        frame.at[idx, "type"] = kind
        frame.at[idx, "attributes"] = {
            "cells": [{"row": 0, "col": 0, "text": "근거", "bg": "#EEE"}]
        }
    model = Mock(model_name="mock")
    model.invoke.return_value = AIMessage(content=json.dumps(list(range(1, 11))))
    result = rerank_chunks("원본", frame, model=model)
    payload = json.loads(model.invoke.call_args.args[0][1].content)
    assert payload["document_metadata"] == {
        "doc": {"project_name": "사업 A"},
        "other": {"project_name": "사업 B"},
    }
    assert payload["candidates"][0]["attributes"] == {}
    for idx in (1, 2):
        assert payload["candidates"][idx]["attributes"] == frame.iloc[idx]["attributes"]
    assert result.iloc[0]["attributes"]["cells"][0]["bg"] == "#EEE"


@pytest.mark.parametrize(
    "order",
    [None, {}, list(range(1, 10)), list(range(1, 12))]
    + [[value, *range(2, 11)] for value in (True, 1.0, "1", 2, 0, -1, 18)],
)
def test_invalid_order_is_rejected(order):
    with pytest.raises((TypeError, ValueError)):
        validate_order(order, 17)


def test_invalid_candidates_skip_model():
    model = Mock(model_name="mock")
    for frame in (
        candidates(9),
        candidates(10).assign(chunk_id="same"),
    ):
        with capture_events() as events, pytest.raises(ValueError):
            rerank_chunks("질문", frame, model=model, search_round=2)
        failed = [e for e in events if e["event"] == "reranking_failed"]
        assert len(failed) == 1
        assert failed[0]["number"] == 2
        assert failed[0]["error_type"] == "ValueError"
    model.invoke.assert_not_called()


def test_invalid_model_response_logs_failed_round():
    model = Mock(model_name="mock")
    model.invoke.return_value = AIMessage(content="[]")
    with capture_events() as events, pytest.raises(ValueError):
        rerank_chunks("질문", candidates(30), model=model, search_round=3)
    model.invoke.assert_called_once()
    failed = [e for e in events if e["event"] == "reranking_failed"]
    assert len(failed) == 1
    assert failed[0]["number"] == 3
    assert failed[0]["method"] == "rag"
    assert failed[0]["model"] == "mock"
    assert failed[0]["elapsed_seconds"] >= 0


@pytest.mark.parametrize("guided", [False, True])
@pytest.mark.parametrize("enabled", [(), ("schedule", "diagram", "table")])
def test_pipeline_reranks_fused_candidates_before_context(
    tmp_path, monkeypatch, enabled, guided
):
    config = RagConfig(
        tmp_path,
        RetrievalConfig(
            tmp_path,
            "collection",
            "embedding",
            10,
            multi_query=True,
            rerank=True,
            guided_search=guided,
            rerank_types=enabled,
        ),
        ContextConfig(("project_name",), tmp_path),
        GenerationConfig("mock"),
    )
    model = Mock(model_name="mock")
    last = 30 + len(enabled)
    responses = []
    if not guided:
        responses.append(AIMessage(content='["질문1", "질문2", "질문3"]'))
    responses.append(AIMessage(content=json.dumps([last, *range(1, 10)])))
    model.invoke.side_effect = responses
    search = Mock(return_value=candidates(30))
    augmented = Mock(return_value=candidates(last))
    monkeypatch.setattr(tool, "augment_rrf_candidates", augmented)
    context = Mock(return_value=RagContext(content=[], sources=[]))
    collection = Mock(metadata={"section_weight": 0.5})
    monkeypatch.setattr(tool, "open_collection", Mock(return_value=collection))
    monkeypatch.setattr(tool, "OpenAI", Mock())
    monkeypatch.setattr(tool, "create_model", Mock(return_value=model))
    monkeypatch.setattr(multi_query, "retrieve_chunks", search)
    guided_retrieval = Mock(return_value=candidates(30))
    monkeypatch.setattr(tool, "retrieve_guided_chunks", guided_retrieval)
    monkeypatch.setattr(pipeline, "build_ranked_context", context)
    monkeypatch.setattr(pipeline, "generate_answer", Mock(return_value="답변"))
    capture = {}
    with (
        pipeline.open_rag_chain(config, capture=capture) as chain,
        capture_events() as events,
    ):
        pipeline.run_rag("원본", chain)
    completed = [e for e in events if e["event"] == "reranking_completed"]
    assert len(completed) == 1
    assert completed[0]["run_id"] == next(
        e["run_id"] for e in events if e["event"] == "rag_run_started"
    )
    assert completed[0]["number"] == 1
    assert completed[0]["method"] == "rag"
    assert completed[0]["candidate_count"] == last
    assert completed[0]["result_count"] == 10
    if guided:
        search.assert_not_called()
        guided_retrieval.assert_called_once()
        assert guided_retrieval.call_args.kwargs["config"].top_k == 30
        assert guided_retrieval.call_args.kwargs["collection"] is collection
    else:
        guided_retrieval.assert_not_called()
        assert [call.kwargs["config"].top_k for call in search.call_args_list] == [
            30
        ] * 4
    if enabled:
        augmented.assert_called_once()
        assert augmented.call_args.args[0] == "원본"
        assert len(augmented.call_args.args[1]) == 30
        assert augmented.call_args.kwargs["enabled"] == enabled
    else:
        augmented.assert_not_called()
    assert config.retrieval.top_k == 10
    assert model.invoke.call_count == (1 if guided else 2)
    assert context.call_args.args[0] is capture["chunks"]
    assert capture["chunks"]["content"].tolist() == [
        f"근거 {last}",
        *[f"근거 {i}" for i in range(1, 10)],
    ]

    guided_retrieval.reset_mock()
    augmented.reset_mock()
    model.invoke.reset_mock()
    with (
        pipeline.open_rag_chain(config, retriever=lambda _: capture["chunks"]) as chain,
        capture_events() as events,
    ):
        pipeline.run_rag("원본", chain)
    assert [e["reason"] for e in events if e["event"] == "reranking_skipped"] == [
        "retrieval_reused"
    ]
    model.invoke.assert_not_called()
    guided_retrieval.assert_not_called()
    augmented.assert_not_called()
