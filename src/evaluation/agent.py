"""독립 질문과 연속 대화로 에이전트를 평가한다."""

from pathlib import Path

import pandas as pd

from src.rag.config import load_config as load_rag_config

from .config import EvaluationConfig
from .dataset import _check_source, load_questions, validate_questions
from .execution import inspect_index, load_corpus
from .pipeline import run_prepared_experiment
from .results import fingerprint, load_json, save_json, update_manifest


def load_dialogues(
    path: Path, documents: list[dict]
) -> tuple[pd.DataFrame, dict, list]:
    """시나리오별 질문 순서를 보존하고 정답 근거와 기대 문서 범위를 확인한다."""
    scenarios = load_json(path)
    corpus = {doc["document_id"]: doc for doc in documents}
    questions, threads = [], {}
    for scenario in scenarios:
        sid = scenario["scenario_id"]
        if not sid or sid in threads.values() or not scenario["turns"]:
            raise ValueError(f"잘못된 시나리오 ID 또는 빈 대화: {sid}")
        for turn in scenario["turns"]:
            item = turn.copy()
            expected = item.pop("expected_document_ids")
            scope = item.pop("expected_scope")
            if scope not in {
                "new",
                "inherit",
                "expand",
                "narrow",
                "all",
                "reuse",
                "source",
                "clarify",
            }:
                raise ValueError(f"{sid}: 알 수 없는 범위 {scope}")
            if expected is not None and not set(expected) <= corpus.keys():
                raise ValueError(f"{sid}: 존재하지 않는 문서 ID")
            if (expected is None) != (scope == "all") or (
                scope != "source" and (expected == []) != (scope == "clarify")
            ):
                raise ValueError(f"{sid}: 기대 문서 범위가 잘못되었습니다.")
            threads[item["question_id"]] = sid
            questions.append(item)
    questions = validate_questions(questions)
    for item in questions:
        for group in item["evidence_groups"]:
            for ref in group["alternatives"]:
                _check_source(
                    ref, corpus[ref["document_id"]], question_id=item["question_id"]
                )
    return pd.DataFrame(questions), threads, scenarios


def run_agent_experiment(
    config: EvaluationConfig, *, dialogue_path: Path | None = None, progress=None
) -> Path:
    """문항별 또는 시나리오별 새 스레드로 실행하고 결과와 평가 기준을 저장한다."""
    rag = load_rag_config(config.rag_config_path, project_root=config.project_root)
    documents = load_corpus(config.documents_directory)
    index = inspect_index(rag, documents)
    if dialogue_path is None:
        questions = load_questions(
            config.questions_path, documents_directory=config.documents_directory
        )
        threads = {qid: qid for qid in questions["question_id"]}
    else:
        questions, threads, scenarios = load_dialogues(dialogue_path, documents)
    directory = run_prepared_experiment(
        config,
        rag,
        questions,
        documents,
        index,
        progress=progress,
        agent_scenarios=threads,
    )
    if dialogue_path is not None:
        save_json(directory / "dialogues.json", scenarios)
        update_manifest(directory, dialogues_sha256=fingerprint(scenarios))
    return directory
