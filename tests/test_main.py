import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call

import pytest
from prompt_toolkit import PromptSession
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

import main as cli
from src.agent.state import AgentResult
from src.rag.schemas import RagResult


@pytest.fixture
def entrypoint(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "LOG_PATH", tmp_path / "rag.jsonl")
    resources = SimpleNamespace(
        config=object(),
        chain=object(),
        input=Mock(),
        load_dotenv=Mock(),
        configure_logging=Mock(),
        log_event=Mock(),
        run_rag=Mock(return_value=RagResult("테스트 답변", [])),
    )
    resources.load_config = Mock(return_value=resources.config)
    resources.open_rag_chain = Mock(
        side_effect=lambda config: nullcontext(resources.chain)
    )
    resources.session = Mock(prompt=resources.input)
    resources.create_session = Mock(return_value=resources.session)
    monkeypatch.setattr(cli, "PromptSession", resources.create_session)
    for name in (
        "load_dotenv",
        "configure_logging",
        "log_event",
        "load_config",
        "open_rag_chain",
        "run_rag",
    ):
        monkeypatch.setattr(cli, name, getattr(resources, name))
    return resources


def test_cli_displays_current_run_time_and_tokens_without_reusing_old_totals(
    entrypoint, capsys
):
    cli.LOG_PATH.write_text(
        json.dumps({"event": "rag_run_completed", "total_tokens": 999}) + "\n"
    )
    entrypoint.input.side_effect = ["질문", "실패할 질문", "종료"]

    def run_question(question, chain, *, run_id):
        if question == "실패할 질문":
            raise RuntimeError("API 요청 실패")
        with cli.LOG_PATH.open("a") as file:
            file.write(
                json.dumps(
                    {
                        "event": "rag_run_completed",
                        "run_id": run_id,
                        "elapsed_seconds": 2.5,
                        "total_tokens": 1234,
                        "token_usage_complete": True,
                    }
                )
                + "\n"
            )
            file.write(json.dumps({"event": "rag_answer", "run_id": run_id}) + "\n")
            file.write(
                json.dumps(
                    {
                        "event": "agent_run_completed",
                        "run_id": "other",
                        "total_tokens": 9876,
                    }
                )
                + "\n"
            )
        return RagResult("답변", [])

    entrypoint.run_rag.side_effect = run_question
    cli.main()
    output = capsys.readouterr().out
    assert "소요 시간: 2.50초 | 사용 토큰: 1,234" in output
    assert output.count("사용 토큰: 1,234") == 1
    assert "사용 토큰: 확인 불가" in output
    assert "사용 토큰: 999" not in output
    assert "9,876" not in output


def test_questions_reuse_chain_and_print_answer_with_source(entrypoint, capsys):
    entrypoint.input.side_effect = ["  ", " 첫 질문 ", "다음 질문", "QUIT"]
    source = {
        "citation_id": "C1",
        "evidence_type": "image",
        "document_id": "F001",
        "file_name": "예시.hwp",
        "source_path": "data/raw/documents/예시.hwp",
        "block_id": "image-001",
        "position": {"page_start": 2, "page_end": 3, "section": "시스템 구성"},
        "image_path": "data/images/F001/system.png",
    }
    entrypoint.run_rag.return_value = RagResult("확인했습니다. [C1]", [source])

    cli.main()

    entrypoint.load_dotenv.assert_called_once_with(
        cli.PROJECT_ROOT / ".env", override=False
    )
    entrypoint.configure_logging.assert_called_once_with(
        cli.LOG_PATH, logger_name="src.rag"
    )
    entrypoint.load_config.assert_called_once_with(
        cli.CONFIG_PATH, project_root=cli.PROJECT_ROOT
    )
    entrypoint.open_rag_chain.assert_called_once_with(entrypoint.config)
    entrypoint.create_session.assert_called_once_with()
    assert entrypoint.run_rag.call_args_list == [
        call("첫 질문", entrypoint.chain, run_id=ANY),
        call("다음 질문", entrypoint.chain, run_id=ANY),
    ]
    assert len({c.kwargs["run_id"] for c in entrypoint.run_rag.call_args_list}) == 2
    output = capsys.readouterr().out
    for expected in (
        "확인했습니다. [C1]",
        "[C1] 문서 F001",
        source["source_path"],
        "블록: image-001",
        "절: 시스템 구성",
        "파일 2~3페이지",
        source["image_path"],
        "종료합니다.",
    ):
        assert expected in output


def test_agent_resumes_thread_and_new_starts_another(entrypoint, capsys, monkeypatch):
    agent = Mock()
    agent.graph.get_state.return_value.values = {"history": [{"question": "이전 질문"}]}
    monkeypatch.setattr(cli, "open_agent", lambda config: nullcontext(agent))
    run = Mock(
        return_value=AgentResult(
            answer="답변 [C3]",
            display_answer="답변 [S1]",
            display_sources=[
                {"citation_id": "S1", "document_id": "F001", "source_path": "원본"},
            ],
            sources=[
                {"citation_id": "D1", "document_id": "F001", "source_path": "원본"},
                {"citation_id": "C3", "document_id": "F001", "source_path": "원본"},
            ],
            behavior="answer",
            thread_id="thread",
            run_id="run",
            cited_ids=["C3"],
            searches=[
                {
                    "number": 2,
                    "query": "기간",
                    "hits": [
                        {
                            "rank": 1,
                            "citation_id": "C3",
                            "document_id": "F001",
                            "block_id": "b1",
                            "type": "text",
                            "chunk_id": "abc",
                        }
                    ],
                }
            ],
        )
    )
    monkeypatch.setattr(cli, "run_agent", run)
    entrypoint.input.side_effect = ["첫 질문", "다음 질문", "/new", "새 질문", "종료"]
    cli.main(["--agent", "--thread-id", "thread"])
    assert run.call_count == 3
    assert [c.kwargs["thread_id"] for c in run.call_args_list[:2]] == [
        "thread",
        "thread",
    ]
    assert run.call_args.kwargs["thread_id"] != "thread"
    entrypoint.open_rag_chain.assert_not_called()
    output = capsys.readouterr().out
    assert "답변 [S1]" in output
    assert "[S1] 문서 F001 | 원본: 원본" in output
    assert "[C3]" not in output
    assert "[D1]" not in output


def test_failed_question_is_reported_without_duplicate_log(entrypoint, capsys):
    entrypoint.input.side_effect = ["실패할 질문", "다음 질문", "종료"]
    entrypoint.run_rag.side_effect = [
        RuntimeError("API 요청 실패"),
        RagResult("다음 질문의 답변", []),
    ]

    cli.main()

    assert entrypoint.run_rag.call_count == 2
    entrypoint.log_event.assert_not_called()
    output = capsys.readouterr().out
    assert "질문 처리에 실패했습니다: API 요청 실패" in output
    assert "다음 질문의 답변" in output
    assert output.count("소요 시간:") == 2
    assert output.index("다음 질문의 답변") < output.rindex("─" * 60)


@pytest.mark.parametrize("stage", ["load_config", "open_rag_chain"])
def test_initialization_failure_exits_before_input(entrypoint, capsys, stage):
    getattr(entrypoint, stage).side_effect = FileNotFoundError("설정 또는 DB 누락")
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    entrypoint.input.assert_not_called()
    entrypoint.run_rag.assert_not_called()
    assert entrypoint.log_event.call_args.args[1] == "rag_initialization_failed"
    assert "RAG 초기화에 실패했습니다" in capsys.readouterr().out


@pytest.mark.parametrize("signal", [EOFError, KeyboardInterrupt])
def test_input_interrupt_exits_cleanly(entrypoint, capsys, signal):
    entrypoint.input.side_effect = signal
    cli.main()
    entrypoint.run_rag.assert_not_called()
    assert "종료합니다." in capsys.readouterr().out


def test_processing_interrupt_exits_cleanly(entrypoint, capsys):
    entrypoint.input.side_effect = ["질문"]
    entrypoint.run_rag.side_effect = KeyboardInterrupt
    cli.main()
    assert entrypoint.input.call_count == 1
    entrypoint.log_event.assert_not_called()
    assert "종료합니다." in capsys.readouterr().out


def test_korean_editing_passes_final_buffer_to_pipeline(entrypoint, monkeypatch):
    with create_pipe_input() as terminal_input:
        session = PromptSession(input=terminal_input, output=DummyOutput())
        monkeypatch.setattr(cli, "PromptSession", Mock(return_value=session))
        terminal_input.send_text("한글")
        terminal_input.send_bytes(b"\x7f")  # 글 삭제
        terminal_input.send_text("국")
        terminal_input.send_bytes(b"\x1b[D")  # 왼쪽으로 이동
        terminal_input.send_text("의 요구사항은?\r")
        terminal_input.send_text("종료\r")

        cli.main()

    entrypoint.run_rag.assert_called_once_with(
        "한의 요구사항은?국", entrypoint.chain, run_id=ANY
    )


def test_prompt_session_ctrl_c_exits_without_processing(
    entrypoint, monkeypatch, capsys
):
    with create_pipe_input() as terminal_input:
        session = PromptSession(input=terminal_input, output=DummyOutput())
        monkeypatch.setattr(cli, "PromptSession", Mock(return_value=session))
        terminal_input.send_text("작성 중인 질문")
        terminal_input.send_bytes(b"\x03")

        cli.main()

    entrypoint.run_rag.assert_not_called()
    assert "종료합니다." in capsys.readouterr().out
