import json
import logging
import re
from io import StringIO

import pandas as pd
import pytest

from src.common.logging_utils import (
    configure_logging,
    format_run_summary,
    log_event,
    log_run,
    read_logs,
)


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        (
            {
                "elapsed_seconds": 2.5,
                "total_tokens": 1234,
                "token_usage_complete": True,
            },
            "소요 시간: 2.50초 | 사용 토큰: 1,234",
        ),
        (
            {"total_tokens": 12, "token_usage_complete": False},
            "소요 시간: 1.25초 | 사용 토큰: 12 (확인된 사용량만)",
        ),
        (
            {"total_tokens": 0, "token_usage_complete": True},
            "소요 시간: 1.25초 | 사용 토큰: 0",
        ),
        ({"total_tokens": None}, "소요 시간: 1.25초 | 사용 토큰: 확인 불가"),
        (
            {"elapsed_seconds": float("nan"), "total_tokens": float("nan")},
            "소요 시간: 1.25초 | 사용 토큰: 확인 불가",
        ),
    ],
)
def test_run_summary_formats_recorded_time_tokens_and_missing_values(summary, expected):
    assert format_run_summary(pd.Series(summary), elapsed_seconds=1.25) == expected


@pytest.fixture
def app_loggers():
    saved = []
    for name in ("src.data_pipeline", "src.rag"):
        logger = logging.getLogger(name)
        saved.append((logger, logger.handlers[:], logger.level))
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
    try:
        yield
    finally:
        for logger, handlers, level in saved:
            for handler in logger.handlers[:]:
                logger.removeHandler(handler)
                handler.close()
            for handler in handlers:
                logger.addHandler(handler)
            logger.setLevel(level)


def test_common_event_extracts_identity_without_copying_content(caplog):
    context = pd.Series(
        {
            "document_id": "doc-a",
            "block_id": "image-001",
            "chunk_id": "chunk-a",
            "sequence_in_block": 0,
            "type": "image",
            "content": "images/a.png",
            "embedding": [1.0, 0.0],
        }
    )
    with caplog.at_level(logging.ERROR):
        log_event(
            "src.data_pipeline.embedding",
            "embedding_failed",
            level=logging.ERROR,
            context=context,
            reason="캡션 없음",
        )
    event = caplog.records[-1].event_payload
    assert event["document_id"] == "doc-a"
    assert event["block_id"] == "image-001"
    assert event["chunk_id"] == "chunk-a"
    assert event["sequence_in_block"] == 0
    assert event["reason"] == "캡션 없음"
    assert "content" not in event
    assert "embedding" not in event


def test_configuration_appends_jsonl_without_duplicate_handlers(
    tmp_path, app_loggers, capsys
):
    root_handlers = logging.getLogger().handlers[:]
    path = tmp_path / "logs" / "data_pipeline.jsonl"
    configure_logging(path, logger_name="src.data_pipeline")
    log_event("src.data_pipeline.document_input", "document_loaded", document_id="한글")
    configure_logging(path, logger_name="src.data_pipeline")
    log_event(
        "src.data_pipeline.storage", "storage_document_failed", level=logging.ERROR
    )
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert [event["event"] for event in events] == [
        "document_loaded",
        "storage_document_failed",
    ]
    assert events[0]["document_id"] == "한글"
    assert events[0]["level"] == "INFO"
    assert list(events[0])[:5] == ["run_id", "timestamp", "module", "event", "level"]
    assert events[1]["level"] == "ERROR"
    assert events[1]["module"] == "src.data_pipeline.storage"
    assert all(
        re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00", event["timestamp"])
        for event in events
    )
    assert logging.getLogger().handlers == root_handlers
    assert "document_loaded" not in capsys.readouterr().err


def test_read_logs_displays_mixed_timezones_in_kst_without_rewriting_file(tmp_path):
    path = tmp_path / "events.jsonl"
    original = (
        '{"timestamp":"2026-12-28T15:00:00Z"}\n'
        '{"timestamp":"2026-12-29T00:00:01+09:00"}\n'
        '{"timestamp":"2026-12-28T15:00:02.123456+00:00"}\n'
    )
    path.write_text(original, encoding="utf-8")
    assert read_logs(path)["timestamp"].tolist() == [
        "2026-12-29T00:00:00+09:00",
        "2026-12-29T00:00:01+09:00",
        "2026-12-29T00:00:02.123456+09:00",
    ]
    assert path.read_text(encoding="utf-8") == original


def test_traceback_is_saved_on_one_jsonl_line(tmp_path, app_loggers):
    path = tmp_path / "events.jsonl"
    configure_logging(path, logger_name="src.data_pipeline")
    try:
        raise ValueError("잘못된 입력")
    except ValueError as error:
        log_event(
            "src.data_pipeline.pipeline",
            "pipeline_failed",
            level=logging.ERROR,
            stage="input",
            reason=str(error),
            exc_info=True,
        )
    lines = path.read_text().splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert event["stage"] == "input"
    assert "ValueError: 잘못된 입력" in event["exception"]


def test_plain_python_log_messages_remain_readable(tmp_path, app_loggers):
    path = tmp_path / "events.jsonl"
    configure_logging(path, logger_name="src.data_pipeline")
    logging.getLogger("src.data_pipeline.chunking").info("일반 로그 %s", "내용")
    assert json.loads(path.read_text())["message"] == "일반 로그 내용"


def test_read_logs_uses_byte_offset_after_unicode_records(tmp_path, app_loggers):
    path = tmp_path / "events.jsonl"
    configure_logging(path, logger_name="src.data_pipeline")
    log_event("src.data_pipeline.pipeline", "previous_run", document_id="이전 문서")
    offset = path.stat().st_size
    log_event("src.data_pipeline.pipeline", "pipeline_started", document_id="F001")
    logs = read_logs(path, offset=offset)
    assert logs["event"].tolist() == ["pipeline_started"]
    assert logs.iloc[0]["document_id"] == "F001"
    assert read_logs(path, offset=path.stat().st_size).empty
    assert read_logs(tmp_path / "missing.jsonl").empty


def test_package_logs_remain_separate_after_reconfiguration(tmp_path, app_loggers):
    data_path = tmp_path / "data_pipeline.jsonl"
    rag_path = tmp_path / "rag.jsonl"
    next_rag_path = tmp_path / "next_rag.jsonl"
    configure_logging(data_path, logger_name="src.data_pipeline")
    configure_logging(rag_path, logger_name="src.rag")
    log_event("src.rag.pipeline", "first_question", question="제출 기한은?")
    configure_logging(next_rag_path, logger_name="src.rag")
    log_event("src.data_pipeline.pipeline", "pipeline_completed")
    log_event("src.rag.pipeline", "next_question", question="사업 예산은?")

    assert read_logs(data_path)["event"].tolist() == ["pipeline_completed"]
    assert read_logs(rag_path)["event"].tolist() == ["first_question"]
    assert read_logs(next_rag_path)["event"].tolist() == ["next_question"]


def test_other_handlers_are_preserved(tmp_path, app_loggers):
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("src.rag")
    logger.addHandler(handler)
    path = tmp_path / "rag.jsonl"
    configure_logging(path, logger_name="src.rag")
    configure_logging(path, logger_name="src.rag")
    log_event("src.rag.pipeline", "question_received")

    assert handler in logger.handlers
    assert len(stream.getvalue().splitlines()) == 1
    assert read_logs(path)["event"].tolist() == ["question_received"]


def test_rag_configuration_success_and_failure_are_persisted(tmp_path, app_loggers):
    from src.rag.config import load_config

    path = tmp_path / "rag.jsonl"
    configure_logging(path, logger_name="src.rag")
    root = tmp_path / "project"
    (root / "configs").mkdir(parents=True)
    config_path = root / "configs" / "rag.yaml"
    config_path.write_text(
        "retrieval:\n"
        "  persist_directory: data/vector_store\n"
        "  collection_name: rfp_chunks\n"
        "  distance_metric: cosine\n"
        "  embedding_model: text-embedding-3-small\n"
        "  top_k: 5\n"
        "context:\n"
        "  image_directory: data/images\n"
        "  metadata_fields: [project_name, budget]\n"
        "generation:\n"
        "  model: gpt-6-luna\n",
        encoding="utf-8",
    )
    load_config(config_path, project_root=root)
    config_path.write_text("[]", encoding="utf-8")
    with pytest.raises(TypeError):
        load_config(config_path, project_root=root)

    events = read_logs(path)
    assert events["event"].tolist() == ["configuration_loaded", "configuration_failed"]
    assert events["module"].eq("src.rag.config").all()
    assert events.iloc[1]["level"] == "ERROR"
    assert "TypeError" in events.iloc[1]["exception"]


@pytest.mark.parametrize("failure", [RuntimeError("API 실패"), KeyboardInterrupt()])
def test_run_boundaries_filter_and_reset_after_failure(
    tmp_path, app_loggers, capsys, failure
):
    path = tmp_path / "rag.jsonl"
    path.write_text('{"event":"legacy"}\n', encoding="utf-8")
    configure_logging(path, logger_name="src.rag")
    with (
        pytest.raises(type(failure)),
        log_run("src.rag.pipeline", "rag_run", question="실패할 질문") as run_id,
    ):
        log_event("src.rag.retrieval", "retrieval_started")
        raise failure
    log_event("src.rag.pipeline", "outside")

    run = read_logs(path, run_id=run_id)
    assert re.fullmatch(r"[0-9a-f]{8}", run_id)
    assert len(run) == 3
    assert run["run_id"].eq(run_id).all()
    assert run.iloc[-1]["elapsed_seconds"] >= 0
    assert pd.isna(read_logs(path).iloc[-1]["run_id"])
    assert read_logs(path).iloc[0]["event"] == "legacy"
    terminal = capsys.readouterr().err
    assert '"event"' not in terminal
    assert "Traceback" not in terminal
    if isinstance(failure, RuntimeError):
        assert "RuntimeError: API 실패" in run.iloc[-1]["exception"]
    else:
        assert run.iloc[-1]["event"] == "rag_run_interrupted"


@pytest.mark.parametrize(
    ("usages", "expected"),
    [
        (
            [],
            {
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "token_usage_complete": True,
            },
        ),
        (
            [
                {"input_tokens": 12, "output_tokens": 0, "total_tokens": 12},
                {
                    "input_tokens": 100,
                    "output_tokens": 30,
                    "total_tokens": 130,
                    "input_token_details": {"cache_read": 80},
                    "output_token_details": {"reasoning": 20},
                },
            ],
            {
                "input_tokens": 112,
                "output_tokens": 30,
                "total_tokens": 142,
                "token_usage_complete": True,
            },
        ),
        (
            [{"input_tokens": 12, "output_tokens": 0, "total_tokens": 12}, None],
            {
                "input_tokens": 12,
                "output_tokens": 0,
                "total_tokens": 12,
                "token_usage_complete": False,
            },
        ),
        (
            [None],
            {
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
                "token_usage_complete": False,
            },
        ),
    ],
)
def test_completed_run_persists_token_totals(tmp_path, app_loggers, usages, expected):
    path = tmp_path / "rag.jsonl"
    configure_logging(path, logger_name="src.rag")
    with log_run("src.rag.pipeline", "rag_run") as run_id:
        for usage in usages:
            log_event("src.rag.generation", "token_usage", usage=usage)
    completed = read_logs(path, run_id=run_id).iloc[-1]
    assert completed["event"] == "rag_run_completed"
    for field, value in expected.items():
        if value is None:
            assert pd.isna(completed[field])
        else:
            assert completed[field] == value


def test_token_totals_restore_outer_scope_after_nested_failure(caplog):
    usage = {"input_tokens": 5, "output_tokens": 0, "total_tokens": 5}
    with caplog.at_level(logging.INFO, logger="src.rag"):
        with log_run("src.rag.pipeline", "rag_run") as outer_id:
            log_event("src.rag.retrieval", "token_usage", usage=usage)
            with pytest.raises(RuntimeError), log_run("src.rag.pipeline", "rag_run"):
                log_event("src.rag.generation", "token_usage", usage=None)
                raise RuntimeError("중첩 실행 실패")
            log_event("src.rag.generation", "token_usage", usage=usage)
        log_event("src.rag.generation", "token_usage", usage=usage)
        with log_run("src.rag.pipeline", "rag_run") as next_id:
            pass
    completed = {
        record.run_id: record.event_payload
        for record in caplog.records
        if record.event_payload["event"] == "rag_run_completed"
    }
    assert completed[outer_id]["total_tokens"] == 10
    assert completed[outer_id]["token_usage_complete"] is True
    assert completed[next_id]["total_tokens"] == 0
