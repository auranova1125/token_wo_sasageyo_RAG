"""CSV에 등록된 원본을 순회하며 문서별 검증·저장·실패 기록을 담당한다."""

import json
import logging
import re
import shutil
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from src.common.logging_utils import log_event, log_run

from .config import ParsingConfig, validate_config
from .parse_document import parse_document
from .spec import load_metadata, validate


@dataclass(frozen=True)
class ParsingResult:
    output_directory: Path
    succeeded: int
    failed: int
    skipped: int


def _failure(path, reason, *, document_id=None, stage="discovery", exc_info=False):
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


def _discover(config, document_ids):
    """파일명으로 CSV와 원본을 매칭하고 작업 목록·실패 수·중복 건너뜀 수를 반환한다."""
    catalog = load_metadata(config.metadata_path)
    original = load_metadata(config.metadata_path, duplicates={})
    duplicate_names = original.keys() - catalog.keys()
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
                _failure(path, "file_not_registered_in_csv")
            continue
        files[name].append(path)
    tasks = []
    selected = set(document_ids)
    available = {did for did, _ in catalog.values()}
    for did in sorted(selected - available):
        failed += 1
        _failure(None, "document_id_not_registered_in_csv", document_id=did)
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
            _failure(name, reason, document_id=did)
            continue
        if not re.fullmatch(r"F0[0-9]{2}", did):
            failed += 1
            _failure(matches[0], "document_id_out_of_range", document_id=did)
            continue
        tasks.append((matches[0], did, metadata))
    if not tasks and failed == 0:
        failed = 1
        _failure(config.input_directory, "no_registered_documents")
    return tasks, failed, skipped


def _save_document(document, staged_images, staged_json, config):
    """이미지를 교체한 뒤 JSON을 원자적으로 교체한다. 실패하면 기존 이미지를 복원한다."""
    document_id = document["document_id"]
    destination = config.image_directory / document_id
    backup = config.image_directory / f".{document_id}.backup-{uuid4().hex[:8]}"
    config.image_directory.mkdir(parents=True, exist_ok=True)
    staged_images.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not destination.is_dir():
        raise ValueError(f"이미지 디렉터리 위치에 파일이 있습니다: {destination}")
    installed = False
    try:
        if destination.exists():
            destination.replace(backup)
        staged_images.replace(destination)
        installed = True
        staged_json.replace(config.output_directory / f"{document_id}.json")
    except BaseException:
        if installed:
            shutil.rmtree(destination)
        if backup.exists():
            backup.replace(destination)
        raise
    if backup.exists():
        try:
            shutil.rmtree(backup)
        except OSError as error:
            log_event(
                __name__,
                "parsing_backup_cleanup_failed",
                level=logging.WARNING,
                document_id=document_id,
                backup_path=backup,
                reason=str(error),
            )


def run_pipeline(
    config: ParsingConfig,
    document_ids=(),
    *,
    progress: Callable[[str], None] | None = None,
) -> ParsingResult:
    """선택 문서를 처리하고 성공·실패·건너뜀 수를 반환한다. 문서별 오류는 기록 후 계속한다."""
    with log_run(__name__, "parsing_run"):
        validate_config(config)
        tasks, failed, skipped = _discover(config, document_ids)
        config.output_directory.mkdir(parents=True, exist_ok=True)
        succeeded = 0
        for index, (path, did, metadata) in enumerate(tasks, 1):
            stage = "parsing"
            try:
                with TemporaryDirectory(
                    prefix=f".{did}-", dir=config.output_directory
                ) as temp:
                    work = Path(temp)
                    document = parse_document(
                        path,
                        did,
                        metadata,
                        project_root=config.project_root,
                        image_root=work / "images",
                        image_reference_root=config.image_directory,
                        headings=config.headings,
                        diagrams=config.diagrams,
                    )
                    stage = "validation"
                    if document["document_id"] != did:
                        raise ValueError(
                            "파싱 결과의 document_id가 처리 대상과 다릅니다."
                        )
                    errors = validate(document)
                    for block in document["blocks"]:
                        if (
                            block["type"] == "image"
                            and not (work / "images" / did / block["content"]).is_file()
                        ):
                            errors.append(
                                f"{block['block_id']} 추출 이미지 파일이 없습니다."
                            )
                    if errors:
                        raise ValueError("; ".join(errors))
                    stage = "saving"
                    staged_json = work / f"{did}.json"
                    staged_json.write_text(
                        json.dumps(document, ensure_ascii=False, indent=1),
                        encoding="utf-8",
                    )
                    _save_document(document, work / "images" / did, staged_json, config)
                succeeded += 1
                log_event(
                    __name__,
                    "parsing_document_completed",
                    document_id=did,
                    source_path=path,
                    block_count=len(document["blocks"]),
                )
                status = "완료"
            except Exception as error:  # noqa: BLE001 - 문서별 실패를 격리하고 다음 문서를 처리한다.
                failed += 1
                _failure(
                    path,
                    f"{type(error).__name__}: {error}",
                    document_id=did,
                    stage=stage,
                    exc_info=True,
                )
                status = "실패"
            if progress is not None:
                progress(f"[{index}/{len(tasks)}] {did}: {status}")
        log_event(
            __name__,
            "parsing_summary",
            succeeded=succeeded,
            failed=failed,
            skipped=skipped,
            output_directory=config.output_directory,
        )
        return ParsingResult(config.output_directory, succeeded, failed, skipped)
