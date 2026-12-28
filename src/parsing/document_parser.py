"""문서 한 건의 추출·공통 후처리·규격 변환·도식 변환을 연결한다."""

from pathlib import Path
from typing import Any

from src.common.schemas import DocumentMetadata, ParsedDocument

from .common_rules import finalize
from .document_format import build_document
from .extractors.olefile_extractor import extract_with_olefile
from .extractors.pdf_extractor import extract_pdf
from .llm_diagrams import apply_diagrams
from .llm_headings import make_llm_headings
from .schemas import ExtractedBlock
from .sections import detect_headings, pdf_headings, toc_headings

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def hwp_headings(blocks: list[ExtractedBlock]) -> dict[str, Any]:
    """목차와 번호 규칙으로 HWP 제목 계층을 붙인다."""
    return toc_headings(blocks, detect_headings)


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
    llm_log: dict[str, Any] | None = None,
    diagram_log: list[dict[str, Any]] | None = None,
) -> ParsedDocument:
    """문서 한 건을 규격 dict로 반환하고 image_root 아래에 이미지를 추출한다.

    image_reference_root는 JSON에 기록할 최종 이미지 루트다. 실패는 호출자에게 전달한다.
    """
    path = Path(path).resolve()
    project_root = Path(project_root).resolve()
    image_dir = Path(image_root).resolve() / document_id
    reference_root = (
        image_root if image_reference_root is None else image_reference_root
    )
    reference_dir = Path(reference_root).resolve() / document_id
    if path.suffix.lower() == ".hwp":
        blocks = extract_with_olefile(path, image_dir, document_id)
        heading_fn = hwp_headings
    elif path.suffix.lower() == ".pdf":
        blocks = extract_pdf(path, image_dir, document_id)
        heading_fn = pdf_headings
    else:
        raise ValueError(f"지원하지 않는 형식: {path.suffix}")
    if headings == "llm":
        heading_fn = make_llm_headings(document_id, path, log=llm_log)
    elif headings != "rule":
        raise ValueError(f"headings는 'rule' 또는 'llm': {headings}")
    finalize(blocks, document_id, heading_fn=heading_fn, image_dir=image_dir)
    document = build_document(
        blocks,
        document_id,
        path.relative_to(project_root).as_posix(),
        metadata,
        reference_dir.relative_to(project_root).as_posix(),
    )
    if diagrams:
        document = apply_diagrams(document, log=diagram_log)
    return document
