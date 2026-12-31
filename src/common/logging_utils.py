from __future__ import annotations

import json
import logging
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pandas as pd

KST = ZoneInfo("Asia/Seoul")

_IDENTITY_FIELDS = (
    "document_id",
    "block_id",
    "chunk_id",
    "sequence_in_block",
    "type",
)
_RUN_ID: ContextVar[str | None] = ContextVar("run_id", default=None)
_THREAD_ID: ContextVar[str | None] = ContextVar("thread_id", default=None)
_RUN_TOKEN_USAGES: ContextVar[list[Mapping[str, Any] | None] | None] = ContextVar(
    "run_token_usages", default=None
)
_LEADING_FIELDS = (
    "thread_id",
    "run_id",
    "timestamp",
    "module",
    "event",
    "level",
    "stage",
    "document_id",
    "block_id",
    "chunk_id",
    "type",
    "sequence_in_block",
    "rank",
)
_TRAILING_FIELDS = ("question", "answer", "text_blocks", "sources", "exception")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        details = getattr(record, "event_payload", None)
        if details is None:
            details = {"event": "message", "message": record.getMessage()}
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, KST).isoformat(
                timespec="seconds"
            ),
            "run_id": getattr(record, "run_id", _RUN_ID.get()),
            "level": record.levelname,
            "module": record.name,
            **details,
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        ordered = {
            field: payload[field] for field in _LEADING_FIELDS if field in payload
        }
        ordered.update(payload)
        for field in _TRAILING_FIELDS:
            if field in ordered:
                value = ordered.pop(field)
                ordered[field] = value
        return json.dumps(ordered, ensure_ascii=False, default=str)


class _ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = getattr(record, "event_payload", {})
        reason = payload.get("reason", record.getMessage())
        return f"[{record.levelname}] {payload.get('event', 'message')}: {reason}"


def configure_logging(log_path: str | Path, *, logger_name: str) -> None:
    """지정한 패키지의 로그를 JSONL에 누적하고 경고·오류는 터미널에도 출력한다."""
    if not logger_name.strip():
        raise ValueError("로그를 기록할 패키지 이름이 필요합니다.")
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(logger_name)
    file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    file_handler.setFormatter(_JsonFormatter())
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(_ConsoleFormatter())

    # 재실행해도 우리가 추가한 핸들러만 교체하며 루트 로거는 변경하지 않는다.
    for handler in logger.handlers[:]:
        if getattr(handler, "_rfp_rag_handler", False):
            logger.removeHandler(handler)
            handler.close()
    for handler in (file_handler, console_handler):
        handler._rfp_rag_handler = True
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def log_event(
    module_name: str,
    event: str,
    *,
    level: int = logging.INFO,
    context: Mapping[str, Any] | pd.Series | None = None,
    exc_info: bool = False,
    **details: Any,
) -> None:
    """문서·블록·청크 식별정보와 이벤트를 모든 처리 모듈에서 같은 형식으로 기록한다."""
    payload = {"event": event}
    if context is not None:
        for field in _IDENTITY_FIELDS:
            if field in context:
                value = context[field]
                payload[field] = int(value) if field == "sequence_in_block" else value
    if _THREAD_ID.get() is not None:
        payload["thread_id"] = _THREAD_ID.get()
    payload.update(details)
    usages = _RUN_TOKEN_USAGES.get()
    if event == "token_usage" and usages is not None:
        usages.append(details.get("usage"))
    logging.getLogger(module_name).log(
        level,
        event,
        exc_info=exc_info,
        extra={"event_payload": payload, "run_id": _RUN_ID.get()},
    )


def summarize_token_usage(
    usages: list[Mapping[str, Any] | None],
) -> dict[str, Any]:
    """확인된 응답의 토큰만 합산하고 누락된 사용량이 있는지 함께 반환한다."""
    known_usages = [usage for usage in usages if usage is not None]
    totals = {}
    for field in ("input_tokens", "output_tokens", "total_tokens"):
        if usages and not known_usages:
            totals[field] = None
        else:
            totals[field] = sum(usage[field] for usage in known_usages)
    totals["token_usage_complete"] = len(known_usages) == len(usages)
    return totals


def new_run_id() -> str:
    """질문 한 건의 로그를 구분할 짧은 ID를 발급한다."""
    return uuid4().hex[:8]


@contextmanager
def log_run(
    module_name: str,
    event_prefix: str,
    *,
    thread_id: str | None = None,
    run_id: str | None = None,
    **details: Any,
) -> Generator[str, None, None]:
    """실행 ID와 시작·종료·소요 시간을 기록한다. 실패·중단은 기록 후 다시 전달한다.

    같은 실행의 하위 함수와 LCEL 작업 스레드는 ID와 사용량 수집 목록을 공유한다.
    정상 종료에 확인된 토큰 합계를 기록하고, 종료 시 이전 문맥을 복원한다.
    """
    run_id = run_id or new_run_id()
    token = _RUN_ID.set(run_id)
    thread_token = _THREAD_ID.set(thread_id)
    usages: list[Mapping[str, Any] | None] = []
    usage_token = _RUN_TOKEN_USAGES.set(usages)
    started = perf_counter()
    try:
        log_event(module_name, f"{event_prefix}_started", **details)
        yield run_id
    except KeyboardInterrupt:
        log_event(
            module_name,
            f"{event_prefix}_interrupted",
            level=logging.WARNING,
            elapsed_seconds=round(perf_counter() - started, 3),
        )
        raise
    except Exception as error:
        log_event(
            module_name,
            f"{event_prefix}_failed",
            level=logging.ERROR,
            **details,
            reason=f"{type(error).__name__}: {error}",
            elapsed_seconds=round(perf_counter() - started, 3),
            exc_info=True,
        )
        raise
    else:
        log_event(
            module_name,
            f"{event_prefix}_completed",
            elapsed_seconds=round(perf_counter() - started, 3),
            **summarize_token_usage(usages),
        )
    finally:
        _RUN_TOKEN_USAGES.reset(usage_token)
        _THREAD_ID.reset(thread_token)
        _RUN_ID.reset(token)


class _EventCollector(logging.Handler):
    def __init__(self, events):
        super().__init__()
        self.events = events
        self.setFormatter(_JsonFormatter())

    def emit(self, record):
        self.events.append(json.loads(self.format(record)))


@contextmanager
def capture_events(
    logger_name: str = "src",
) -> Generator[list[dict[str, Any]], None, None]:
    """지정한 패키지의 이벤트 사본을 수집한다. 기존 파일 핸들러는 유지한다.

    LCEL 스레드의 이벤트도 포함하며 종료·예외 시 임시 핸들러와 로그 수준을 복원한다.
    """
    events = []
    logger = logging.getLogger(logger_name)
    previous_level = logger.level
    collector = _EventCollector(events)
    logger.addHandler(collector)
    if logger.getEffectiveLevel() > logging.INFO:
        logger.setLevel(logging.INFO)
    try:
        yield events
    finally:
        logger.removeHandler(collector)
        collector.close()
        logger.setLevel(previous_level)


def to_kst(timestamp: str) -> str:
    """시간대가 명시된 ISO 8601 시각을 한국 시각으로 바꾼다."""
    value = datetime.fromisoformat(timestamp)
    if value.tzinfo is None:
        return timestamp
    return value.astimezone(KST).isoformat()


def read_logs(
    log_path: str | Path, *, offset: int = 0, run_id: str | None = None
) -> pd.DataFrame:
    """JSONL을 바이트 위치·실행 ID로 조회하고 시간대가 있는 기록을 한국 시각으로 표시한다."""
    log_path = Path(log_path)
    if not log_path.is_file():
        return pd.DataFrame()
    with log_path.open(encoding="utf-8") as file:
        file.seek(offset)
        events = [json.loads(line) for line in file if line.strip()]
    if run_id is not None:
        events = [event for event in events if event.get("run_id") == run_id]
    for event in events:
        if event.get("timestamp"):
            event["timestamp"] = to_kst(event["timestamp"])
    return pd.DataFrame(events)


def format_run_summary(
    summary: Mapping[str, Any] | pd.Series,
    *,
    elapsed_seconds: float | None = None,
) -> str:
    """종료 로그의 시간·토큰 합계를 한 줄로 표시한다. 누락된 사용량은 추정하지 않는다.

    시간 기록이 없으면 호출자가 측정한 elapsed_seconds를 사용한다.
    """
    elapsed = summary.get("elapsed_seconds")
    if elapsed is None or pd.isna(elapsed):
        elapsed = elapsed_seconds
    duration = "확인 불가"
    if elapsed is not None:
        duration = f"{elapsed:.2f}초"

    total = summary.get("total_tokens")
    tokens = "확인 불가"
    if total is not None and not pd.isna(total):
        tokens = f"{total:,.0f}"
        complete = summary.get("token_usage_complete", False)
        if pd.isna(complete) or not complete:
            tokens += " (확인된 사용량만)"
    return f"소요 시간: {duration} | 사용 토큰: {tokens}"
