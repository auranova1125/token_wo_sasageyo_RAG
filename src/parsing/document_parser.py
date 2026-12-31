"""문서 한 건의 추출·공통 후처리·규격 변환·도식 변환을 연결한다."""

from contextlib import nullcontext
from pathlib import Path
from typing import Any

from src.common.schemas import DocumentMetadata, ParsedDocument

from .diagrams.diagram_conversion import convert_diagrams
from .document_format import build_document
from .extractors.olefile.extractor import extract_olefile
from .extractors.pdf.source import read_pdf
from .images.captions import apply_captions
from .images.storage import preserve_original_images
from .model_requests import MODEL
from .postprocessing.pdf.blocks import prepare_pdf_blocks
from .postprocessing.pdf.headings import bookmark_heading_rule
from .postprocessing.pipeline import process_blocks

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def parse_blocks(
    path: Path,
    image_dir: Path,
    document_id: str,
    *,
    headings: str,
    model: str = MODEL,
    cache: Path | None = None,
    heading_log: dict | None = None,
    pdf_log: list | None = None,
    summary: dict | None = None,
) -> dict:
    """원본을 추출하고 형식별 처리와 공통 후처리를 거친 블록을 반환한다."""
    heading_fn = None
    bookmarks = None
    image_storage = nullcontext()
    if path.suffix.lower() == ".hwp":
        result = {"blocks": extract_olefile(path, image_dir, document_id)}
    elif path.suffix.lower() == ".pdf":
        with read_pdf(path, image_dir, document_id) as source:
            result = prepare_pdf_blocks(source, document_id)
            bookmarks = source.bookmarks
        if headings == "rule":
            heading_fn = bookmark_heading_rule(bookmarks, pdf_log)
        if pdf_log is not None:
            pdf_log.extend(result["review"])
        image_storage = preserve_original_images(image_dir, result["crops"])
    else:
        raise ValueError(f"지원하지 않는 형식: {path.suffix}")

    with image_storage:
        process_blocks(
            result["blocks"],
            document_id,
            path,
            headings=headings,
            model=model,
            cache=cache,
            image_dir=image_dir,
            heading_log=heading_log,
            heading_fn=heading_fn,
            bookmark_entries=bookmarks,
            summary=summary,
        )
    return result


def parse_document(
    path: str | Path,
    document_id: str,
    metadata: DocumentMetadata,
    *,
    image_root: str | Path,
    project_root: str | Path = PROJECT_ROOT,
    image_reference_root: str | Path | None = None,
    headings: str = "llm",
    diagrams: bool = True,
    captions: bool = True,
    model: str = MODEL,
    cache: Path | None = None,
    heading_log: dict[str, Any] | None = None,
    diagram_log: list[dict[str, Any]] | None = None,
    pdf_log: list[dict[str, Any]] | None = None,
) -> ParsedDocument:
    """문서 한 건을 파싱하고 image_root 아래에 변환된 이미지를 저장한다.

    캡션은 실제 추출 폴더에서 생성하고 JSON에는 image_reference_root 기준 경로를 기록한다.
    """
    path = Path(path).resolve()
    project_root = Path(project_root).resolve()
    image_dir = Path(image_root).resolve() / document_id
    reference_root = (
        image_root if image_reference_root is None else image_reference_root
    )
    reference_dir = Path(reference_root).resolve() / document_id
    result = parse_blocks(
        path,
        image_dir,
        document_id,
        headings=headings,
        model=model,
        cache=cache,
        heading_log=heading_log,
        pdf_log=pdf_log,
    )
    document = build_document(
        result["blocks"],
        document_id,
        path.relative_to(project_root).as_posix(),
        metadata,
        reference_dir.relative_to(project_root).as_posix(),
        printed_pages=result.get("printed_pages"),
    )
    if diagrams:
        document = convert_diagrams(document, model=model, cache=cache, log=diagram_log)
    if captions:
        apply_captions(document, image_dir, model=model, cache=cache)
    return document
