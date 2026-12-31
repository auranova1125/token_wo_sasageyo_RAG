"""Type-aware RRF: 원본 질문에 필요한 유형별 1위 청크로 리랭킹 후보를 보강한다."""

from collections.abc import Sequence
from typing import Literal

import pandas as pd
from chromadb.api.models.Collection import Collection
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from openai import OpenAI
from pydantic import BaseModel

from src.common.embedding import embed_texts
from src.common.local_vlm import model_api
from src.common.logging_utils import log_event

from .retrieval import _parse_query_result

TYPE_PROMPT = """원본 질문에 답하려면 어떤 형태의 자료가 필요한지 판단하세요.
- schedule(스케줄): 추진 단계, 시점, 기간, 월별·분기별 일정이 필요한 질문
- diagram(다이어그램): 조직 구성, 구성 요소 사이의 관계, 업무 흐름이나 처리 순서가 필요한 질문
- table(표): 항목별 수치나 조건, 요구사항 등을 행과 열에 따라 비교하거나 찾아야 하는 질문
표현에 해당 단어가 없어도 질문에서 요구하는 정보를 기준으로 판단하세요.
필요한 유형을 모두 선택하고 해당하는 유형이 없으면 빈 목록을 반환하세요."""


class QuestionTypes(BaseModel):
    types: list[Literal["schedule", "diagram", "table"]]


def detect_types(question: str, *, model: ChatOpenAI) -> list[str]:
    """두 실험이 공유하는 프롬프트로 모든 자료 유형을 한 번에 감지한다."""
    detector = model.with_structured_output(QuestionTypes, include_raw=True)
    response = detector.invoke(
        [SystemMessage(content=TYPE_PROMPT), HumanMessage(content=question)]
    )
    usage = response["raw"].usage_metadata
    log_event(
        __name__,
        "token_usage",
        api=model_api(model),
        model=model.model_name,
        usage_source="api" if usage is not None else "unavailable",
        usage=usage,
    )
    if response["parsing_error"] is not None:
        raise response["parsing_error"]
    return list(dict.fromkeys(response["parsed"].types))


def search_type_first(
    collection: Collection,
    vector: list[float],
    kind: str,
    document_ids: Sequence[str] | None,
) -> dict | None:
    """기존 검색과 같은 문서 범위 안에서 지정 유형의 유사도 1위만 찾는다."""
    where = {"type": kind}
    if document_ids is not None:
        if not document_ids:
            return None
        where = {"$and": [where, {"document_id": {"$in": list(document_ids)}}]}
    result = collection.query(
        query_embeddings=[vector],
        n_results=1,
        where=where,
        include=["documents", "metadatas", "distances"],
    )
    hits = _parse_query_result(result)
    return None if hits.empty else hits.to_dict(orient="records")[0]


def extend_pool(
    original: list[dict], first_hits: dict[str, dict | None]
) -> tuple[list[dict], list[dict]]:
    """RRF 순서를 보존하고 유형별 1위가 중복이면 다음 후보로 대체하지 않는다."""
    pool = list(original)
    seen = {row["chunk_id"] for row in pool}
    trace = []
    for kind, hit in first_hits.items():
        cid = hit["chunk_id"] if hit is not None else None
        if hit is None:
            action = "no_hit"
        elif cid in seen:
            action = "duplicate"
        else:
            action = "added"
            seen.add(cid)
            pool.append(dict(hit, rank=len(pool) + 1))
        trace.append(
            {
                "type": kind,
                "chunk_id": cid,
                "action": action,
                "distance": hit["distance"] if hit is not None else None,
            }
        )
    return pool, trace


def augment_rrf_candidates(
    question: str,
    chunks: pd.DataFrame,
    *,
    enabled: Sequence[str],
    model: ChatOpenAI,
    collection: Collection,
    client: OpenAI,
    embedding_model: str,
    document_ids: Sequence[str] | None = None,
) -> pd.DataFrame:
    """원본 질문의 임베딩을 감지된 모든 유형의 검색에 공유한다."""
    if not enabled or chunks.empty or (document_ids is not None and not document_ids):
        return chunks
    detected = detect_types(question, model=model)
    kinds = [kind for kind in enabled if kind in detected]
    first_hits = {}
    if kinds:
        vector = embed_texts(
            [question], client=client, model=embedding_model, log_module=__name__
        )[0]
        for kind in kinds:
            first_hits[kind] = search_type_first(collection, vector, kind, document_ids)

    pool, trace = extend_pool(chunks.to_dict(orient="records"), first_hits)
    log_event(
        __name__,
        "type_aware_rrf_completed",
        detected_types=detected,
        enabled_types=list(enabled),
        original_count=len(chunks),
        candidate_count=len(pool),
        trace=trace,
    )
    if len(pool) == len(chunks):
        return chunks
    return pd.DataFrame(pool, columns=chunks.columns)
