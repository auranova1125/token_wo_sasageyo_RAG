"""추출 블록에 적용할 후처리 단계를 순서대로 연결한다."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..images.processing import prepare_images
from ..model_requests import MODEL
from ..schemas import ExtractedBlock
from .block_processing import assign_block_ids, remove_empty_text
from .document_structure import assign_section_paths, split_cover_toc
from .heading_detection import assign_headings
from .table_processing import normalize_tables


def process_blocks(
    blocks: list[ExtractedBlock],
    document_id: str,
    path: str | Path | None = None,
    *,
    headings: str = "llm",
    model: str = MODEL,
    cache: Path | None = None,
    image_dir: str | Path | None = None,
    heading_log: dict[str, Any] | None = None,
    heading_fn: Callable | None = None,
    bookmark_entries: list | None = None,
    summary: dict[str, Any] | None = None,
) -> list[ExtractedBlock]:
    """추출 블록을 제자리 후처리하고 같은 목록을 반환한다.

    heading_fn과 summary는 실험용 제목 규칙 주입·처리 통계 수집에 사용한다.
    """
    table_summary = normalize_tables(blocks)
    remove_empty_text(blocks)
    structure_summary = split_cover_toc(blocks)
    image_summary = prepare_images(blocks, image_dir, document_id)
    assign_block_ids(blocks, document_id)
    heading_summary = assign_headings(
        blocks,
        document_id,
        path,
        method=headings,
        model=model,
        cache=cache,
        log=heading_log,
        heading_fn=heading_fn,
        bookmark_entries=bookmark_entries,
    )
    assign_section_paths(blocks)
    if summary is not None:
        summary.update(
            table_summary | structure_summary | heading_summary | image_summary
        )
    return blocks
