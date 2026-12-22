from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

_IDENTITY_FIELDS = (
    "document_id",
    "block_id",
    "chunk_id",
    "sequence_in_block",
    "type",
)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            payload = None
        if not isinstance(payload, dict):
            payload = {"event": "message", "message": message}
        payload.update(
            timestamp=datetime.fromtimestamp(record.created, UTC).isoformat(),
            level=record.levelname,
            module=record.name,
        )
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(log_path: str | Path, *, logger_name: str) -> None:
    """지정한 패키지의 로그를 JSONL에 누적하고 경고·오류는 터미널에도 출력한다."""
    if not logger_name.strip():
        raise ValueError("로그를 기록할 패키지 이름이 필요합니다.")
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(logger_name)
    formatter = _JsonFormatter()
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.WARNING)

    # 재실행해도 우리가 추가한 핸들러만 교체하며 루트 로거는 변경하지 않는다.
    for handler in logger.handlers[:]:
        if getattr(handler, "_rfp_rag_handler", False):
            logger.removeHandler(handler)
            handler.close()
    for handler in (file_handler, console_handler):
        handler.setFormatter(formatter)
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
    payload.update(details)
    logging.getLogger(module_name).log(
        level,
        json.dumps(payload, ensure_ascii=False, default=str),
        exc_info=exc_info,
    )


def read_logs(log_path: str | Path, *, offset: int = 0) -> pd.DataFrame:
    """지정한 바이트 위치부터 JSONL 로그를 읽어 이벤트별 DataFrame으로 반환한다."""
    log_path = Path(log_path)
    if not log_path.is_file():
        return pd.DataFrame()
    with log_path.open(encoding="utf-8") as file:
        file.seek(offset)
        return pd.DataFrame(json.loads(line) for line in file if line.strip())
