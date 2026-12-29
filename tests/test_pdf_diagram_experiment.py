"""PDF 다이어그램 후보 실험의 분류 및 렌더링 검증."""

import pymupdf
import pytest

from src.parsing.extractors.pdf.source import read_page_geometry
from src.parsing.postprocessing.pdf import diagrams as experiment


def candidate(shapes=2, links=1, reasons=None, kind="table 후보"):
    return {
        "벡터 bbox": (0, 0, 100, 100),
        "텍스트 상자": [{}] * shapes,
        "연결 단서": [{}] * links,
        "보류 사유": reasons or [],
        "분류": kind,
        "PNG bbox": (10, 10, 40, 40),
        "읽기 영역": (0, 0, 100, 100),
    }


def analyze(monkeypatch, row):
    monkeypatch.setattr(experiment, "td78_line_first_page", lambda *args: ([row], {}))
    doc = pymupdf.open()
    page = doc.new_page(width=100, height=100)
    geometry = read_page_geometry(page, [page.rect])
    results, _ = experiment.analyze_page(
        geometry, {"lines": [], "images": []}, "F000", 1
    )
    doc.close()
    return results[0]


def test_connected_shapes_are_diagram_even_without_images(monkeypatch):
    assert analyze(monkeypatch, candidate())["자동 분류"] == "diagram"
    assert (
        analyze(monkeypatch, candidate(reasons=["여러 표 후보와 겹침"]))["자동 분류"]
        == "diagram"
    )


def test_table_or_uncertain_not_overridden(monkeypatch):
    assert analyze(monkeypatch, candidate(links=0))["자동 분류"] == "table"
    assert (
        analyze(monkeypatch, candidate(reasons=["읽기 영역 대비 후보가 큼"]))[
            "자동 분류"
        ]
        == "판단 보류"
    )


def test_render_requires_diagram_and_does_not_write(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=100, height=100)
    row = candidate()
    row["자동 분류"] = "diagram"
    data = experiment.render_diagram_png(page, row)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert not list(tmp_path.iterdir())
    row["자동 분류"] = "table"
    with pytest.raises(ValueError):
        experiment.render_diagram_png(page, row)
    doc.close()
