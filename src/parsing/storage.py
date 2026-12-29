"""검증한 문서 JSON과 추출 이미지를 교체하고 실패 시 기존 이미지를 복원한다."""

import json
from pathlib import Path

from src.common.schemas import ParsedDocument

from .config import ParsingConfig
from .images.storage import install_image_directory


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
    final_json = config.output_directory / f"{document_id}.json"
    with install_image_directory(staged_images, destination):
        staged_json.replace(final_json)
    return final_json
