"""유형별 1위 검색과 RRF 후보 보강을 외부 요청 없이 검증한다."""

from unittest.mock import Mock

import pandas as pd
import pytest
from langchain_core.messages import AIMessage

from src.rag.search import type_aware_rrf as aware


def hit(cid):
    return {"chunk_id": cid, "distance": 0.2, "rank": 1}


def test_duplicate_top_one_is_skipped_and_original_order_is_preserved():
    original = [dict(hit(str(i)), rank=i) for i in range(1, 31)]
    hits = {"schedule": hit("1"), "diagram": hit("new"), "table": hit("new")}
    pool, trace = aware.extend_pool(original, hits)
    assert pool[:30] == original
    assert pool[30] == dict(hit("new"), rank=31)
    assert [item["action"] for item in trace] == ["duplicate", "added", "duplicate"]
    assert len(original) == 30
    assert hits["diagram"]["rank"] == 1


def test_search_top_one_applies_type_and_document_scope(monkeypatch):
    collection = Mock()
    parse = Mock(return_value=pd.DataFrame([hit("first")]))
    monkeypatch.setattr(aware, "_parse_query_result", parse)
    vector = [0.2, 0.1]
    assert aware.search_type_first(collection, vector, "table", ["A", "B"]) == hit(
        "first"
    )
    query = collection.query.call_args.kwargs
    assert query["where"] == {
        "$and": [{"type": "table"}, {"document_id": {"$in": ["A", "B"]}}]
    }
    assert query["n_results"] == 1
    assert query["query_embeddings"] == [vector]
    parse.return_value = pd.DataFrame()
    assert aware.search_type_first(collection, vector, "diagram", None) is None
    assert collection.query.call_args.kwargs["where"] == {"type": "diagram"}
    assert aware.search_type_first(collection, vector, "table", []) is None
    assert collection.query.call_count == 2


@pytest.mark.parametrize(
    ("enabled", "detected", "expected"),
    [
        (("schedule", "diagram"), ["table"], []),
        (
            ("schedule", "diagram"),
            ["diagram", "schedule", "table"],
            ["schedule", "diagram"],
        ),
        (
            ("schedule", "diagram", "table"),
            ["table", "diagram", "schedule", "table"],
            ["schedule", "diagram", "table"],
        ),
        (("schedule", "diagram", "table"), [], []),
    ],
)
def test_detection_and_embedding_are_shared_across_types(
    monkeypatch, enabled, detected, expected
):
    model = Mock(model_name="mock")
    detector = model.with_structured_output.return_value
    detector.invoke.return_value = {
        "raw": AIMessage(content=""),
        "parsed": aware.QuestionTypes(types=detected),
        "parsing_error": None,
    }
    embed = Mock(return_value=[[1.0]])
    search = Mock(side_effect=lambda db, vector, kind, docs: hit(kind))
    monkeypatch.setattr(aware, "embed_texts", embed)
    monkeypatch.setattr(aware, "search_type_first", search)
    frame = pd.DataFrame([dict(hit(str(i)), rank=i) for i in range(1, 31)])
    result = aware.augment_rrf_candidates(
        "원본",
        frame,
        enabled=enabled,
        model=model,
        collection=Mock(),
        client=Mock(),
        embedding_model="test",
        document_ids=("doc",),
    )
    detector.invoke.assert_called_once()
    assert detector.invoke.call_args.args[0][1].content == "원본"
    assert embed.call_count == int(bool(expected))
    if expected:
        assert embed.call_args.args[0] == ["원본"]
    assert [c.args[2:] for c in search.call_args_list] == [
        (kind, ("doc",)) for kind in expected
    ]
    pd.testing.assert_frame_equal(result.iloc[:30], frame)
    assert result.chunk_id.tolist()[30:] == expected
    assert result["rank"].tolist() == list(range(1, len(result) + 1))


def test_no_hit_has_separate_trace():
    pool, trace = aware.extend_pool([hit("old")], {"diagram": None})
    assert pool == [hit("old")]
    assert trace[0]["action"] == "no_hit"
