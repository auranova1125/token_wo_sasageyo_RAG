"""고정된 검색 결과에서 k별 컨텍스트와 답변 품질을 비교한다."""

from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pandas as pd
import tiktoken
from openai import OpenAI

from src.common.logging_utils import KST, capture_events, log_run
from src.rag.config import load_config
from src.rag.generation import PROMPT_VERSION, SYSTEM_PROMPT
from src.rag.pipeline import build_ranked_context
from src.rag.search.retrieval import open_collection, retrieve_chunks

from .execution import inspect_index
from .pipeline import run_prepared_experiment
from .results import fingerprint, load_json, load_snapshot, save_json
from .retrieval import evaluate_retrieval


def _experiment_config(config, manifest):
    """k 비교는 기준 실험의 DB와 단일 검색을 사용한다."""
    rag = load_config(config.rag_config_path, project_root=config.project_root)
    settings = manifest["settings"]["rag"]["retrieval"]
    retrieval = replace(
        rag.retrieval,
        persist_directory=config.project_root / settings["persist_directory"],
        multi_query=False,
        guided_search=False,
        rerank=False,
        rerank_types=(),
    )
    return replace(rag, retrieval=retrieval, metadata_filter=None)


def search_topk(config, baseline: Path, *, ks: tuple[int, ...], progress=None) -> Path:
    """한 번의 최대 k 검색을 저장하고 각 k에서 실제 모델에 전달할 자료를 구성한다."""
    manifest, questions, runs, documents = load_snapshot(baseline)
    rag = _experiment_config(config, manifest)
    settings = manifest["settings"]["rag"]
    if (
        tuple(settings["context"]["metadata_fields"]) != rag.context.metadata_fields
        or settings["retrieval"]["embedding_model"] != rag.retrieval.embedding_model
        or settings["retrieval"]["collection_name"] != rag.retrieval.collection_name
        or settings["retrieval"]["distance_metric"] != rag.retrieval.distance_metric
        or settings["generation"]["model"] != rag.generation.model
        or fingerprint(load_json(config.questions_path)) != manifest["dataset_sha256"]
    ):
        raise ValueError("베이스라인의 질문 또는 RAG 설정과 다릅니다.")
    if not ks or any(type(k) is not int or k < 1 for k in ks):
        raise ValueError("k는 양의 정수여야 합니다.")
    ks = tuple(sorted(set(ks)))
    if settings["retrieval"]["top_k"] not in ks:
        raise ValueError("기준 k를 포함해주세요.")
    index = inspect_index(rag, documents.reset_index().to_dict(orient="records"))
    if index["document_counts"] != manifest["index"]["document_counts"]:
        raise ValueError("베이스라인과 인덱스의 문서별 청크 수가 다릅니다.")
    retrieval = replace(rag.retrieval, top_k=ks[-1])
    collection = open_collection(retrieval)
    encoding = tiktoken.encoding_for_model(rag.retrieval.embedding_model)
    directory = (
        config.output_directory
        / "topk"
        / (datetime.now(KST).strftime("%y%m%d_%H%M") + "_" + uuid4().hex[:8])
    )
    directory.mkdir(parents=True, exist_ok=False)
    save_json(
        directory / "manifest.json",
        {
            "baseline_id": manifest["experiment_id"],
            "dataset_sha256": manifest["dataset_sha256"],
            "corpus_sha256": manifest["corpus_sha256"],
            "ks": ks,
            "index": index,
            "text_encoding": encoding.name,
            "settings": settings,
        },
    )
    baseline_runs = runs.set_index("question_id")
    records = []
    with OpenAI(timeout=60.0, max_retries=2) as client:
        for question in questions.to_dict(orient="records"):
            qid = question["question_id"]
            with (
                capture_events("src") as events,
                log_run("src.evaluation.topk", "topk_search", question_id=qid),
            ):
                chunks = retrieve_chunks(
                    question["question"],
                    config=retrieval,
                    collection=collection,
                    client=client,
                )
            original = baseline_runs.loc[qid, "retrieved_chunks"]
            prefix = chunks.loc[chunks["rank"].le(settings["retrieval"]["top_k"])]
            same_prefix = prefix["chunk_id"].tolist() == [
                row["chunk_id"] for row in original
            ]
            records.append(
                {
                    "question_id": qid,
                    "question": question["question"],
                    "baseline_prefix_match": same_prefix,
                    "retrieved_chunks": chunks.to_dict(orient="records"),
                    "events": events,
                }
            )
            save_json(directory / "search.json", records)
            if progress is not None:
                progress(qid, len(chunks))

    results = compare_contexts(questions, documents, records, rag, baseline, ks=ks)
    save_json(directory / "contexts.json", results)
    return directory


def compare_contexts(
    questions: pd.DataFrame,
    documents: pd.DataFrame,
    records: list[dict],
    rag,
    baseline: Path,
    *,
    ks: tuple[int, ...],
) -> list[dict]:
    """검색 순위를 잘라 각 k에 맞게 출처와 인용 번호를 다시 구성한다."""
    context_config = replace(rag.context, image_directory=Path("images"))
    encoding = tiktoken.encoding_for_model(rag.retrieval.embedding_model)
    results = []
    for k in ks:
        inputs = []
        for record in records:
            selected = [row for row in record["retrieved_chunks"] if row["rank"] <= k]
            context = build_ranked_context(
                pd.DataFrame(selected),
                context_config,
                project_root=baseline,
            )
            inputs.append(
                {
                    "question_id": record["question_id"],
                    "retrieved_chunks": selected,
                    "context": asdict(context),
                    "status": "completed",
                }
            )
        metrics = evaluate_retrieval(
            questions, pd.DataFrame(inputs), documents, ks=(k,)
        )
        for row, run in zip(metrics, inputs, strict=True):
            content = run["context"]["content"]
            row["k"] = k
            row["context_text_tokens"] = sum(
                len(encoding.encode(item["text"], disallowed_special=()))
                for item in content
                if item["type"] == "text"
            )
            row["image_count"] = sum(item["type"] == "image" for item in content)
            results.append(row)
    return results


def run_topk_candidate(
    config, baseline: Path, search: Path, *, k: int, progress=None
) -> Path:
    """고정한 검색 결과의 상위 k개로 답변을 만들고 표준 실험 형식으로 저장한다."""
    manifest, questions, _, documents = load_snapshot(baseline)
    scan = load_json(search / "manifest.json")
    if (
        scan["baseline_id"] != manifest["experiment_id"]
        or scan["dataset_sha256"] != manifest["dataset_sha256"]
        or scan["corpus_sha256"] != manifest["corpus_sha256"]
        or k not in scan["ks"]
    ):
        raise ValueError("기준 실험 또는 검색 조건이 다릅니다.")
    rag = _experiment_config(config, manifest)
    if (
        manifest["prompt_version"] != PROMPT_VERSION
        or manifest["system_prompt"] != SYSTEM_PROMPT
        or manifest["settings"]["rag"]["generation"]["model"] != rag.generation.model
        or manifest["settings"]["rag"]["context"]["metadata_fields"]
        != list(rag.context.metadata_fields)
    ):
        raise ValueError("기준 실험과 답변 설정이 다릅니다.")
    records = load_json(search / "search.json")
    if [(row["question_id"], row["question"]) for row in records] != list(
        questions[["question_id", "question"]].itertuples(index=False, name=None)
    ):
        raise ValueError("질문과 검색 기록이 일치하지 않습니다.")
    ranked = {
        row["question"]: pd.DataFrame(
            [chunk for chunk in row["retrieved_chunks"] if chunk["rank"] <= k]
        )
        for row in records
    }
    if len(ranked) != len(records):
        raise ValueError("질문 내용이 중복되어 검색 기록을 구분할 수 없습니다.")
    rag = replace(rag, retrieval=replace(rag.retrieval, top_k=k))
    return run_prepared_experiment(
        config,
        rag,
        questions,
        documents.reset_index().to_dict(orient="records"),
        scan["index"],
        retriever=ranked.__getitem__,
        search_directory=search,
        baseline=manifest,
        progress=progress,
    )
