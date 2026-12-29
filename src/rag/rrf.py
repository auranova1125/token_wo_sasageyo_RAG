"""검색 순위 목록을 Reciprocal Rank Fusion으로 결합한다."""

import math

import pandas as pd


def fuse_rankings(
    rankings: list[pd.DataFrame], *, constant: float = 60, top_k: int = 10
) -> tuple[pd.DataFrame, list[dict]]:
    """동일 청크의 역순위 점수를 합산하고 최종 청크와 점수 내역을 반환한다.

    입력 rank는 각 검색의 1부터 시작하는 원래 순위다. distance는 최고 순위로
    검색된 행의 값이며, 같은 순위는 먼저 검색한 질문의 행을 사용한다. RRF 점수
    동률은 chunk_id로 정렬한다. 입력 DataFrame은 변경하지 않는다.
    """
    if isinstance(constant, bool) or not isinstance(constant, (int, float)):
        raise TypeError("RRF 상수는 숫자여야 합니다.")
    if not math.isfinite(constant) or constant < 0:
        raise ValueError("RRF 상수는 0 이상의 유한한 숫자여야 합니다.")
    if type(top_k) is not int or top_k <= 0:
        raise ValueError("top_k는 양의 정수여야 합니다.")
    if not rankings:
        raise ValueError("검색 결과 목록이 하나 이상 필요합니다.")

    candidates = {}
    for query_index, ranking in enumerate(rankings):
        if not {"chunk_id", "rank"}.issubset(ranking.columns):
            raise ValueError("검색 결과에 chunk_id와 rank가 필요합니다.")
        for row in ranking.to_dict(orient="records"):
            chunk_id = row["chunk_id"]
            rank = row["rank"]
            if not isinstance(chunk_id, str) or not chunk_id:
                raise ValueError("chunk_id는 비어 있지 않은 문자열이어야 합니다.")
            if isinstance(rank, bool) or not isinstance(rank, int) or rank <= 0:
                raise ValueError("rank는 1 이상의 정수여야 합니다.")
            if chunk_id not in candidates:
                candidates[chunk_id] = {
                    "score": 0.0,
                    "row": row,
                    "best": (rank, query_index),
                }
            item = candidates[chunk_id]
            item["score"] += 1.0 / (constant + rank)
            if (rank, query_index) < item["best"]:
                item["row"], item["best"] = row, (rank, query_index)

    ordered = sorted(candidates.items(), key=lambda item: (-item[1]["score"], item[0]))[
        :top_k
    ]
    rows, details = [], []
    for rank, (chunk_id, item) in enumerate(ordered, start=1):
        row = dict(item["row"])
        row["rank"] = rank
        rows.append(row)
        details.append({"chunk_id": chunk_id, "rrf_score": item["score"], "rank": rank})
    return pd.DataFrame(rows, columns=rankings[0].columns), details
