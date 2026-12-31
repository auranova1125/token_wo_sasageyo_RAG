"""Terra가 만든 검색어와 문서 범위를 고정한 C·D 검색 비교."""

from dataclasses import replace
from pathlib import Path
from time import perf_counter

import pandas as pd

from src.common.embedding import embed_texts
from src.rag.search.guided_search import rank_guided_queries
from src.rag.search.reranking import CANDIDATE_K, rerank_chunks
from src.rag.search.retrieval import open_collection
from src.rag.search.type_aware_rrf import extend_pool, search_type_first

from .results import load_json, load_snapshot, save_json
from .retrieval import _search_metrics


def _rows(question, documents, stage, chunks):
    """원본 구절을 기준으로 그룹별 최초 순위와 전체 근거 충족 여부를 기록한다."""
    measures = _search_metrics(
        question["evidence_groups"], chunks, documents, k=len(chunks), available=True
    )
    return {
        "stage": stage,
        "chunk_ids": chunks.chunk_id.tolist(),
        "coverage": measures["evidence_coverage_at_k"],
        "complete": measures["all_evidence_at_k"],
        "groups": measures["evidence_groups"],
    }


def _restore(collection, entries):
    """로그에 기록된 순위대로 원본 청크를 복원한다."""
    ids = [row["chunk_id"] for row in entries]
    if not ids:
        return pd.DataFrame(columns=["chunk_id"])
    result = collection.get(ids=ids, include=["metadatas"])
    mapping = dict(zip(result["ids"], result["metadatas"], strict=True))
    return pd.DataFrame(
        [
            {**mapping[key], "chunk_id": key, "rank": i}
            for i, key in enumerate(ids, start=1)
        ]
    )


def _replay(question, documents, events, retrieval, collection, model):
    """C의 첫 검색 계획을 사용해 D의 검색·유형 보강·리랭킹을 다시 수행한다."""
    detail = next((e for e in events if e["event"] == "multi_query_details"), None)
    if detail is None:
        return {"status": "no_search"}
    typed = next(e for e in events if e["event"] == "type_aware_rrf_completed")
    ranking = next(e for e in events if e["event"] == "reranking_completed")
    searches = detail["searches"]
    scope = detail["document_ids"]
    query = next(e["query"] for e in events if e["event"] == "agent_search_started")
    c_rrf = detail["fused"]
    c_pool = c_rrf + [h for h in typed["trace"] if h["action"] == "added"]
    c_final = [c_pool[n - 1] for n in ranking["number_order"]]
    c = [
        _rows(question, documents, stage, _restore(collection, entries))
        for stage, entries in (
            ("rrf", c_rrf),
            ("augmented", c_pool),
            ("reranked", c_final),
        )
    ]
    import psutil

    started = perf_counter()
    rrf, replayed = rank_guided_queries(
        query,
        searches,
        config=replace(retrieval, top_k=CANDIDATE_K),
        collection=collection,
        client=None,
    )
    dense_seconds = perf_counter() - started
    types = [kind for kind in typed["enabled_types"] if kind in typed["detected_types"]]
    hits = {}
    if types:
        vector = embed_texts([query], client=None, model=retrieval.embedding_model)[0]
        hits = {
            kind: search_type_first(collection, vector, kind, scope) for kind in types
        }
    pool, _ = extend_pool(rrf.to_dict(orient="records"), hits)
    candidates = pd.DataFrame(pool, columns=rrf.columns)
    final = rerank_chunks(query, candidates, model=model)
    d = [
        _rows(question, documents, stage, chunks)
        for stage, chunks in (
            ("rrf", rrf),
            ("augmented", candidates),
            ("reranked", final),
        )
    ]
    before = []
    for original, replay in zip(searches, replayed, strict=True):
        before.append(
            {
                "query": original["query"],
                "document_ids": original["document_ids"],
                "target_groups": original["target_groups"],
                "contains": original["contains"],
                "C": _rows(
                    question,
                    documents,
                    "dense",
                    _restore(collection, original["results"]),
                ),
                "D": _rows(
                    question,
                    documents,
                    "dense",
                    _restore(collection, replay["results"]),
                ),
            }
        )
    return {
        "status": "completed",
        "scope": scope,
        "searches": before,
        "C": c,
        "D": d,
        "dense_seconds": dense_seconds,
        "types": types,
        "rss_bytes": psutil.Process().memory_info().rss,
    }


def compare_embeddings(config, rag, reference: Path, directory: Path):
    """실험 C의 검색 계획을 재사용한다. 실제 D의 자유 검색 결과는 별도로 보존한다."""
    from dotenv import load_dotenv
    from openai import OpenAI

    from src.common.model import create_model

    c_ids = load_json(reference)
    d_ids = load_json(directory / "comparison.json")
    collection = open_collection(rag.retrieval)
    pairs = []
    for name in ("independent", "dialogues"):
        c = config.output_directory / c_ids[name]["experiment_id"]
        d = config.output_directory / d_ids[name]["experiment_id"]
        c_manifest, questions, runs, docs = load_snapshot(c)
        d_manifest = load_json(d / "manifest.json")
        for key in (
            "dataset_sha256",
            "corpus_sha256",
            "decision_version",
            "max_search_calls",
        ):
            if c_manifest[key] != d_manifest[key]:
                raise ValueError(f"C·D의 비교 기준이 다릅니다: {key}")
        if (
            c_manifest["index"]["metadata"]["embedding_model"]
            != "text-embedding-3-small"
        ):
            raise ValueError("실험 C의 임베딩 모델을 확인하세요.")
        if (
            c_manifest["index"]["document_counts"]
            != d_manifest["index"]["document_counts"]
        ):
            raise ValueError(
                "문서별 청크 구성이 달라 동일한 순위를 비교할 수 없습니다."
            )
        if (
            c_manifest["settings"]["rag"]["generation"]
            != d_manifest["settings"]["rag"]["generation"]
        ):
            raise ValueError("C·D의 생성 설정이 다릅니다.")
        for key in ("metadata_filter", "context"):
            if c_manifest["settings"]["rag"][key] != d_manifest["settings"]["rag"][key]:
                raise ValueError(f"C·D의 검색 설정이 다릅니다: {key}")
        for key in (
            "top_k",
            "multi_query",
            "guided_search",
            "rerank",
            "rerank_types",
            "distance_metric",
        ):
            if (
                c_manifest["settings"]["rag"]["retrieval"][key]
                != d_manifest["settings"]["rag"]["retrieval"][key]
            ):
                raise ValueError(f"C·D의 검색 설정이 다릅니다: {key}")
        if c_manifest["settings"]["rag"]["generation"]["model"] != "gpt-6.1-terra":
            raise ValueError("실험 C의 생성 모델을 확인하세요.")
        if d_manifest["index"]["metadata"] != collection.metadata:
            raise ValueError("실험 D 당시의 DB와 현재 DB가 다릅니다.")
        pairs.append((name, questions, runs, docs))
    load_dotenv(config.project_root / ".env", override=False)
    path = directory / "fixed_search.json"
    rows = []
    with OpenAI(timeout=60.0, max_retries=2) as client:
        model = create_model(rag.generation.model, client=client)
        for name, questions, runs, documents in pairs:
            for question in questions.to_dict(orient="records"):
                qid = question["question_id"]
                run = runs.loc[runs.question_id.eq(qid)].iloc[0]
                events = run.events
                end = next(
                    (
                        i
                        for i, e in enumerate(events)
                        if e["event"] == "agent_search_completed"
                    ),
                    len(events),
                )
                row = _replay(
                    question, documents, events[:end], rag.retrieval, collection, model
                )
                rows.append({"set": name, "question_id": qid, **row})
                save_json(path, rows)
    return rows
