"""RRF 점수 합산과 최종 순위 계약을 검증한다."""

import pandas as pd
import pytest

from src.rag.search.multi_query import fuse_rankings


def test_fusion_scores_rank_ties_and_representative_distance():
    first = pd.DataFrame([
        {"chunk_id": "a", "rank": 1, "distance": 0.3},
        {"chunk_id": "b", "rank": 2, "distance": 0.4},
    ])
    second = pd.DataFrame([
        {"chunk_id": "b", "rank": 1, "distance": 0.1},
        {"chunk_id": "c", "rank": 2, "distance": 0.2},
    ])
    chunks, scores = fuse_rankings([first, second], constant=60, top_k=3)
    assert chunks["chunk_id"].tolist() == ["b", "a", "c"]
    assert chunks["rank"].tolist() == [1, 2, 3]
    assert scores[0]["rrf_score"] == pytest.approx(1 / 62 + 1 / 61)
    assert chunks.iloc[0]["distance"] == 0.1
    assert first["rank"].tolist() == [1, 2]


def test_empty_results_and_constant_validation():
    empty = pd.DataFrame(columns=["chunk_id", "rank", "distance"])
    chunks, scores = fuse_rankings([empty, empty])
    assert chunks.empty and chunks.columns.tolist() == empty.columns.tolist()
    assert scores == []
    with pytest.raises(ValueError):
        fuse_rankings([empty], constant=-1)
