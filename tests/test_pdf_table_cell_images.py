"""표 셀 이미지와 원본 배치 중복 처리 테스트."""

import copy
from io import BytesIO

import pymupdf
import pytest
from PIL import Image

from src.parsing.extractors.pdf.extractor import extract_pdf
from src.parsing.postprocessing.pdf.table_cell_images import (
    apply_cell_image_plans,
    build_block_cell_image_plan,
)


def png():
    stream = BytesIO()
    Image.new("RGB", (16, 16), (0, 100, 180)).save(stream, format="PNG")
    return stream.getvalue()


def draw_grid(page, x, y, w=200, h=100):
    for xx in (x, x + w / 2, x + w):
        page.draw_line((xx, y), (xx, y + h))
    for yy in (y, y + h / 2, y + h):
        page.draw_line((x, yy), (x + w, yy))
    for dx, dy, text in [(10, 20, "A"), (110, 20, "B"), (10, 70, "C"), (110, 70, "D")]:
        page.insert_text((x + dx, y + dy), text)


def test_cross_cell_clipping_and_other_placement_is_preserved(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=400)
    draw_grid(page, 50, 100)
    xref = page.insert_image(
        pymupdf.Rect(40, 125, 160, 145), stream=png(), keep_proportion=False
    )
    page.insert_image(pymupdf.Rect(20, 260, 80, 300), xref=xref)
    source = tmp_path / "source.pdf"
    doc.save(source)
    doc.close()
    trace = {}
    image_dir = tmp_path / "images"
    blocks = extract_pdf(
        source, image_dir, "F000", trace=trace, capture_cell_sources=True
    )
    before = copy.deepcopy(blocks)
    order = next(i for i, b in enumerate(blocks, 1) if b["type"] == "table")
    with pymupdf.open(source) as pdf:
        plan = build_block_cell_image_plan(
            pdf, "F000", order, blocks[order - 1], trace, table_kind="data"
        )
    result = apply_cell_image_plans(blocks, [(order, plan)], trace)
    assert blocks == before
    assert len(plan["crops"]) == 2 and plan["exclude_placements"] == [(1, 1, xref)]
    assert all(c["png"].startswith(b"\x89PNG") for c in plan["crops"])
    assert {c["bbox"] for c in plan["crops"]} == {
        (50.0, 100.0, 150.0, 150.0),
        (150.0, 100.0, 250.0, 150.0),
    }
    assert result["removed_image_block_orders"] == [2]
    assert len([b for b in result["blocks"] if b["type"] == "image"]) == 3
    assert any(b.get("file") == f"F000_p001_{xref}.png" for b in result["blocks"])
    assert (image_dir / f"F000_p001_{xref}.png").is_file()
    table = next(b for b in result["blocks"] if b["type"] == "table")
    assert sum("[그림:" in c["text"] for c in table["cells"]) == 2
    assert result["source_files_deleted"] is False


def test_excluded_image_never_creates_cell_crop(tmp_path, monkeypatch):
    from src.parsing.extractors.pdf import extractor as pdf_extract

    doc = pymupdf.open()
    page = doc.new_page(width=300, height=400)
    draw_grid(page, 50, 100)
    page.insert_image(pymupdf.Rect(60, 125, 90, 145), stream=png())
    source = tmp_path / "source.pdf"
    doc.save(source)
    doc.close()
    trace = {}
    monkeypatch.setattr(pdf_extract, "exclusion_reason", lambda *args: "test exclusion")
    blocks = extract_pdf(
        source, tmp_path / "images", "F000", trace=trace, capture_cell_sources=True
    )
    order = next(i for i, b in enumerate(blocks, 1) if b["type"] == "table")
    with pymupdf.open(source) as pdf:
        plan = build_block_cell_image_plan(
            pdf, "F000", order, blocks[order - 1], trace, table_kind="data"
        )
    assert not plan["crops"] and not plan["exclude_placements"]


@pytest.mark.parametrize("image_page", [1, 2])
def test_cell_sources_preserved_for_table_joined_across_pages(tmp_path, image_page):
    doc = pymupdf.open()
    for n, top in [(1, 700), (2, 110)]:
        page = doc.new_page()
        for row, values in enumerate([["No", "Name"], [str(n), "Value"]]):
            for col, text in enumerate(values):
                b = pymupdf.Rect(
                    50 + 200 * col,
                    top + 30 * row,
                    250 + 200 * col,
                    top + 30 * (row + 1),
                )
                page.draw_rect(b)
                page.insert_text((b.x0 + 5, b.y0 + 20), text)
        if n == image_page:
            page.insert_image(pymupdf.Rect(275, top + 35, 295, top + 55), stream=png())
    source = tmp_path / "source.pdf"
    doc.save(source)
    doc.close()
    trace = {}
    blocks = extract_pdf(
        source, tmp_path / "images", "F000", trace=trace, capture_cell_sources=True
    )
    order = next(i for i, b in enumerate(blocks, 1) if b["type"] == "table")
    table = blocks[order - 1]
    assert (table["page"], table["page_end"]) == (1, 2)
    assert {s["page"] for c in table["cells"] for s in c["_sources"]} == {1, 2}
    with pymupdf.open(source) as pdf:
        plan = build_block_cell_image_plan(
            pdf, "F000", order, table, trace, table_kind="data"
        )
    result = apply_cell_image_plans(blocks, [(order, plan)], trace)
    output = next(b for b in result["blocks"] if b["type"] == "table")
    assert (output["page"], output["page_end"]) == (1, 2)
    assert plan["crops"] and all(crop["page"] == image_page for crop in plan["crops"])


def test_non_table_and_changed_table_are_rejected(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=400)
    draw_grid(page, 50, 100)
    page.insert_image(pymupdf.Rect(60, 125, 90, 145), stream=png())
    source = tmp_path / "source.pdf"
    doc.save(source)
    doc.close()
    trace = {}
    blocks = extract_pdf(
        source, tmp_path / "images", "F000", trace=trace, capture_cell_sources=True
    )
    order = next(i for i, b in enumerate(blocks, 1) if b["type"] == "table")
    with pymupdf.open(source) as pdf:
        with pytest.raises(ValueError, match="일반 표"):
            build_block_cell_image_plan(
                pdf, "F000", order, blocks[order - 1], trace, table_kind="diagram"
            )
        plan = build_block_cell_image_plan(
            pdf, "F000", order, blocks[order - 1], trace, table_kind="data"
        )
    changed = copy.deepcopy(blocks)
    changed[order - 1]["cells"][0]["text"] = "changed"
    with pytest.raises(ValueError, match="셀 구조"):
        apply_cell_image_plans(changed, [(order, plan)], trace)


def test_table_not_joined_through_unrelated_or_ambiguous_images():
    from src.parsing.extractors.pdf.extractor import _previous_table_through_cell_images

    table = {
        "type": "table",
        "cells": [
            {"_sources": [{"page": 1, "side": "전체", "bbox": (50, 100, 150, 150)}]}
        ],
    }
    image = {
        "type": "image",
        "file": "F000_p001_16.png",
        "page": 1,
        "side_start": "전체",
    }
    outside = {"xref": 16, "bbox": (180, 200, 200, 220)}
    inside = {"xref": 16, "bbox": (60, 110, 80, 130)}
    assert _previous_table_through_cell_images([table, image], [[outside]]) is image
    assert _previous_table_through_cell_images([table, image], [[inside]]) is table
    assert (
        _previous_table_through_cell_images([table, image], [[inside, outside]])
        is image
    )


@pytest.mark.parametrize("image_page", [1, 2])
def test_deferred_join_occurs_after_cell_image_connection(tmp_path, image_page):
    from src.parsing.postprocessing.pdf.table_join import join_pdf_tables

    doc = pymupdf.open()
    for n, top in [(1, 700), (2, 110)]:
        page = doc.new_page()
        for row, values in enumerate([["No", "Name"], [str(n), "Value"]]):
            for col, text in enumerate(values):
                b = pymupdf.Rect(
                    50 + 200 * col,
                    top + 30 * row,
                    250 + 200 * col,
                    top + 30 * (row + 1),
                )
                page.draw_rect(b)
                page.insert_text((b.x0 + 5, b.y0 + 20), text)
        if n == image_page:
            page.insert_image(pymupdf.Rect(275, top + 35, 295, top + 55), stream=png())
    source = tmp_path / "source.pdf"
    doc.save(source)
    doc.close()
    trace = {}
    blocks = extract_pdf(
        source,
        tmp_path / "images",
        "F000",
        trace=trace,
        capture_cell_sources=True,
        defer_table_join=True,
    )
    for order, block in enumerate(blocks, 1):
        if block["type"] == "table":
            block["_source_table_orders"] = [order]
    tables = [(i, b) for i, b in enumerate(blocks, 1) if b["type"] == "table"]
    assert len(tables) == 2
    order, table = next((i, b) for i, b in tables if b["page"] == image_page)
    with pymupdf.open(source) as pdf:
        plan = build_block_cell_image_plan(
            pdf, "F000", order, table, trace, table_kind="data"
        )
    linked = apply_cell_image_plans(blocks, [(order, plan)], trace)["blocks"]
    joined = join_pdf_tables(linked, trace)
    final = [b for b in joined if b["type"] == "table"]
    assert len(final) == 1 and (final[0]["page"], final[0]["page_end"]) == (1, 2)
    assert any("[그림:" in c["text"] for c in final[0]["cells"])
    assert {s["page"] for c in final[0]["cells"] for s in c["_sources"]} == {1, 2}
