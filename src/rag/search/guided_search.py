"""타입 가산점과 문서별 검색어를 쓰는 멀티쿼리 검색(C 개선안).

기준 멀티쿼리(multi_query.py)와 다른 점은 네 가지다.
1. 검색어마다 근거가 있을 법한 타입을 골라 그 타입의 점수에 TYPE_BONUS를 더한다.
2. 검색할 문서가 정해지면 생성한 검색어에서 사업명과 기관명을 뺀다.
3. 문서가 둘 이상이면 문서마다 검색어를 따로 만들어 고르게 가져온다.
4. 질문에 요구사항 번호가 있으면 그 번호가 적힌 청크를 맨 앞에 둔다.
섹션 벡터는 데이터 준비 단계(embedding.section_weight)에서 이미 섞여 있어야 한다.
"""

import json
import logging
import re
from collections.abc import Callable, Sequence
from itertools import groupby
from typing import Any

import pandas as pd
from chromadb.api.models.Collection import Collection
from langchain_core.messages import HumanMessage, SystemMessage
from openai import OpenAI

from src.common.embedding import embed_texts
from src.common.logging_utils import log_event

from ..config import RetrievalConfig
from ..schemas import RetrievedChunk
from .guided_search_prompts import (
    NAME_LEFT,
    REWRITE_PROMPT_VERSION,
    SPLIT_PROMPT,
    STRIP_PROMPT,
    TYPED_PROMPT,
    TYPED_PROMPT_VERSION,
)
from .multi_query import QUERY_COUNT, RRF_C, fuse_rankings
from .retrieval import search_vector

TYPE_BONUS = 0.1  # 실험의 β
CODE_CANDIDATES = 10
MAX_CODE_CHUNKS = 3
REQUIREMENT_CODE = re.compile(r"[A-Z]{2,4}-\d{2,3}")  # PSR-002 같은 요구사항 번호
# 본문과 이미지(캡션)는 한 그룹이라 항상 같은 가산점을 받는다.
GROUP_TYPES = {
    "text_or_caption": ("text", "image"),
    "table": ("table",),
    "schedule": ("schedule",),
    "diagram": ("diagram",),
}


def check_section_vectors(collection: Collection) -> None:
    """섹션 벡터를 섞어 만든 DB인지 확인한다. 아니면 다시 적재하도록 알린다."""
    if not (collection.metadata or {}).get("section_weight"):
        raise ValueError(
            "guided_search에는 섹션 벡터를 섞은 DB가 필요합니다. "
            "configs/data_pipeline.yaml의 embedding.section_weight를 확인하고 "
            "데이터 파이프라인으로 적재해주세요."
        )


def _ask(model: Any, system: str, text: str, parse: Callable[[Any], Any]) -> Any:
    """JSON 답을 parse로 검사해 반환한다. 형식이 틀리면 한 번만 다시 부른다."""
    for attempt in range(2):
        message = model.invoke(
            [SystemMessage(content=system), HumanMessage(content=text)]
        )
        usage = message.usage_metadata
        log_event(
            __name__,
            "token_usage",
            api="responses",
            model=getattr(model, "model_name", None),
            usage_source="api" if usage is not None else "unavailable",
            usage=usage,
        )
        content = message.content
        if not isinstance(content, str):
            content = "".join(
                block.get("text", "") for block in content if isinstance(block, dict)
            )
        try:
            return parse(json.loads(content))
        except (TypeError, ValueError) as error:
            reason = f"{type(error).__name__}: {error}"
            log_event(
                __name__,
                "guided_search_response_invalid",
                level=logging.WARNING,
                attempt=attempt + 1,
                reason=reason,
            )
    raise ValueError(f"검색어 응답이 정한 형식과 다릅니다. {reason}")


def _parse_queries(value: Any) -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) != QUERY_COUNT
        or not all(isinstance(query, str) and query.strip() for query in value)
    ):
        raise ValueError(f"검색어는 비어 있지 않은 문자열 {QUERY_COUNT}개여야 합니다.")
    return [query.strip() for query in value]


def generate_typed_queries(
    question: str, *, model: Any
) -> tuple[list[str], list[list[str]]]:
    """원래 질문과 생성한 검색어 3개, 검색어마다 고른 자료 그룹을 반환한다.

    원래 질문에는 그룹을 주지 않는다.
    """

    def parse(answer):
        if not isinstance(answer, list) or not all(
            isinstance(item, dict) and set(item) == {"query", "target_groups"}
            for item in answer
        ):
            raise ValueError("query와 target_groups를 담은 객체의 배열이 아닙니다.")
        queries = [question, *_parse_queries([item["query"] for item in answer])]
        if len({"".join(query.split()).casefold() for query in queries}) != len(
            queries
        ):
            raise ValueError("원본 또는 생성한 검색어가 중복되었습니다.")
        groups = [item["target_groups"] for item in answer]
        for chosen in groups:
            if (
                not isinstance(chosen, list)
                or len(chosen) > 2
                or not all(isinstance(group, str) for group in chosen)
                or len(set(chosen)) != len(chosen)
                or not set(chosen) <= GROUP_TYPES.keys()
            ):
                raise ValueError("target_groups가 정한 그룹과 다릅니다.")
        return queries, [[], *groups]

    return _ask(model, TYPED_PROMPT, question, parse)


def _document_info(
    collection: Collection, document_ids: Sequence[str]
) -> tuple[list[str], str]:
    """문서별 사업명과, 프롬프트에 넣을 사업명·기관명 목록을 DB의 메타데이터에서 읽는다."""
    names, lines = [], ["문서 정보:"]
    for number, document_id in enumerate(document_ids, start=1):
        stored = collection.get(
            where={"document_id": document_id}, limit=1, include=["metadatas"]
        )
        metadata = (
            json.loads(stored["metadatas"][0]["metadata"]) if stored["ids"] else {}
        )
        name = metadata.get("project_name") or ""
        organizations = metadata.get("organization") or []
        if isinstance(organizations, str):  # 이전 DB는 기관명을 문자열로 저장했다.
            organizations = [organizations]
        names.append(name)
        lines.append(f"{number}. 사업명: {name} / 기관명: {', '.join(organizations)}")
    return names, "\n".join(lines)


def strip_names(queries: Sequence[str], info: str, *, model: Any) -> list[str]:
    """생성한 검색어 3개에서 사업명과 기관명을 뺀다."""
    listed = "\n".join(f"{i}. {query}" for i, query in enumerate(queries, start=1))
    return _ask(model, STRIP_PROMPT, f"{info}\n\n검색 질문:\n{listed}", _parse_queries)


def has_project_name(query: str, project_name: str) -> bool:
    """사업명의 단어(두 글자 이상)가 둘 넘게 들어 있으면 사업명이 남은 것으로 본다."""
    words = {word for word in re.findall(r"\w+", project_name) if len(word) >= 2}
    return sum(word in query for word in words) > 2


def split_queries(
    question: str, names: Sequence[str], info: str, *, model: Any
) -> list[list[str]]:
    """문서마다 검색어 3개를 만든다. 사업명이 남아 있으면 한 번만 다시 쓰게 한다."""

    def parse(answer):
        if not isinstance(answer, list) or len(answer) != len(names):
            raise ValueError("문서마다 검색어 배열이 하나씩 필요합니다.")
        return [_parse_queries(queries) for queries in answer]

    text = f"사용자 질문:\n{question}\n\n{info}"
    split = _ask(model, SPLIT_PROMPT, text, parse)
    if any(
        has_project_name(query, name)
        for name, queries in zip(names, split, strict=True)
        for query in queries
    ):
        previous = json.dumps(split, ensure_ascii=False)
        text = f"{text}\n\n이전 답:\n{previous}\n\n{NAME_LEFT}"
        split = _ask(model, SPLIT_PROMPT, text, parse)
    return split


def retrieve_guided_chunks(
    question: str,
    *,
    config: RetrievalConfig,
    collection: Collection,
    client: OpenAI,
    model: Any,
    document_ids: Sequence[str] | None = None,
) -> pd.DataFrame:
    """질문 하나의 최종 top_k개 청크를 순위대로 반환한다.

    문서가 정해지지 않았으면(document_ids=None) 검색어의 사업명을 그대로 두고 요구사항 번호도
    우선하지 않는다. 문서가 top_k개보다 많으면 문서별로 나누지 않고 함께 검색한다.
    """
    if not question.strip():
        raise ValueError("질문은 비어 있을 수 없습니다.")
    if document_ids is not None and not document_ids:
        raise ValueError("검색할 문서 목록은 비어 있을 수 없습니다.")
    k = config.top_k
    if collection.count() == 0:
        return pd.DataFrame(columns=list(RetrievedChunk.__annotations__))

    # 1. 검색어 준비. 나눈 검색어만 쓰는 질문은 공통 검색어를 만들지 않는다.
    codes, names, info = [], [], ""
    if document_ids is not None:
        codes = REQUIREMENT_CODE.findall(question)
        names, info = _document_info(collection, document_ids)
    is_split = 2 <= len(names) <= k
    shared, groups, split = [], [], []
    if not is_split or codes:
        shared, groups = generate_typed_queries(question, model=model)
        if document_ids is not None:
            shared = [question, *strip_names(shared[1:], info, model=model)]
    if is_split:
        split = split_queries(question, names, info, model=model)

    requests = []

    def add_queries(queries, chosen, scope, contains=()):
        for query, picked in zip(queries, chosen, strict=True):
            requests.append(
                {
                    "query": query,
                    "target_groups": picked,
                    "document_ids": scope,
                    "contains": contains,
                }
            )

    if is_split:
        for document_id, own in zip(document_ids, split, strict=True):
            add_queries([question, *own], [[]] * (QUERY_COUNT + 1), [document_id])
    else:
        add_queries(shared, groups, document_ids)
    if codes:
        add_queries(shared, groups, document_ids, codes)
    final, searches = rank_guided_queries(
        question, requests, config=config, collection=collection, client=client
    )
    log_event(
        __name__,
        "multi_query_details",
        prompt_version=f"{TYPED_PROMPT_VERSION}+{REWRITE_PROMPT_VERSION}",
        document_ids=document_ids,
        rrf_constant=RRF_C,
        type_bonus=TYPE_BONUS,
        requirement_codes=codes,
        model=getattr(model, "model_name", None),
        searches=searches,
        fused=final[["chunk_id", "rank"]].to_dict(orient="records"),
    )
    return final


def rank_guided_queries(
    question: str,
    requests: list[dict],
    *,
    config: RetrievalConfig,
    collection: Collection,
    client: OpenAI | None,
) -> tuple[pd.DataFrame, list[dict]]:
    """같은 검색어·범위·유형을 실시간 검색과 저장 기록 재현에 공통으로 적용한다."""
    k = config.top_k
    texts = list(dict.fromkeys([question, *(item["query"] for item in requests)]))
    embedded = embed_texts(
        texts, client=client, model=config.embedding_model, log_module=__name__
    )
    vectors = dict(zip(texts, embedded, strict=True))
    if len(embedded[0]) != collection.metadata["embedding_dimensions"]:
        raise ValueError("질문 벡터의 차원이 컬렉션과 일치하지 않습니다.")

    # 2. 검색어마다 찾아 RRF로 합친다.
    searches = []

    def search(batch, scope, top_k, contains):
        rankings = []
        for item in batch:
            query, picked = item["query"], item["target_groups"]
            found = search_vector(
                vectors[query],
                collection=collection,
                top_k=top_k,
                document_ids=scope,
                preferred_types=[
                    kind for group in picked for kind in GROUP_TYPES[group]
                ],
                bonus=TYPE_BONUS / len(picked) if picked else 0.0,
                contains=contains,
            )
            rankings.append(found)
            entries = found[["chunk_id", "rank", "distance"]].to_dict(orient="records")
            searches.append(
                {
                    "query": query,
                    "target_groups": picked,
                    "document_ids": scope,
                    "contains": list(contains),
                    "results": entries,
                }
            )
        return fuse_rankings(rankings, constant=RRF_C, top_k=top_k)[0]

    parts = []
    first = None
    for (scope, contains), batch in groupby(
        requests,
        key=lambda item: (
            tuple(item["document_ids"]) if item["document_ids"] is not None else None,
            tuple(item["contains"]),
        ),
    ):
        if contains:
            first = search(batch, scope, CODE_CANDIDATES, contains).head(
                MAX_CODE_CHUNKS
            )
        else:
            parts.append(search(batch, scope, k, contains))
    if not parts:
        raise ValueError("기본 검색어가 없습니다.")
    final = pd.concat(parts).sort_values("rank", kind="stable")
    if first is not None:
        final = pd.concat([first, final[~final["chunk_id"].isin(first["chunk_id"])]])
    final = final.head(k).reset_index(drop=True)
    final["rank"] = range(1, len(final) + 1)
    return final, searches
