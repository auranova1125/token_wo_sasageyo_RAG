"""임시 이미지 보관과 문서별 이미지 디렉터리 교체를 담당한다."""

import logging
import shutil
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from src.common.logging_utils import log_event


@contextmanager
def preserve_original_images(
    image_dir: Path, crops: list[dict]
) -> Generator[None, None, None]:
    """영역 이미지를 추가하고 후처리에서 중복 제거된 원본 파일을 복원한다."""
    originals = {
        path.name: path.read_bytes() for path in image_dir.iterdir() if path.is_file()
    }
    for crop in crops:
        with (image_dir / crop["filename"]).open("xb") as output:
            output.write(crop["png"])
    yield
    for name, data in originals.items():
        target = image_dir / name
        if not target.exists():
            target.write_bytes(data)


@contextmanager
def install_image_directory(
    staged_images: Path, destination: Path
) -> Generator[None, None, None]:
    """이미지 폴더를 교체하고 JSON 저장에 실패하면 이전 폴더를 복구한다."""
    document_id = destination.name
    backup = destination.parent / f".{document_id}.backup-{uuid4().hex[:8]}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged_images.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not destination.is_dir():
        raise ValueError(f"이미지 디렉터리 위치에 파일이 있습니다: {destination}")
    installed = False
    try:
        if destination.exists():
            destination.replace(backup)
        staged_images.replace(destination)
        installed = True
        yield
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
