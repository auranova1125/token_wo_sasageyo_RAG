"""C 개선안 검색(타입 가산점·사업명 빼기·문서별 검색어·요구사항 번호) 검증."""

import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.common.schemas import DocumentMetadata
from src.data_pipeline.config import StorageConfig
from src.data_pipeline.storage import save_chunks
from src.rag import pipeline
from src.rag.config import ContextConfig, GenerationConfig, RagConfig, RetrievalConfig
from src.rag.search import guided_search, tool
from src.rag.search.guided_search_prompts import (
    SPLIT_PROMPT,
    STRIP_PROMPT,
    TYPED_PROMPT,
)
from src.rag.search.retrieval import open_collection, search_vector

TYPES = ("text", "table", "schedule", "diagram", "image")
QUERY = np.array([1.0, 0.0, 0.0])


class FakeModel:
    """프롬프트마다 정해 둔 답을 차례로 돌려주고, 받은 글을 남긴다."""

    model_name = "test-model"

    def __init__(self, **answers):
        self.answers = {name: list(values) for name, values in answers.items()}
        self.calls = []

    def invoke(self, messages):
        names = {TYPED_PROMPT: "typed", STRIP_PROMPT: "strip", SPLIT_PROMPT: "split"}
        name = names[messages[0].content]
        self.calls.append((name, messages[1].content))
        answer = self.answers[name].pop(0)
        if not isinstance(answer, str):
            answer = json.dumps(answer, ensure_ascii=False)
        return SimpleNamespace(content=answer, usage_metadata=None)


def typed(*groups):
    return [
        {"query": f"검색어 {i}", "target_groups": list(chosen)}
        for i, chosen in enumerate(groups, start=1)
    ]


@pytest.fixture
def config(tmp_path):
    return RetrievalConfig(
        tmp_path / "chroma",
        "rfp_chunks",
        "text-embedding-3-small",
        10,
        multi_query=True,
        guided_search=True,
    )


@pytest.fixture
def chunks(config):
    """문서 3개에 타입별 청크를 8개씩 둔다. 벡터는 고정한 난수다."""
    rng = np.random.default_rng(0)
    rows = []
    for number in range(1, 4):
        metadata = {field: None for field in DocumentMetadata.__annotations__}
        metadata.update(
            project_name=f"가상{number} 정보 시스템 구축",
            organization=[f"기관{number}"],
        )
        for index in range(40):
            kind = TYPES[index % 5]
            vector = rng.normal(size=3) + QUERY
            text = f"내용 {number}-{index}"
            if number == 1 and index in (3, 11, 20, 32):
                text += " PSR-002"
            rows.append(
                {
                    "chunk_id": f"F00{number}-{index:02d}",
                    "document_id": f"F00{number}",
                    "block_id": f"b{index}",
                    "sequence_in_block": 0,
                    "type": kind,
                    "content": "a.png" if kind == "image" else text,
                    "embedding_text": text,
                    "embedding": (vector / np.linalg.norm(vector)).tolist(),
                    "source_path": "a.hwp",
                    "metadata": metadata,
                    "position": {"section": "1. 개요"},
                    "attributes": {},
                    "parsed_document_sha256": "a" * 64,
                    "chunk_size": 500,
                    "chunk_overlap": 50,
                    "embedding_model": config.embedding_model,
                    "library_versions": "{}",
                    "section_weight": 0.5,
                }
            )
    return pd.DataFrame(rows)


@pytest.fixture
def collection(config, chunks):
    save_chunks(chunks, StorageConfig(config.persist_directory, config.collection_name))
    return open_collection(config)


@pytest.fixture
def embedded(monkeypatch):
    """모든 검색어를 같은 벡터로 바꾸고, 요청한 글을 남긴다."""
    requests = []

    def embed(texts, **kwargs):
        requests.append(texts)
        return [QUERY.tolist() for _ in texts]

    monkeypatch.setattr(guided_search, "embed_texts", embed)
    return requests


def search(question, config, collection, model, document_ids):
    return guided_search.retrieve_guided_chunks(
        question,
        config=config,
        collection=collection,
        client=object(),
        model=model,
        document_ids=document_ids,
    )


@pytest.mark.parametrize(
    ("preferred", "bonus"),
    [((), 0.0), (("table",), 0.1), (("text", "image"), 0.3), (("diagram",), 5.0)],
)
def test_search_vector_matches_scoring_every_chunk(
    collection, chunks, preferred, bonus
):
    scope = chunks[chunks["document_id"].isin(["F001", "F002"])]
    cosine = np.stack(scope["embedding"]) @ QUERY
    scores = pd.Series(
        cosine + bonus * scope["type"].isin(preferred), index=scope.index
    )
    expected = scope.loc[scores.sort_values(ascending=False).index[:10]]

    found = search_vector(
        QUERY,
        collection=collection,
        top_k=10,
        document_ids=["F001", "F002"],
        preferred_types=preferred,
        bonus=bonus,
    )

    assert found["chunk_id"].tolist() == expected["chunk_id"].tolist()
    assert found["rank"].tolist() == list(range(1, 11))
    # 가산점은 순위에만 쓰고 거리는 1 - cosine 그대로 남긴다.
    np.testing.assert_allclose(
        found["distance"], 1 - np.stack(expected["embedding"]) @ QUERY, atol=1e-5
    )


def test_single_document_strips_names_and_gives_type_bonus(
    config, collection, embedded, monkeypatch, caplog
):
    used = []
    original = guided_search.search_vector

    def spy(vector, **kwargs):
        used.append((kwargs["preferred_types"], kwargs["bonus"]))
        return original(vector, **kwargs)

    monkeypatch.setattr(guided_search, "search_vector", spy)
    model = FakeModel(
        typed=[typed(["table"], ["text_or_caption", "diagram"], [])],
        strip=[["예산", "일정", "조직"]],
    )
    with caplog.at_level(logging.INFO, logger="src.rag"):
        result = search("가상1의 예산은?", config, collection, model, ("F001",))

    assert [name for name, _ in model.calls] == ["typed", "strip"]
    assert "1. 사업명: 가상1 정보 시스템 구축 / 기관명: 기관1" in model.calls[1][1]
    assert embedded == [["가상1의 예산은?", "예산", "일정", "조직"]]
    # 원래 질문에는 가산점이 없고, 그룹이 둘이면 절반씩이다. 본문과 이미지는 함께 받는다.
    assert used == [
        ([], 0.0),
        (["table"], 0.1),
        (["text", "image", "diagram"], 0.05),
        ([], 0.0),
    ]
    assert result["rank"].tolist() == list(range(1, 11))
    assert set(result["document_id"]) == {"F001"}
    event = next(
        record.event_payload
        for record in caplog.records
        if record.event_payload["event"] == "multi_query_details"
    )
    assert [row["chunk_id"] for row in event["fused"]] == result["chunk_id"].tolist()


def test_comparison_searches_each_document_and_returns_five_each(
    config, collection, embedded
):
    model = FakeModel(split=[[["가", "나", "다"], ["라", "마", "바"]]])
    result = search("두 사업의 일정 비교", config, collection, model, ("F001", "F002"))
    assert [name for name, _ in model.calls] == ["split"]
    assert result["document_id"].tolist() == ["F001", "F002"] * 5
    assert result["chunk_id"].is_unique
    assert len(embedded) == 1


def test_split_queries_with_project_name_are_written_again_once(
    config, collection, embedded
):
    left = [["가상1 정보 시스템 구축 일정", "나", "다"], ["라", "마", "바"]]
    clean = [["일정", "나", "다"], ["라", "마", "바"]]
    model = FakeModel(split=[left, clean])
    search("두 사업의 일정 비교", config, collection, model, ("F001", "F002"))
    assert guided_search.NAME_LEFT in model.calls[1][1]
    assert embedded[0][1] == "일정"


def test_more_documents_than_top_k_are_searched_together(config, collection, embedded):
    model = FakeModel(typed=[typed([], [], [])], strip=[["가", "나", "다"]])
    result = search(
        "일정은?",
        replace(config, top_k=2),
        collection,
        model,
        ("F001", "F002", "F003"),
    )
    assert [name for name, _ in model.calls] == ["typed", "strip"]
    assert len(result) == 2


def test_requirement_code_chunks_come_first(config, collection, embedded):
    model = FakeModel(typed=[typed([], [], [])], strip=[["가", "나", "다"]])
    result = search("PSR-002의 내용은?", config, collection, model, ("F001",))
    has_code = result["embedding_text"].str.contains("PSR-002")
    assert has_code[:3].all()
    assert result["chunk_id"].is_unique and len(result) == 10
    assert result["rank"].tolist() == list(range(1, 11))


def test_without_selected_documents_names_and_codes_are_left_alone(
    config, collection, embedded
):
    model = FakeModel(typed=[typed([], [], [])])
    result = search("PSR-002의 내용은?", config, collection, model, None)
    assert [name for name, _ in model.calls] == ["typed"]
    assert embedded[0][1:] == ["검색어 1", "검색어 2", "검색어 3"]
    assert len(result) == 10


@pytest.mark.parametrize(
    "wrong",
    [
        "JSON이 아닌 답",
        typed(["table"], ["table"]),
        typed(["image"], [], []),
        typed(["table", "table"], [], []),
        typed(["table", "schedule", "diagram"], [], []),
        [{"query": "같은 말", "target_groups": []}] * 3,
    ],
)
def test_invalid_answer_is_asked_again_once(wrong):
    good = typed(["table"], [], [])
    queries, groups = guided_search.generate_typed_queries(
        "질문", model=FakeModel(typed=[wrong, good])
    )
    assert queries == ["질문", "검색어 1", "검색어 2", "검색어 3"]
    assert groups == [[], ["table"], [], []]
    with pytest.raises(ValueError, match="형식"):
        guided_search.generate_typed_queries("질문", model=FakeModel(typed=[wrong] * 2))


def test_chain_uses_guided_search_only_with_section_vectors(
    config, chunks, monkeypatch, tmp_path
):
    rag = RagConfig(
        tmp_path,
        config,
        ContextConfig(("project_name",), tmp_path / "images"),
        GenerationConfig("test-model"),
    )
    storage = StorageConfig(config.persist_directory, config.collection_name)
    save_chunks(chunks.assign(section_weight=0.0), storage)
    with pytest.raises(ValueError, match="섹션 벡터"), pipeline.open_rag_chain(rag):
        pass

    section_db = replace(config, persist_directory=tmp_path / "section")
    save_chunks(
        chunks, replace(storage, persist_directory=section_db.persist_directory)
    )
    found = chunks.head(1).assign(
        rank=1, distance=0.1, parsed_document_file="F001.json"
    )
    calls = []

    def fake_search(name):
        def run(question, **kwargs):
            calls.append((name, kwargs["document_ids"]))
            return found

        return run

    monkeypatch.setattr(
        tool, "OpenAI", lambda **kwargs: SimpleNamespace(close=lambda: None)
    )
    monkeypatch.setattr(tool, "create_model", lambda *args, **kwargs: object())
    monkeypatch.setattr(pipeline, "generate_answer", lambda *args, **kwargs: "답변")
    monkeypatch.setattr(tool, "retrieve_guided_chunks", fake_search("guided"))
    monkeypatch.setattr(tool, "retrieve_multi_query_chunks", fake_search("base"))
    for guided in (True, False):
        retrieval = replace(section_db, guided_search=guided)
        with pipeline.open_rag_chain(replace(rag, retrieval=retrieval)) as chain:
            assert pipeline.run_rag("질문", chain).answer == "답변"
    assert calls == [("guided", None), ("base", None)]
