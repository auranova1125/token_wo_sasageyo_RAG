"""검증한 문서 JSON과 추출 이미지를 교체하고 실패 시 기존 이미지를 복원한다."""

import json
import logging
import shutil
from pathlib import Path
from uuid import uuid4

from src.common.logging_utils import log_event
from src.common.schemas import ParsedDocument

from .config import ParsingConfig


def save_document(
    document: ParsedDocument,
    staged_images: Path,
    staged_json: Path,
    config: ParsingConfig,
) -> Path:
    """검증한 문서를 저장하고 최종 JSON 경로를 반환한다.

    이미지를 교체한 뒤 JSON을 교체하며 실패하면 기존 이미지를 복원한다.
    """
    staged_json.write_text(
        json.dumps(document, ensure_ascii=False, indent=1), encoding="utf-8"
    )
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
    return config.output_directory / f"{document_id}.json"
