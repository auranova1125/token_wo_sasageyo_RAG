"""문서 한 건의 추출·공통 후처리·규격 변환·도식 변환을 연결한다."""

from pathlib import Path
from typing import Any

from src.common.schemas import DocumentMetadata, ParsedDocument

from .diagrams.diagram_conversion import convert_diagrams
from .document_format import build_document
from .extractors.olefile_extractor import extract_olefile
from .extractors.pdf_extractor import extract_pdf
from .image_captions import apply_captions
from .postprocessing.pipeline import process_blocks
from .pdf_processing_integration import prepare_pdf_blocks
from .pdf_page_numbers import printed_page_range
from .pdf_bookmark_headings import pdf_headings_with_bookmarks
import warnings
from .postprocessing.heading_detection import bookmarks as pdf_bookmarks

PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
    pdf_page_range = None
    pdf_heading_fn = None
    original_images = {}
    if path.suffix.lower() == ".hwp":
        blocks = extract_olefile(path, image_dir, document_id)
    elif path.suffix.lower() == ".pdf":
        if image_dir.exists() and any(image_dir.iterdir()):
            raise FileExistsError(f"기존 이미지 폴더가 비어 있지 않습니다: {image_dir}")
        prepared = prepare_pdf_blocks(path, image_dir, document_id)
        blocks = prepared["blocks"]
        original_images = {item.name: item.read_bytes() for item in image_dir.iterdir() if item.is_file()}
        for crop in prepared["crops"]:
            with (image_dir / crop["filename"]).open("xb") as file:
                file.write(crop["png"])
        for block in blocks:
            if block.get("type") == "diagram" and block.get("_pdf_diagram_markdown"):
                block["type"] = "table"
            for cell in block.get("cells", []):
                cell.pop("_sources", None)
                cell.pop("_bbox", None)
        if pdf_log is not None:
            pdf_log.extend(prepared["review"])
        if prepared["review"]:
            warnings.warn(f"PDF 후보 {len(prepared['review'])}건은 검토가 필요합니다.", RuntimeWarning)
        lookup = printed_page_range(prepared["printed_pages"])
        def pdf_page_range(items):
            value = lookup(items)
            # 최신 main 파서 검증기는 양끝 모두 숫자 또는 null을 요구한다.
            if (value["page_start"] is None) != (value["page_end"] is None):
                return {"page_start": None, "page_end": None}
            return value
        if headings == "rule":
            toc = pdf_bookmarks(path)
            def pdf_heading_fn(items):
                result = pdf_headings_with_bookmarks(items, toc)
                if pdf_log is not None:
                    pdf_log.extend({"reason":"bookmark", **entry} for entry in result.get("bookmark_review", []))
                return result
    else:
        raise ValueError(f"지원하지 않는 형식: {path.suffix}")
    blocks = process_blocks(
        blocks,
        document_id,
        path,
        headings=headings,
        image_dir=image_dir,
        heading_log=heading_log,
        heading_fn=pdf_heading_fn,
    )
    for name, data in original_images.items():
        target = image_dir / name
        if not target.exists():
            target.write_bytes(data)
    document = build_document(
        blocks,
        document_id,
        path.relative_to(project_root).as_posix(),
        metadata,
        reference_dir.relative_to(project_root).as_posix(),
        **({"page_range_fn": pdf_page_range} if pdf_page_range is not None else {}),
    )
    if diagrams:
        document = convert_diagrams(document, log=diagram_log)
    if captions:
        apply_captions(document, image_dir)
    return document
