"""기존 RAG를 실행하고 질문별 검색·컨텍스트·답변·실패를 수집한다."""

import logging
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

import pandas as pd

from src.common.logging_utils import capture_events, log_event, summarize_token_usage
from src.data_pipeline.document_input import load_documents
from src.rag.pipeline import open_rag_chain, run_rag
from src.rag.search.retrieval import open_collection

from .reports import write_answer_report
from .results import fingerprint, save_json

_INDEX_PAGE_SIZE = 1000


def load_corpus(directory: Path) -> list[dict]:
    """평가에 사용할 파싱 문서를 검증해 읽는다. API·벡터 DB는 사용하지 않는다."""
    return load_documents(directory)


def inspect_index(rag_config, documents: list[dict]) -> dict:
    """평가 원본과 DB의 문서·내용 해시가 같은지 검사하고 인덱스 조건을 반환한다."""
    collection = open_collection(rag_config.retrieval)
    expected = {doc["document_id"]: fingerprint(doc) for doc in documents}
    counts = Counter()
    mismatched = set()
    chunk_count = collection.count()
    # 대형 컬렉션을 한 번에 읽으면 SQLite의 SQL 변수 수 한도를 넘을 수 있다.
    for offset in range(0, chunk_count, _INDEX_PAGE_SIZE):
        page = collection.get(
            include=["metadatas"], limit=_INDEX_PAGE_SIZE, offset=offset
        )
        for metadata in page["metadatas"]:
            if (
                not metadata
                or not {"document_id", "parsed_document_sha256"} <= metadata.keys()
            ):
                raise ValueError("평가 DB에 문서 해시가 있는 청크가 필요합니다.")
            document_id = metadata["document_id"]
            counts[document_id] += 1
            if metadata["parsed_document_sha256"] != expected.get(document_id):
                mismatched.add(document_id)
    if not counts:
        raise ValueError(
            "평가 DB에 문서 해시가 있는 청크가 필요합니다. 데이터 파이프라인으로 적재해주세요."
        )
    if sum(counts.values()) != chunk_count:
        raise ValueError("평가 DB의 청크 수가 조회 중 변경되었습니다.")
    if counts.keys() != expected.keys():
        raise ValueError(
            "평가 원본 폴더와 DB의 문서 목록이 다릅니다. 같은 원본으로 별도 DB를 준비해주세요."
        )
    if mismatched:
        raise ValueError(
            f"DB와 평가 원본 내용이 다릅니다. 다시 적재할 문서: {sorted(mismatched)}"
        )
    return {
        "metadata": collection.metadata,
        "configuration": collection.configuration,
        "chunk_count": chunk_count,
        "document_counts": dict(counts),
    }


def _case_record(question, capture, events, elapsed, status, error):
    chunks = capture.get("chunks")
    records = None
    if chunks is not None:
        chunks = chunks.copy()
        chunks["content_chars"] = chunks["content"].str.len()
        chunks["embedding_text_chars"] = chunks["embedding_text"].str.len()
        records = chunks.to_dict(orient="records")
    context = capture.get("context")
    started = next((e for e in events if e["event"] == "rag_run_started"), {})
    usage = summarize_token_usage(
        [e.get("usage") for e in events if e["event"] == "token_usage"]
    )
    if status != "completed":
        usage["token_usage_complete"] = False
        if not any(event["event"] == "token_usage" for event in events):
            for field in ("input_tokens", "output_tokens", "total_tokens"):
                usage[field] = None
    return {
        "question_id": question["question_id"],
        "question": question["question"],
        "run_id": started.get("run_id"),
        "status": status,
        "elapsed_seconds": round(elapsed, 3),
        **usage,
        "retrieved_chunks": records,
        "context": asdict(context) if context is not None else None,
        "answer": capture.get("answer"),
        "error": error,
        "events": events,
    }


def run_cases(
    questions: pd.DataFrame,
    rag_config,
    directory: Path,
    *,
    documents: pd.DataFrame | None = None,
    progress=None,
    retriever=None,
) -> None:
    """체인을 한 번 열고 질문을 독립 실행한다. 실패는 저장하고 다음 질문을 처리한다.

    KeyboardInterrupt에는 진행 중인 질문 기록을 저장하고 중단을 전달한다.
    """
    capture = {}
    items = questions.to_dict(orient="records")
    records = []
    answers = directory / "answers"
    if documents is None:
        documents = (
            pd.DataFrame(load_corpus(directory / "documents")).set_index("document_id")
            if any(item.get("evidence_groups") for item in items)
            else pd.DataFrame()
        )
    save_json(answers / "answers.json", records)
    write_answer_report(answers, items, records, documents)
    chain_options = {"capture": capture}
    if retriever is not None:
        chain_options["retriever"] = retriever
    with open_rag_chain(rag_config, **chain_options) as chain:
        for question in items:
            capture.clear()
            started = perf_counter()
            status, error = "completed", None
            with capture_events("src") as events:
                try:
                    result = run_rag(question["question"], chain)
                    capture["answer"] = result.answer
                except KeyboardInterrupt:
                    status, error = (
                        "interrupted",
                        {"type": "KeyboardInterrupt", "message": "사용자 중단"},
                    )
                    raise
                except Exception as exc:  # noqa: BLE001 - 질문별 외부 API·DB 실패를 저장하고 다음 사례를 실행한다.
                    status = "error"
                    stage = (
                        "generation"
                        if "context" in capture
                        else "context"
                        if "chunks" in capture
                        else "retrieval"
                    )
                    error = {
                        "type": type(exc).__name__,
                        "message": str(exc),
                        "stage": stage,
                    }
                    log_event(
                        __name__,
                        "evaluation_case_failed",
                        level=logging.ERROR,
                        question_id=question["question_id"],
                        reason=str(exc),
                    )
                finally:
                    record = _case_record(
                        question,
                        capture,
                        events,
                        perf_counter() - started,
                        status,
                        error,
                    )
                    records.append(record)
                    save_json(answers / "answers.json", records)
                    write_answer_report(answers, items, records, documents)
            if progress is not None:
                progress(question["question_id"], status)
