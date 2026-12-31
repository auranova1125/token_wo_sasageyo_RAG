"""RRF 후보를 원본 질문과 함께 비교하는 v4 기본 목록형 리랭킹."""

import json
import logging
from time import perf_counter

import pandas as pd
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from src.common.logging_utils import log_event

from ..config import RERANK_FINAL_K as FINAL_K
from ..context import model_attributes

CANDIDATE_K = 30
PROMPT_VERSION = "rank_basic_v4"
RERANK_PROMPT = f"""질문과 후보 청크를 함께 읽고 각 후보를 원본 질문과 대조하여 관련성 순서로 정렬한다.
질문 대상 사업·기관·조건이 일치하는지 확인하고, 답변에 필요한 사실과 조건을 직접 뒷받침하는 후보를 우선한다.
단어만 비슷하거나 다른 사업에 관한 후보는 낮게 배치한다. 주어진 내용 밖의 사실을 추정하지 않는다.
질문과 모든 후보를 비교한 뒤 관련성이 가장 높은 후보부터 순서대로 정확히 {FINAL_K}개를 선택한다.
직접 근거가 {FINAL_K}개보다 적어도 나머지 후보를 상대적인 관련성 순으로 선택해 {FINAL_K}개를 채운다.
각 후보의 number 값만 사용한다. 첫 번호가 1위이며 같은 번호를 두 번 선택하지 않는다.
출력 전에 번호 개수, 중복, 후보 범위를 확인한다. 설명이나 마크다운 없이 JSON 정수 배열 하나만 반환한다."""

# 실험과 동일하게 이미지 청크도 캡션 등 텍스트 정보만 비교한다.
_CANDIDATE_FIELDS = (
    "document_id",
    "type",
    "metadata",
    "position",
    "content",
    "attributes",
)


def build_payload(question: str, candidates: pd.DataFrame) -> dict:
    """문서별 메타데이터를 한 번만 보내고 후보 번호와 원래 순서를 유지한다."""
    documents = {}
    rows = candidates[list(_CANDIDATE_FIELDS)].to_dict(orient="records")
    for number, row in enumerate(rows, 1):
        doc_id = row["document_id"]
        metadata = row["metadata"]
        if documents.setdefault(doc_id, metadata) == metadata:
            del row["metadata"]
        row["number"] = number
        row["attributes"] = model_attributes(
            row["type"], row["content"], row["attributes"]
        )
    return {"question": question, "document_metadata": documents, "candidates": rows}


def validate_order(order: object, candidate_count: int) -> list[int]:
    """응답의 1부터 시작하는 후보 번호를 검증하고 모델이 정한 순서를 유지한다."""
    if not isinstance(order, list):
        raise TypeError("순위는 후보 번호의 JSON 배열이어야 합니다.")
    if len(order) != FINAL_K:
        raise ValueError(
            f"후보 번호가 {FINAL_K}개 필요합니다. 실제 응답은 {len(order)}개입니다."
        )
    if not all(type(number) is int for number in order):
        raise TypeError("후보 번호는 정수여야 합니다.")
    if len(set(order)) != FINAL_K:
        raise ValueError("후보 번호가 중복되었습니다.")
    if any(number < 1 or number > candidate_count for number in order):
        raise ValueError("후보 번호가 실제 후보 범위를 벗어났습니다.")
    return order


def rerank_chunks(
    question: str,
    candidates: pd.DataFrame,
    *,
    model: ChatOpenAI,
    search_round: int = 1,
) -> pd.DataFrame:
    """RRF 순서의 후보에 임시 번호를 붙여 한 번에 비교하고 최종 순위로 반환한다."""
    count = len(candidates)
    started = perf_counter()
    details = {
        "number": search_round,
        "method": "rag",
        "model": model.model_name,
        "prompt_version": PROMPT_VERSION,
        "candidate_count": count,
    }
    try:
        if count < FINAL_K:
            raise ValueError(f"RRF 후보가 최소 {FINAL_K}개 필요합니다. 실제: {count}개")
        if candidates["chunk_id"].duplicated().any():
            raise ValueError("RRF 후보 ID가 중복되었습니다.")

        payload = build_payload(question, candidates)
        message = model.invoke(
            [
                SystemMessage(content=RERANK_PROMPT),
                HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
            ]
        )
        usage = message.usage_metadata
        log_event(
            __name__,
            "token_usage",
            api="responses",
            model=model.model_name,
            usage_source="api" if usage is not None else "unavailable",
            usage=usage,
        )
        content = message.content
        if not isinstance(content, str):
            content = "".join(
                block.get("text", "") for block in content if isinstance(block, dict)
            )
        numbers = validate_order(json.loads(content), count)
        selected = candidates.iloc[[number - 1 for number in numbers]].reset_index(
            drop=True
        )
        selected["rank"] = range(1, FINAL_K + 1)
    except Exception as error:
        log_event(
            __name__,
            "reranking_failed",
            level=logging.ERROR,
            **details,
            elapsed_seconds=round(perf_counter() - started, 3),
            error_type=type(error).__name__,
        )
        raise

    log_event(
        __name__,
        "reranking_completed",
        **details,
        elapsed_seconds=round(perf_counter() - started, 3),
        input_format="document_metadata_v1",
        number_order=numbers,
        result_count=len(selected),
    )
    return selected
