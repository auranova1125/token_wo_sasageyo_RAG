"""CSV 메타데이터를 읽고 입력 폴더에서 처리할 문서를 찾는다."""

import csv
import logging
import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from src.common.logging_utils import log_event
from src.common.schemas import DocumentMetadata

from .config import ParsingConfig
from .schemas import DocumentSource

METADATA_FIELDS = {
    "공고 번호": ("notice_id", str),
    "공고 차수": ("notice_round", int),
    "사업명": ("project_name", str),
    "사업 금액": ("budget", int),
    "발주 기관": (
        "organization",
        list,
    ),  # 기관 이름 리스트. 중복 문서는 이름이 둘 (load_metadata)
    "공개 일자": ("published_date", str),
    "입찰 참여 시작일": ("bid_start_date", str),
    "입찰 참여 마감일": ("bid_end_date", str),
    "사업 요약": ("summary", str),
    "파일형식": ("file_format", str),
    "파일명": ("file_name", str),
}


def convert_value(value: str | None, typ: type) -> str | int | list[str] | None:
    """CSV 글자를 규격 자료형으로 바꾼다. 빈칸은 None(JSON null), "130000000.0" 같은 정수는 int."""
    value = (value or "").strip()
    if not value:
        return None
    if typ is str:
        return value
    if typ is list:
        return [value]
    number = float(value)
    if not number.is_integer():
        raise ValueError(f"정수가 아닌 값: {value}")
    return int(number)


DUPLICATES = {"F015": "F053", "F046": "F021"}


def load_metadata(
    csv_path: str | Path,
    duplicates: Mapping[str, str] = DUPLICATES,
) -> dict[str, tuple[str, DocumentMetadata]]:
    """CSV를 읽어 {원본 파일명: (document_id, metadata)}를 반환한다.

    목록 행의 ID를 유지하며 중복 문서의 기관명을 합친다. 빈 값과 예산 0은 None이다."""
    return _metadata_catalog(_read_metadata(csv_path), duplicates)


def _read_metadata(csv_path: str | Path) -> dict[str, DocumentMetadata]:
    """CSV를 한 번 읽어 원래 행 ID별 메타데이터를 반환한다."""
    by_id: dict[str, DocumentMetadata] = {}
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            meta = cast(
                DocumentMetadata,
                {
                    name: convert_value(row[col], typ)
                    for col, (name, typ) in METADATA_FIELDS.items()
                },
            )
            meta["budget"] = meta["budget"] or None
            by_id[f"F{i:03d}"] = meta
    return by_id


def _metadata_catalog(
    records: Mapping[str, DocumentMetadata],
    duplicates: Mapping[str, str],
) -> dict[str, tuple[str, DocumentMetadata]]:
    """읽은 메타데이터에서 중복 기관을 병합한 파일명별 목록을 만든다."""
    by_id = {did: cast(DocumentMetadata, dict(meta)) for did, meta in records.items()}
    for drop, keep in duplicates.items():
        if drop not in by_id or keep not in by_id:
            continue
        names = (by_id[keep]["organization"] or []) + (
            by_id.pop(drop)["organization"] or []
        )
        by_id[keep]["organization"] = list(dict.fromkeys(names)) or None
    return {
        unicodedata.normalize("NFC", m["file_name"]): (did, m)
        for did, m in by_id.items()
    }


def _log_document_failure(
    path: str | Path | None,
    reason: str,
    *,
    document_id: str | None = None,
    stage: str = "discovery",
    exc_info: bool = False,
) -> None:
    """문서 탐색·처리 실패를 공통 로그 형식으로 기록한다."""
    log_event(
        __name__,
        "parsing_document_failed",
        level=logging.ERROR,
        document_id=document_id,
        source_path=path,
        stage=stage,
        reason=reason,
        exc_info=exc_info,
    )


def discover_documents(
    config: ParsingConfig,
    document_ids: Sequence[str] = (),
) -> tuple[list[DocumentSource], int, int]:
    """파일명으로 CSV와 원본을 매칭하고 작업 목록·실패 수·중복 건너뜀 수를 반환한다."""
    records = _read_metadata(config.metadata_path)
    catalog = _metadata_catalog(records, DUPLICATES)
    original_names = {
        unicodedata.normalize("NFC", meta["file_name"]) for meta in records.values()
    }
    duplicate_names = original_names - catalog.keys()
    files = defaultdict(list)
    failed, skipped = 0, 0
    for path in sorted(config.input_directory.rglob("*")):
        if not path.is_file():
            continue
        name = unicodedata.normalize("NFC", path.name)
        if name in duplicate_names:
            if not document_ids:
                skipped += 1
                log_event(
                    __name__,
                    "parsing_document_skipped",
                    source_path=path,
                    reason="duplicate_catalog_entry",
                )
            continue
        if name not in catalog:
            if not document_ids:
                failed += 1
                _log_document_failure(path, "file_not_registered_in_csv")
            continue
        files[name].append(path)
    tasks = []
    selected = set(document_ids)
    available = {did for did, _ in catalog.values()}
    for did in sorted(selected - available):
        failed += 1
        _log_document_failure(
            None, "document_id_not_registered_in_csv", document_id=did
        )
    for name, (did, metadata) in sorted(catalog.items(), key=lambda entry: entry[1][0]):
        if selected and did not in selected:
            continue
        matches = files.get(name, [])
        if not matches and not selected:
            continue
        if len(matches) != 1:
            failed += 1
            reason = (
                "source_file_missing" if not matches else "ambiguous_source_filename"
            )
            _log_document_failure(name, reason, document_id=did)
            continue
        if not re.fullmatch(r"F0[0-9]{2}", did):
            failed += 1
            _log_document_failure(
                matches[0], "document_id_out_of_range", document_id=did
            )
            continue
        tasks.append((matches[0], did, metadata))
    if not tasks and failed == 0:
        failed = 1
        _log_document_failure(config.input_directory, "no_registered_documents")
    return tasks, failed, skipped
