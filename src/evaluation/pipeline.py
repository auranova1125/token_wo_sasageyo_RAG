"""실험 실행과 저장 결과의 채점을 별도 진입점으로 연결한다."""

from contextlib import ExitStack
from pathlib import Path

import pandas as pd
from openai import OpenAI

from src.common.logging_utils import log_event
from src.rag.config import load_config as load_rag_config

from .answer import judge_answer
from .config import EvaluationConfig
from .dataset import load_questions
from .execution import inspect_index, load_corpus, run_cases
from .prompts import JUDGE_PROMPT_VERSION, JUDGE_SYSTEM_PROMPT, load_rubric
from .reports import write_evaluation_report
from .results import (
    create_evaluation,
    create_experiment,
    fingerprint,
    frame_records,
    load_answers,
    load_json,
    load_snapshot,
    save_json,
    update_manifest,
)
from .retrieval import evaluate_retrieval


def run_experiment(config: EvaluationConfig, *, progress=None) -> Path:
    """질문·원본·DB를 확인한 뒤 RAG 결과를 새 실험 폴더에 저장하고 경로를 반환한다.

    질문별 오류는 계속 처리하며 초기화 실패·중단도 실험 상태에 기록한다.
    """
    questions = load_questions(
        config.questions_path, documents_directory=config.documents_directory
    )
    rag_config = load_rag_config(
        config.rag_config_path, project_root=config.project_root
    )
    documents = load_corpus(config.documents_directory)
    index = inspect_index(rag_config, documents)
    return run_prepared_experiment(
        config,
        rag_config,
        questions,
        documents,
        index,
        progress=progress,
    )


def run_prepared_experiment(
    config,
    rag_config,
    questions,
    documents,
    index,
    *,
    progress=None,
    retriever=None,
    search_directory=None,
    baseline=None,
    agent_scenarios: dict[str, str] | None = None,
) -> Path:
    """검증한 자료로 실험을 저장하고, 지정한 경우 고정 검색 결과를 재사용한다."""
    directory = create_experiment(config, rag_config, questions, documents, index)
    if agent_scenarios is not None:
        from src.agent import decision, generation

        update_manifest(
            directory,
            agent_scenarios=agent_scenarios,
            prompt_version=generation.PROMPT_VERSION,
            system_prompt=generation.SYSTEM_PROMPT,
            decision_version=decision.PROMPT_VERSION,
            plan_prompt=decision.PLAN_PROMPT,
            decision_prompt=decision.DECISION_PROMPT,
            max_search_calls=decision.MAX_SEARCH_CALLS,
        )
    if search_directory is not None:
        update_manifest(
            directory,
            topk_search_id=search_directory.name,
            baseline_id=baseline["experiment_id"],
        )
        if (
            load_json(directory / "manifest.json")["corpus_sha256"]
            != baseline["corpus_sha256"]
        ):
            update_manifest(directory, status="failed")
            raise ValueError("기준 실험과 원본 이미지가 다릅니다.")
    log_event(__name__, "evaluation_experiment_started", experiment_id=directory.name)
    try:
        run_cases(
            questions,
            rag_config,
            directory,
            documents=pd.DataFrame(documents).set_index("document_id"),
            progress=progress,
            retriever=retriever,
            agent_scenarios=agent_scenarios,
        )
    except KeyboardInterrupt:
        update_manifest(directory, status="interrupted")
        raise
    except Exception as error:
        update_manifest(
            directory, status="failed", error=f"{type(error).__name__}: {error}"
        )
        raise
    runs = load_answers(directory)
    update_manifest(
        directory,
        status="completed",
        succeeded=int(runs["status"].eq("completed").sum()),
        failed=int(runs["status"].eq("error").sum()),
    )
    log_event(__name__, "evaluation_experiment_completed", experiment_id=directory.name)
    return directory


def evaluate_experiment(
    experiment_directory: str | Path,
    *,
    ks: tuple[int, ...] | None = None,
    model: str | None = None,
    question_ids=None,
    questions_path: str | Path | None = None,
    progress=None,
) -> Path:
    """저장된 답변을 평가한다. questions_path는 질문 문구가 같은 수정 정답지에만 사용한다.

    수정 정답지는 평가 폴더에 별도로 보관하며 실험의 질문과 답변은 그대로 유지한다.
    """
    experiment_directory = Path(experiment_directory)
    manifest, questions, runs, documents = load_snapshot(experiment_directory)
    if questions_path is not None:
        revised = load_questions(
            questions_path, documents_directory=experiment_directory / "documents"
        )
        originals = questions.set_index("question_id")["question"]
        if (
            not revised.set_index("question_id")["question"]
            .sort_index()
            .equals(originals.sort_index())
        ):
            raise ValueError("재채점에는 같은 질문 ID와 질문 원문이 필요합니다.")
        questions = revised
    dataset = questions.to_dict(orient="records")
    if question_ids is not None:
        unknown = set(question_ids) - set(questions["question_id"])
        if unknown:
            raise ValueError(f"없는 질문 ID: {sorted(unknown)}")
        questions = questions.loc[questions["question_id"].isin(question_ids)]
    if questions.empty:
        raise ValueError("평가할 질문을 하나 이상 선택해주세요.")
    top_k = manifest["settings"]["rag"]["retrieval"]["top_k"]
    if ks is None:
        ks = (1, min(3, top_k), top_k)
    if not ks or any(type(k) is not int or not 1 <= k <= top_k for k in ks):
        raise ValueError("k는 실제 검색 개수 이하의 양의 정수여야 합니다.")
    ks = tuple(sorted(set(ks)))
    model = model or manifest["settings"]["evaluation"].get(
        "judge_model", manifest["settings"]["rag"]["generation"]["model"]
    )
    rubric = load_rubric()
    records = evaluate_retrieval(questions, runs, documents, ks=ks)
    items = questions.to_dict(orient="records")
    answers = {run["question_id"]: run for run in frame_records(runs)}
    for record in records:
        record.update(status="pending", judgment=None, behavior_match=None, error=None)

    directory = create_evaluation(experiment_directory)
    if questions_path is not None:
        save_json(directory / "questions.json", dataset)
    save_json(
        directory / "manifest.json",
        {
            "schema_version": 2,
            "evaluation_id": directory.name,
            "experiment_id": manifest["experiment_id"],
            "source_dataset_sha256": manifest["dataset_sha256"],
            "dataset_sha256": fingerprint(dataset),
            "corpus_sha256": manifest["corpus_sha256"],
            "question_ids": questions["question_id"].tolist(),
            "ks": ks,
            "model": model,
            "prompt_version": JUDGE_PROMPT_VERSION,
            "system_prompt": JUDGE_SYSTEM_PROMPT,
            "rubric": rubric,
            "status": "running",
        },
    )

    def save_progress() -> None:
        save_json(directory / "evaluations.json", records)
        write_evaluation_report(directory, items, answers, records)

    try:
        save_progress()
        with ExitStack() as resources:
            client = None
            for question, record in zip(items, records, strict=True):
                qid = question["question_id"]
                run = answers.get(qid, {})
                if run.get("status") != "completed" or not run.get("answer"):
                    record.update(
                        status="skipped", error="실행 완료된 답변이 없습니다."
                    )
                else:
                    if client is None:
                        client = resources.enter_context(
                            OpenAI(timeout=60.0, max_retries=2)
                        )
                    try:
                        judge_answer(
                            record,
                            question,
                            run,
                            documents,
                            experiment_directory,
                            client=client,
                            model=model,
                            instructions=JUDGE_SYSTEM_PROMPT + "\n" + rubric,
                        )
                    except KeyboardInterrupt:
                        save_progress()
                        raise
                save_progress()
                if progress is not None:
                    progress(qid, record["status"])
    except KeyboardInterrupt:
        update_manifest(directory, status="interrupted")
        raise
    except Exception as error:
        update_manifest(
            directory, status="failed", error=f"{type(error).__name__}: {error}"
        )
        raise
    update_manifest(
        directory,
        status="completed",
        succeeded=sum(record["status"] == "completed" for record in records),
        failed=sum(record["status"] == "error" for record in records),
    )
    return directory
