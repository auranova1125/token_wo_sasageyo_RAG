import json
import logging
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock, call

import pandas as pd
import pytest
from IPython.display import Markdown

from src.common.logging_utils import (
    configure_logging,
    format_run_summary,
    log_event,
    log_run,
    read_logs,
)
from src.rag.schemas import RagResult

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def rag_logger():
    logger = logging.getLogger("src.rag")
    handlers, level = logger.handlers[:], logger.level
    for handler in handlers:
        logger.removeHandler(handler)
    try:
        yield
    finally:
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
            handler.close()
        for handler in handlers:
            logger.addHandler(handler)
        logger.setLevel(level)


@pytest.mark.parametrize("fails", [False, True])
def test_notebook_runs_modules_and_inspects_logs_without_repeating_requests(
    tmp_path, monkeypatch, fails, rag_logger
):
    notebook = json.loads((PROJECT_ROOT / "notebooks/baseline/rag.ipynb").read_text())
    (tmp_path / "src/rag").mkdir(parents=True)
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs/rag.yaml").write_text(
        (PROJECT_ROOT / "configs/rag.yaml").read_text(), encoding="utf-8"
    )
    questions_path = tmp_path / "data/questions.json"
    questions_path.parent.mkdir(parents=True)
    questions = [f"파일에서 불러온 질문 {index}" for index in range(9)]
    questions_path.write_text(
        json.dumps(questions, ensure_ascii=False), encoding="utf-8"
    )
    notebook_directory = tmp_path / "notebooks/baseline"
    notebook_directory.mkdir(parents=True)
    monkeypatch.chdir(notebook_directory)
    monkeypatch.syspath_prepend(str(tmp_path))
    display = Mock()
    monkeypatch.setattr("IPython.display.display", display)
    monkeypatch.setattr("builtins.input", Mock(return_value="종료"))
    chain = object()
    builder = Mock(side_effect=lambda config: nullcontext(chain))
    monkeypatch.setattr("src.rag.pipeline.open_rag_chain", builder)
    source = {
        "citation_id": "C1",
        "evidence_type": "content",
        "document_id": "F001",
        "file_name": "예시.hwp",
        "source_path": "data/raw/documents/예시.hwp",
        "block_id": "schedule-001",
    }
    expected = RagResult("M+3에는 개발을 수행합니다. [C1]", [source])
    failure = RuntimeError("테스트 실패")

    def run_question(question, prepared_chain):
        assert prepared_chain is chain
        log_event(
            "src.rag.retrieval",
            "retrieval_hit",
            rank=1,
            distance=0.1,
            document_id="F001",
            block_id="schedule-001",
            chunk_id="chunk-001",
            type="schedule",
        )
        log_event(
            "src.rag.context",
            "context_built",
            text_blocks=[{"type": "text", "text": "[C1] 개발: M+2~M+3"}],
            image_paths=[],
            sources=[source],
        )
        if fails:
            log_event("src.rag.generation", "generation_failed", reason="테스트 실패")
            raise failure
        log_event(
            "src.rag.generation",
            "generation_completed",
            answer=expected.answer,
            model_used=True,
        )
        return expected

    runner = Mock(side_effect=run_question)
    monkeypatch.setattr("src.rag.pipeline.run_rag", runner)
    namespace = {"result": RagResult("이전 질문의 답변", [])}
    failure_count = 0
    for cell in notebook["cells"]:
        if cell["cell_type"] != "code":
            continue
        code = compile("".join(cell["source"]), f"rag.ipynb:{cell['id']}", "exec")
        try:
            exec(code, namespace)  # noqa: S102 - 저장소의 노트북 셀을 모의 API로 검증한다.
        except RuntimeError as error:
            if not fails or error is not failure:
                raise
            failure_count += 1

    builder.assert_called_once()
    assert failure_count == int(fails)
    runner.assert_called_once_with(namespace["question"], chain)
    assert namespace["questions"] == questions
    assert namespace["question"] == questions[namespace["question_index"]]
    assert namespace["project_root"] == tmp_path
    assert namespace["result"] is (None if fails else expected)
    assert namespace["retrieval_hits"]["rank"].tolist() == [1]
    assert not namespace["context_events"].empty
    assert display.call_count >= 4
    assert namespace["log_path"].is_file()


@pytest.fixture
def chat_environment(tmp_path, rag_logger):
    notebook = json.loads((PROJECT_ROOT / "notebooks/baseline/rag.ipynb").read_text())
    cell = next(
        cell
        for cell in notebook["cells"]
        if "interactive" in cell.get("metadata", {}).get("tags", [])
    )
    code = compile("".join(cell["source"]), "rag.ipynb:interactive", "exec")
    log_path = tmp_path / "rag.jsonl"
    configure_logging(log_path, logger_name="src.rag")
    namespace = {
        "pd": pd,
        "logging": logging,
        "Markdown": Markdown,
        "display": Mock(),
        "log_event": log_event,
        "read_logs": read_logs,
        "format_run_summary": format_run_summary,
        "perf_counter": perf_counter,
        "log_path": log_path,
        "chain": object(),
        "run_rag": Mock(),
        "result": RagResult("이전 질문의 답변", []),
    }
    return code, namespace


@pytest.mark.parametrize("missing_usage", [False, True])
def test_chat_displays_run_token_total_with_elapsed_time(
    chat_environment, monkeypatch, capsys, missing_usage
):
    code, namespace = chat_environment
    monkeypatch.setattr("builtins.input", Mock(side_effect=["질문", "종료"]))

    def run_question(question, chain):
        with log_run("src.rag.pipeline", "rag_run", question=question):
            log_event(
                "src.rag.retrieval",
                "token_usage",
                usage={
                    "input_tokens": 1234,
                    "output_tokens": 0,
                    "total_tokens": 1234,
                },
            )
            if missing_usage:
                log_event("src.rag.generation", "token_usage", usage=None)
        return RagResult("답변", [])

    namespace["run_rag"].side_effect = run_question
    exec(code, namespace)  # noqa: S102 - 저장소의 질답 셀을 모의 API로 검증한다.
    output = capsys.readouterr().out
    assert "소요 시간:" in output
    assert "초 | 사용 토큰: 1,234" in output
    assert ("확인된 사용량만" in output) is missing_usage


@pytest.mark.parametrize("recover", [False, True])
def test_chat_continues_after_failure_and_keeps_only_last_question_logs(
    chat_environment, monkeypatch, capsys, recover
):
    code, namespace = chat_environment
    inputs = ["  ", "첫 질문", "실패 질문"]
    if recover:
        inputs.append("마지막 질문")
    inputs.append("QUIT")
    monkeypatch.setattr("builtins.input", Mock(side_effect=inputs))

    def run_question(question, chain):
        assert chain is namespace["chain"]
        log_event("src.rag.generation", "generation_started", question=question)
        if question == "실패 질문":
            raise RuntimeError("테스트 요청 실패")
        log_event("src.rag.generation", "generation_completed", question=question)
        return RagResult(f"{question}의 답변", [])

    namespace["run_rag"].side_effect = run_question
    exec(code, namespace)  # noqa: S102 - 저장소의 질답 셀을 모의 API로 검증한다.

    questions = ["첫 질문", "실패 질문"] + (["마지막 질문"] if recover else [])
    assert namespace["run_rag"].call_args_list == [
        call(question, namespace["chain"]) for question in questions
    ]
    assert namespace["question"] == questions[-1]
    assert namespace["run_logs"]["question"].unique().tolist() == [questions[-1]]
    if recover:
        assert namespace["result"].answer == "마지막 질문의 답변"
    else:
        assert namespace["result"] is None
        assert "generation_started" in namespace["run_logs"]["event"].tolist()
    answers = [
        item.args[0].data
        for item in namespace["display"].call_args_list
        if isinstance(item.args[0], Markdown)
    ]
    assert answers == ["첫 질문의 답변"] + (["마지막 질문의 답변"] if recover else [])
    output = capsys.readouterr().out
    assert "질문 처리에 실패했습니다: 테스트 요청 실패" in output
    assert "종료합니다." in output


@pytest.mark.parametrize("ending", ["종료", EOFError, KeyboardInterrupt])
def test_chat_can_exit_without_question(chat_environment, monkeypatch, capsys, ending):
    code, namespace = chat_environment
    monkeypatch.setattr("builtins.input", Mock(side_effect=[ending]))
    exec(code, namespace)  # noqa: S102 - 저장소의 질답 셀을 모의 API로 검증한다.
    namespace["run_rag"].assert_not_called()
    assert namespace["result"] is None
    assert namespace["question"] is None
    assert namespace["run_logs"].empty
    assert "event" in namespace["run_logs"].columns
    assert "종료합니다." in capsys.readouterr().out


def test_chat_can_interrupt_processing(chat_environment, monkeypatch, capsys):
    code, namespace = chat_environment
    input_question = Mock(side_effect=["중단할 질문"])
    monkeypatch.setattr("builtins.input", input_question)
    namespace["run_rag"].side_effect = KeyboardInterrupt
    exec(code, namespace)  # noqa: S102 - 저장소의 질답 셀을 모의 API로 검증한다.
    input_question.assert_called_once()
    assert namespace["result"] is None
    assert namespace["run_logs"].empty
    assert "종료합니다." in capsys.readouterr().out


def test_notebook_selects_saved_cli_run_without_api_calls(tmp_path, rag_logger):
    path = tmp_path / "rag.jsonl"
    configure_logging(path, logger_name="src.rag")
    with log_run("src.rag.pipeline", "rag_run", question="CLI 질문") as run_id:
        log_event("src.rag.retrieval", "retrieval_hit", rank=1, distance=0.1)
        log_event("src.rag.pipeline", "rag_answer", answer="저장된 답변", sources=[])
    with log_run("src.rag.pipeline", "rag_run", question="다음 질문"):
        log_event("src.rag.pipeline", "rag_answer", answer="다른 답변", sources=[])

    notebook = json.loads((PROJECT_ROOT / "notebooks/baseline/rag.ipynb").read_text())
    cell = next(
        c for c in notebook["cells"] if "run-history" in c["metadata"].get("tags", [])
    )
    code = "".join(cell["source"]).replace(
        "selected_run_id = None", f"selected_run_id = {run_id!r}"
    )
    namespace = {
        "pd": pd,
        "read_logs": read_logs,
        "log_path": path,
        "display": Mock(),
        "RagResult": RagResult,
        "run_rag": Mock(side_effect=AssertionError("조회 중 API 호출")),
    }
    exec(compile(code, "rag.ipynb:run-history", "exec"), namespace)  # noqa: S102
    assert namespace["question"] == "CLI 질문"
    assert namespace["result"].answer == "저장된 답변"
    assert namespace["run_logs"]["run_id"].eq(run_id).all()
    namespace["run_rag"].assert_not_called()


def test_notebook_reinitialization_closes_previous_connection():
    notebook = json.loads((PROJECT_ROOT / "notebooks/baseline/rag.ipynb").read_text())
    cell = next(
        c
        for c in notebook["cells"]
        if "rag_resources.enter_context" in "".join(c["source"])
    )
    events = []

    @contextmanager
    def open_chain(config):
        events.append("open")
        try:
            yield object()
        finally:
            events.append("close")

    config = Mock()
    namespace = {
        "ExitStack": ExitStack,
        "pd": pd,
        "display": Mock(),
        "config_path": Path("configs/rag.yaml"),
        "project_root": PROJECT_ROOT,
        "load_config": Mock(return_value=config),
        "open_rag_chain": open_chain,
    }
    code = compile("".join(cell["source"]), "rag.ipynb:prepare", "exec")
    exec(code, namespace)  # noqa: S102
    exec(code, namespace)  # noqa: S102
    assert events == ["open", "close", "open"]
    namespace["rag_resources"].close()
    assert events == ["open", "close", "open", "close"]


def test_token_usage_view_keeps_missing_usage_and_sums_only_known_responses(capsys):
    notebook = json.loads((PROJECT_ROOT / "notebooks/baseline/rag.ipynb").read_text())
    cell = next(
        c for c in notebook["cells"] if "token-usage" in c["metadata"].get("tags", [])
    )
    logs = pd.DataFrame(
        [
            {
                "event": "token_usage",
                "api": "embeddings",
                "model": "text-embedding-3-small",
                "usage_source": "api",
                "usage": {"input_tokens": 7, "output_tokens": 0, "total_tokens": 7},
            },
            {
                "event": "token_usage",
                "api": "responses",
                "model": "gpt-6-luna",
                "usage_source": "api",
                "usage": {"input_tokens": 80, "output_tokens": 20, "total_tokens": 100},
            },
            {
                "event": "token_usage",
                "api": "responses",
                "model": "gpt-6-luna",
                "usage_source": "unavailable",
                "usage": None,
            },
        ]
    )
    display = Mock()
    namespace = {"pd": pd, "run_logs": logs, "display": display}
    exec(compile("".join(cell["source"]), "rag.ipynb:token-usage", "exec"), namespace)  # noqa: S102
    table = display.call_args_list[0].args[0]
    assert (
        table.loc[table["usage_source"].eq("unavailable"), "total_tokens"].isna().all()
    )
    totals = display.call_args_list[1].args[0]
    assert totals.loc[("responses", "gpt-6-luna"), "total_tokens"] == 100
    assert totals.loc[("embeddings", "text-embedding-3-small"), "total_tokens"] == 7
    assert "사용량이 없는 응답" in capsys.readouterr().out
