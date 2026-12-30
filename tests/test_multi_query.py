"""타입 유도 Multi-query 검색 및 기존 RAG 연결 검증."""

import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from src.rag import pipeline
from src.rag.config import ContextConfig, GenerationConfig, RagConfig, RetrievalConfig
from src.rag.pipeline import run_rag
from src.rag.schemas import RagContext
from src.rag.search import multi_query, tool


class FakeModel:
    model_name = "test-model"

    def __init__(self, variants):
        self.variants = variants

    def invoke(self, messages):
        self.messages = messages
        return SimpleNamespace(
            content=json.dumps(self.variants, ensure_ascii=False), usage_metadata=None
        )


def test_multi_query_uses_four_searches_top10_and_rrf60(monkeypatch):
    model = FakeModel(["질문 하나", "질문 둘", "질문 셋"])
    calls = []
    events = []
    cfg = RetrievalConfig(Path("/tmp"), "collection", "embedding", 5)

    def search(query, *, config, collection, client, document_ids):
        assert document_ids == ("F001",)
        calls.append((query, config.top_k))
        ids = {
            "원본": ["a", "b"],
            "질문 하나": ["b", "c"],
            "질문 둘": ["b"],
            "질문 셋": ["c"],
        }[query]
        return pd.DataFrame(
            [
                {"chunk_id": value, "rank": rank, "distance": 0.1}
                for rank, value in enumerate(ids, 1)
            ]
        )

    monkeypatch.setattr(multi_query, "retrieve_chunks", search)
    monkeypatch.setattr(
        multi_query, "log_event", lambda *a, **kw: events.append((a, kw))
    )
    result = multi_query.retrieve_multi_query_chunks(
        "원본",
        config=cfg,
        collection=object(),
        client=object(),
        model=model,
        document_ids=("F001",),
    )
    assert calls == [(q, 10) for q in ["원본", "질문 하나", "질문 둘", "질문 셋"]]
    assert result["chunk_id"].tolist() == ["b", "c", "a"]
    event = next(kw for args, kw in events if args[1] == "multi_query_details")
    assert event["fused"][0]["rrf_score"] == pytest.approx(1 / 62 + 2 / 61)
    assert cfg.top_k == 5
    assert model.messages[0].content == multi_query.TYPE_PROMPT


def test_duplicate_validation_stays_in_place():
    with pytest.raises(ValueError, match="중복"):
        multi_query.generate_search_queries(
            "원본 질문", model=FakeModel(["다른 질문", "원본  질문", "세 번째"])
        )


def test_chain_uses_existing_rag_and_closes_client(monkeypatch, tmp_path):
    cfg = RagConfig(
        tmp_path,
        RetrievalConfig(tmp_path, "c", "e", 5),
        ContextConfig(("project_name",), Path("images")),
        GenerationConfig("model"),
    )
    client = SimpleNamespace(closed=False)
    client.close = lambda: setattr(client, "closed", True)
    model = object()
    chunks = pd.DataFrame([{"chunk_id": "x", "rank": 1}])
    context = RagContext(content=[], sources=[])
    capture = {}
    monkeypatch.setattr(tool, "open_collection", lambda config: object())
    monkeypatch.setattr(tool, "OpenAI", lambda **kwargs: client)
    monkeypatch.setattr(tool, "create_model", lambda config, client: model)
    monkeypatch.setattr(tool, "retrieve_multi_query_chunks", lambda *a, **kw: chunks)
    monkeypatch.setattr(pipeline, "build_ranked_context", lambda *a, **kw: context)
    monkeypatch.setattr(pipeline, "generate_answer", lambda *a, **kw: "답변")
    with pipeline.open_multi_query_chain(cfg, capture=capture) as chain:
        result = run_rag("질문", chain)
        assert result.answer == "답변" and capture["context"] is context
    assert client.closed and capture["chunks"] is chunks
