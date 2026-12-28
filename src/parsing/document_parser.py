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
    if path.suffix.lower() == ".hwp":
        blocks = extract_olefile(path, image_dir, document_id)
    elif path.suffix.lower() == ".pdf":
        blocks = extract_pdf(path, image_dir, document_id)
    else:
        raise ValueError(f"지원하지 않는 형식: {path.suffix}")
    blocks = process_blocks(
        blocks,
        document_id,
        path,
        headings=headings,
        image_dir=image_dir,
        heading_log=heading_log,
    )
    document = build_document(
        blocks,
        document_id,
        path.relative_to(project_root).as_posix(),
        metadata,
        reference_dir.relative_to(project_root).as_posix(),
    )
    if diagrams:
        document = convert_diagrams(document, log=diagram_log)
    if captions:
        apply_captions(document, image_dir)
    return document
