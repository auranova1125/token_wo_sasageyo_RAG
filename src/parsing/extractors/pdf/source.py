"""PDF 원본을 한 번 열고 후처리에 필요한 블록과 위치 정보를 제공한다."""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from ...schemas import ExtractedBlock
from .extractor import extract_pdf
from .layout import pdf_lines
from .page_numbers import read_page_candidates
from .tables import page_tables


@dataclass
class PdfSource:
    """원본이 열린 동안 유효한 PDF 추출 결과."""

    document: pymupdf.Document
    blocks: list[ExtractedBlock]
    trace: dict
    bookmarks: list

    def pages(self) -> Iterator[tuple[int, PageGeometry, dict]]:
        """페이지별 좌표와 쪽번호 후보를 순서대로 읽어 메모리 사용을 제한한다."""
        for page in self.document:
            number = page.number + 1
            areas = self.trace[number]["areas"]
            geometry = read_page_geometry(page, areas)
            yield number, geometry, read_page_candidates(page, areas, geometry.lines)


def read_bookmarks(document):
    return [
        [level, title.strip(), page]
        for level, title, page in document.get_toc(simple=True)
    ]


def read_bookmarks_from_path(path):
    """단독 제목 검수에서 PDF 책갈피만 읽는다."""
    with pymupdf.open(path) as document:
        return read_bookmarks(document)


@contextmanager
def read_pdf(
    path: Path, image_dir: Path, document_id: str
) -> Generator[PdfSource, None, None]:
    """표 연결을 보류하고 셀 좌표와 책갈피를 보존한 원본 블록을 반환한다."""
    if image_dir.exists() and any(image_dir.iterdir()):
        raise FileExistsError(f"기존 이미지 폴더가 비어 있지 않습니다: {image_dir}")
    with pymupdf.open(path) as document:
        trace = {}
        blocks = extract_pdf(
            path,
            image_dir,
            document_id,
            trace=trace,
            capture_cell_sources=True,
            defer_table_join=True,
            document=document,
        )
        yield PdfSource(document, blocks, trace, read_bookmarks(document))


@dataclass
class PageGeometry:
    """한 페이지에서 읽은 글자·선·이미지·표 위치. 페이지 단위로 소비한다."""

    rect: pymupdf.Rect
    lines: list
    words: list
    drawings: list
    clusters: list
    images: list
    tables: list
    table_error: str | None


def read_image_placements(page):
    """이미지 배치 번호 검증용으로 원본 순서와 xref를 보존한다."""
    return list(page.get_image_info(xrefs=True))


def read_page_geometry(page, areas) -> PageGeometry:
    """읽기 영역별 벡터 묶음과 원본 좌표를 추출한다."""
    if page.rotation:
        raise ValueError("회전 페이지 좌표는 아직 검증되지 않았습니다.")
    lines = pdf_lines(page)
    drawings = page.get_drawings()
    clusters = [
        page.cluster_drawings(
            clip=pymupdf.Rect(area),
            drawings=drawings,
            x_tolerance=3.0,
            y_tolerance=3.0,
            final_filter=False,
        )
        for area in areas
    ]
    error = None
    try:
        tables = page_tables(page, lines)
    except Exception as exc:  # noqa: BLE001 - PyMuPDF 표 탐지 실패는 해당 페이지 검토 사유로 남긴다.
        tables = []
        error = f"{type(exc).__name__}: {exc}"
    return PageGeometry(
        rect=page.rect,
        lines=lines,
        words=page.get_text("words"),
        drawings=drawings,
        clusters=clusters,
        images=read_image_placements(page),
        tables=tables,
        table_error=error,
    )
