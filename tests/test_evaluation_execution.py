"""평가 실행의 스냅샷·실패 격리·실제 컨텍스트 보관을 검사한다."""

import json
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pandas as pd
import pytest

from src.agent.state import AgentResult
from src.common.logging_utils import capture_events, log_event, log_run
from src.evaluation import execution, pipeline
from src.evaluation.config import EvaluationConfig
from src.evaluation.results import fingerprint, load_answers, load_json
from src.rag.schemas import RagContext, RagResult

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config(tmp_path):
    for relative in (
        "configs/evaluation_rag.yaml",
        "tests/fixtures/evaluation/questions.json",
        "data/synthetic_examples/parsed/F000.json",
        "data/synthetic_examples/parsed/F001.json",
    ):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    return EvaluationConfig(
        tmp_path,
        tmp_path / "tests/fixtures/evaluation/questions.json",
        tmp_path / "data/synthetic_examples/parsed",
        tmp_path / "configs/evaluation_rag.yaml",
        tmp_path / "artifacts/experiments",
    )


@pytest.fixture
def fake_rag(monkeypatch):
    trace = {}
    closed = []

    @contextmanager
    def open_chain(config, *, capture):
        trace["capture"] = capture
        try:
            yield object()
        finally:
            closed.append(True)

    def run(question, chain):
        with log_run("src.rag.pipeline", "rag_run", question=question):
            if "오류" in question:
                raise ValueError("합성 검색 실패")
            if "중단" in question:
                raise KeyboardInterrupt
            capture = trace["capture"]
            capture["chunks"] = pd.DataFrame(
                [
                    {
                        "chunk_id": "abc123",
                        "content": "근거",
                        "embedding_text": "검색 근거",
                        "rank": 1,
                        "distance": 0.1,
                        "document_id": "F000",
                        "block_id": "text-001",
                        "type": "text",
                    }
                ]
            )
            capture["context"] = RagContext(
                [
                    {"type": "text", "text": "[C1] 근거"},
                    {"type": "image", "base64": "AA==", "mime_type": "image/png"},
                ],
                [],
            )
            log_event(
                "src.rag.generation",
                "token_usage",
                usage={"input_tokens": 10, "output_tokens": 3, "total_tokens": 13},
            )
            return RagResult("답변 [C1]", [])

    monkeypatch.setattr(execution, "open_rag_chain", open_chain)
    monkeypatch.setattr(execution, "run_rag", run)
    return trace, closed


def test_cases_keep_partial_failures_usage_and_actual_image_bytes(tmp_path, fake_rag):
    questions = pd.DataFrame(
        [
            {"question_id": f"S{i}", "question": text}
            for i, text in enumerate(["정상", "오류", "다음 정상"])
        ]
    )
    execution.run_cases(questions, None, tmp_path)
    runs = load_answers(tmp_path)
    assert runs["status"].tolist() == ["completed", "error", "completed"]
    assert runs["run_id"].str.len().eq(8).all()
    assert runs.iloc[0]["total_tokens"] == 13
    assert runs.iloc[0]["context"]["content"][1]["base64"] == "AA=="
    assert runs.iloc[0]["retrieved_chunks"][0]["content_chars"] == 2
    assert runs.iloc[1]["retrieved_chunks"] is None
    assert runs.iloc[1]["context"] is None
    report = (tmp_path / "answers" / "answers.md").read_text()
    assert "완료 2건 · 오류 1건" in report
    assert "답변 [C1]" in report
    assert "합성 검색 실패" in report
    assert "answers.json" in report
    assert not (tmp_path / "runs").exists()
    assert "AA==" not in report
    assert fake_rag[1] == [True]


def test_agent_evaluation_keeps_turns_together_and_isolates_failures(
    tmp_path, monkeypatch
):
    questions = pd.DataFrame(
        [{"question_id": qid, "question": qid} for qid in ("A1", "A2", "A3", "B1")]
    )
    monkeypatch.setattr(execution, "open_agent", lambda *a, **kw: nullcontext(object()))

    def run(question, agent, *, thread_id, capture):
        with log_run("src.agent.pipeline", "agent_run", thread_id=thread_id) as run_id:
            if question == "A2":
                raise RuntimeError("검색 실패")
            capture.update(context=RagContext([], []), round_chunks=[], searches=[])
            return AgentResult(
                "어느 사업인가요?", [], "clarify", [], [], thread_id, run_id
            )

    monkeypatch.setattr(execution, "run_agent", run)
    execution.run_cases(
        questions,
        None,
        tmp_path,
        agent_scenarios={"A1": "A", "A2": "A", "A3": "A", "B1": "B"},
    )
    runs = load_answers(tmp_path)
    assert runs.status.tolist() == ["completed", "error", "skipped", "completed"]
    assert runs.loc[:2, "thread_id"].nunique() == 1
    assert runs.thread_id.nunique() == 2
    assert runs.loc[1, "prior_turns"] == [
        {"question": "A1", "answer": "어느 사업인가요?"}
    ]
    assert runs.loc[3, "prior_turns"] == []
    assert runs.loc[0, "retrieved_chunks"] == []


def test_interrupt_saves_current_case_and_closes_chain(tmp_path, fake_rag):
    questions = pd.DataFrame(
        [
            {"question_id": "S1", "question": "중단"},
            {"question_id": "S2", "question": "다음"},
        ]
    )
    with pytest.raises(KeyboardInterrupt):
        execution.run_cases(questions, None, tmp_path)
    assert load_answers(tmp_path)["status"].tolist() == ["interrupted"]
    report = (tmp_path / "answers" / "answers.md").read_text()
    assert "중단 1건 · 미실행 1건" in report
    assert "| [S2](#s2) | 미실행 |" in report
    assert fake_rag[1] == [True]


def test_experiments_keep_independent_snapshots(config, monkeypatch, fake_rag):
    monkeypatch.setattr(
        pipeline, "inspect_index", Mock(return_value={"chunk_count": 2})
    )
    first = pipeline.run_experiment(config)
    original = (first / "questions.json").read_bytes()
    second = pipeline.run_experiment(config)
    assert first != second
    assert (first / "questions.json").read_bytes() == original
    manifest = load_json(first / "manifest.json")
    assert manifest["status"] == "completed"
    created_at = datetime.fromisoformat(manifest["created_at"])
    assert created_at.isoformat().endswith("+09:00")
    assert first.name.startswith(created_at.strftime("%y%m%d_%H%M_"))
    assert manifest["question_count"] == 10
    assert manifest["settings"]["rag"]["project_root"] == "."
    assert load_json(first / "documents/F000.json")["metadata"]["organization"] == [
        "가상도서관"
    ]
    report = (first / "answers/answers.md").read_text()
    assert "[S004](#s004)" in report
    assert "## S004" in report
    assert "블록 · 일정표 | `schedule-001` | 사업 추진 일정" in report
    assert "미검색 | 미전달" in report
    assert "&#124; 개발 &#124;" in report
    assert "문서 메타데이터 | `F001` | budget" in report
    assert "대안 1/2" in report
    assert "<details>" not in report
    assert len(load_answers(first)) == 10
    assert all(
        not row["question"].startswith("개인정보 암호화")
        for row in load_answers(first).to_dict(orient="records")
    )


def test_index_checks_corpus_and_hash_before_api(config, monkeypatch):
    documents = execution.load_corpus(config.documents_directory)
    rows = [
        {
            "document_id": doc["document_id"],
            "parsed_document_sha256": fingerprint(doc),
        }
        for doc in documents
    ]
    collection = SimpleNamespace(
        metadata={},
        configuration={},
        count=Mock(return_value=len(rows)),
        get=Mock(
            side_effect=lambda *, include, limit, offset: {
                "metadatas": rows[offset : offset + limit]
            },
        ),
    )
    monkeypatch.setattr(execution, "_INDEX_PAGE_SIZE", 1)
    monkeypatch.setattr(execution, "open_collection", lambda config: collection)
    assert (
        execution.inspect_index(SimpleNamespace(retrieval=None), documents)[
            "chunk_count"
        ]
        == 2
    )
    assert [call.kwargs["offset"] for call in collection.get.call_args_list] == [0, 1]
    rows[-1]["parsed_document_sha256"] = "stale"
    with pytest.raises(ValueError, match="원본 내용"):
        execution.inspect_index(SimpleNamespace(retrieval=None), documents)


def test_collector_restores_handlers_and_does_not_duplicate_events():
    import logging

    logger = logging.getLogger("src")
    original = list(logger.handlers)
    for _ in range(2):
        with capture_events() as events:
            log_event("src.evaluation.execution", "test_event")
        assert sum(e["event"] == "test_event" for e in events) == 1
        assert logger.handlers == original


def test_saved_experiment_can_be_scored_without_rag(config, monkeypatch, fake_rag):
    monkeypatch.setattr(
        pipeline, "inspect_index", Mock(return_value={"chunk_count": 2})
    )
    directory = pipeline.run_experiment(config)
    monkeypatch.setattr(
        execution,
        "open_rag_chain",
        Mock(side_effect=AssertionError("검색 채점 중 RAG 실행")),
    )
    monkeypatch.setattr(pipeline, "OpenAI", MagicMock())
    monkeypatch.setattr(pipeline, "judge_answer", Mock())
    first = pipeline.evaluate_experiment(directory)
    second = pipeline.evaluate_experiment(directory)
    assert first != second
    records = load_json(first / "evaluations.json")
    assert len(records) == 10
    assert len({record["question_id"] for record in records}) == 10
    assert all(len(record["retrieval"]) == 3 for record in records)
    assert (
        next(row for row in records if row["question_id"] == "S009")["retrieval"][0][
            "hit_at_k"
        ]
        is None
    )
    with pytest.raises(ValueError, match="검색 개수"):
        pipeline.evaluate_experiment(directory, ks=(6,))
    path = directory / "questions.json"
    changed = load_json(path)
    changed[0]["question"] = "바뀐 질문"
    path.write_text(json.dumps(changed, ensure_ascii=False))
    with pytest.raises(ValueError, match="질문 스냅샷"):
        pipeline.evaluate_experiment(directory)


def test_experiment_query_and_retrieval_comparison(config, monkeypatch, fake_rag):
    from src.evaluation.analysis import (
        compare_retrieval,
        inspect_case,
        list_evaluations,
        list_experiments,
    )

    monkeypatch.setattr(
        pipeline, "inspect_index", Mock(return_value={"chunk_count": 2})
    )
    directory = pipeline.run_experiment(config)
    monkeypatch.setattr(pipeline, "OpenAI", MagicMock())
    monkeypatch.setattr(pipeline, "judge_answer", Mock())
    evaluation = pipeline.evaluate_experiment(directory)
    experiments = list_experiments(config.output_directory)
    assert experiments.iloc[0]["experiment_id"] == directory.name
    assert experiments.iloc[0]["total_tokens"] > 0
    assert list_evaluations(directory).iloc[0]["evaluation_id"] == evaluation.name
    assert (
        inspect_case(directory, "S001")["run"]["retrieved_chunks"][0]["chunk_id"]
        == "abc123"
    )
    compared = compare_retrieval([evaluation])
    assert compared["k"].tolist() == [1, 3, 5]
    assert (
        compared.iloc[-1]["retrieval_samples"] == 6
    )  # 근거 없는 질문·메타데이터 전용·검색 실패는 제외한다.
