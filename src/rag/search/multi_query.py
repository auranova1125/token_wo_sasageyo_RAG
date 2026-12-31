"""타입 유도 Multi-query와 RRF를 기존 RAG 단계에 연결한다."""

import json
import math
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pandas as pd
from langchain_core.messages import HumanMessage, SystemMessage
from openai import OpenAI

from src.common.local_vlm import model_api
from src.common.logging_utils import log_event

from ..config import RetrievalConfig
from .retrieval import retrieve_chunks

TYPE_PROMPT_VERSION = "multi_query_type_guided_v2"
TYPE_PROMPT = """당신은 문서 검색을 위한 질문을 생성하는 도우미입니다.
사용자 질문의 답변을 찾기 위해 서로 다른 검색 질문 3개를 생성하세요.
질문의 대상, 조건과 필요한 정보는 유지하세요.

다음 기준에 따라 텍스트 외 자료가 답변에 유용할 가능성을 판단하세요.
- table: 항목별 비교, 수치, 금액, 기준, 자격, 요구사항 등의 표
- schedule: 업무별 수행 시기, 단계별 기간, 추진 일정 등의 일정표
- diagram: 조직 구성, 역할 관계, 추진체계, 절차 흐름 등의 도식

생성 규칙:
1. 적합한 비텍스트 타입이 있다고 판단되면 해당 자료의 형태와 찾으려는 내용을 드러내는 질문을 우선 생성하세요.
2. 관련 타입이 여러 개라면 질문 3개에 필요한 관점을 나누어 반영하세요.
3. 각 질문에는 대상과 필요한 정보를 구체적으로 유지하세요.
4. 질문에서 확인할 수 없는 기관명, 날짜, 수치, 관계 또는 사실을 만들지 마세요.
5. 특정 타입의 자료가 실제로 존재한다고 단정하지 마세요.
6. 타입을 판단하기 어렵다면 일반적인 검색 질문으로 작성하세요.
7. 최종 출력 전에 원본 질문과 생성 질문 3개를 서로 비교하세요. 대소문자와 연속 공백의 차이를 무시했을 때 원본 또는 다른 생성 질문과 같은 질문이 있으면 다른 표현으로 다시 작성하고 중복 여부를 재확인하세요.
8. 검사 과정이나 설명을 출력하지 말고 검색 질문 3개를 JSON 문자열 배열로만 출력하세요."""

QUERY_COUNT = 3
TOP_K = 10
RRF_C = 60


def generate_search_queries(question: str, *, model: Any) -> list[str]:
    """원본과 재표현 질문 3개를 반환한다. 오류 시 기존 중복 검사 정책을 따른다."""
    if not question.strip():
        raise ValueError("질문은 비어 있을 수 없습니다.")
    message = model.invoke(
        [SystemMessage(content=TYPE_PROMPT), HumanMessage(content=question)]
    )
    usage = message.usage_metadata
    log_event(
        __name__,
        "token_usage",
        api=model_api(model),
        model=getattr(model, "model_name", None),
        usage_source="api" if usage is not None else "unavailable",
        usage=usage,
    )
    content = message.content
    if not isinstance(content, str):
        content = "".join(
            block.get("text", "") for block in content if isinstance(block, dict)
        )
    variants = json.loads(content)
    if (
        not isinstance(variants, list)
        or len(variants) != QUERY_COUNT
        or not all(isinstance(q, str) and q.strip() for q in variants)
    ):
        raise ValueError(
            "재표현 응답은 비어 있지 않은 질문 3개의 JSON 배열이어야 합니다."
        )
    queries = [question, *(q.strip() for q in variants)]
    if len({" ".join(q.split()).casefold() for q in queries}) != len(queries):
        raise ValueError("원본 또는 재표현 질문이 중복되었습니다.")
    log_event(
        __name__,
        "multi_query_generated",
        prompt_version=TYPE_PROMPT_VERSION,
        model=getattr(model, "model_name", None),
        queries=queries,
    )
    return queries


def retrieve_multi_query_chunks(
    question: str,
    *,
    config: RetrievalConfig,
    collection: Any,
    client: OpenAI,
    model: Any,
    document_ids: Sequence[str] | None = None,
) -> pd.DataFrame:
    """선택한 문서에서 질문별 상위 k개를 검색해 RRF로 합친다."""
    queries = generate_search_queries(question, model=model)
    # 독립 멀티쿼리 실험은 기존의 고정 k=10을 사용한다.
    k = config.top_k if config.multi_query else TOP_K
    search_config = replace(config, top_k=k)
    rankings = []
    searches = []
    for query in queries:
        found = retrieve_chunks(
            query,
            config=search_config,
            collection=collection,
            client=client,
            document_ids=document_ids,
        )
        rankings.append(found)
        entries = [
            {
                "chunk_id": row["chunk_id"],
                "rank": int(row["rank"]),
                "distance": row["distance"],
            }
            for row in found.to_dict(orient="records")
        ]
        searches.append({"query": query, "results": entries})
    chunks, fused = fuse_rankings(rankings, constant=RRF_C, top_k=k)
    log_event(
        __name__,
        "multi_query_details",
        prompt_version=TYPE_PROMPT_VERSION,
        document_ids=document_ids,
        rrf_constant=RRF_C,
        model=getattr(model, "model_name", None),
        searches=searches,
        fused=fused,
    )
    return chunks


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
