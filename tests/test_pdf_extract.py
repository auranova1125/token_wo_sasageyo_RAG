"""PDF 파싱 테스트. RFP 내용 없이 즉석에서 만든 PDF만 쓴다."""

import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.extractors.pdf_extractor import extract_pdf
from parsing.extractors.pdf_tables import (
    append_table,
    drop_spacer_rows,
    fit_columns,
    same_table,
)
from parsing.postprocessing.table_processing import to_grid


def draw_table(page, top, rows):
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            box = pymupdf.Rect(
                50 + 200 * c, top + 30 * r, 250 + 200 * c, top + 30 * (r + 1)
            )
            page.draw_rect(box)
            page.insert_text((box.x0 + 5, box.y0 + 20), text)


def test_table_over_pages_and_header(tmp_path):
    pdf = pymupdf.open()
    for no in range(1, 4):
        page = pdf.new_page()
        page.insert_text((50, 40), "Repeated header")
        page.insert_text((280, 820), f"- {no} -")
        if no == 1:
            page.insert_text((50, 200), "Before table")
            draw_table(page, 700, [["No", "Name"], ["1", "A"]])
        elif no == 2:
            draw_table(page, 110, [["No", "Name"], ["2", "B"]])
            page.insert_text((50, 400), "After table")
    pdf.save(tmp_path / "x.pdf")

    blocks = extract_pdf(tmp_path / "x.pdf", tmp_path / "img", "F000")
    assert [b["type"] for b in blocks] == [
        "text",
        "table",
        "text",
    ]  # 머리말·쪽 번호는 빠진다
    table = blocks[1]
    assert (table["page"], table["page_end"], table["rows"]) == (
        1,
        2,
        3,
    )  # 이어 붙이고 반복된 머리글은 버린다
    assert [c["text"] for c in table["cells"]] == ["No", "Name", "1", "A", "2", "B"]


def pages_of_tables(tmp_path, *pages):
    """쪽마다 (맨 위 y, 줄 목록)인 표 하나씩을 그린 PDF를 읽어, 표마다 펼친 줄 목록을 돌려준다."""
    pdf = pymupdf.open()
    for top, rows in pages:
        draw_table(pdf.new_page(), top, rows)
    pdf.save(tmp_path / "x.pdf")
    return [
        to_grid(b) for b in extract_pdf(tmp_path / "x.pdf", tmp_path / "img", "F000")
    ]


def test_next_form_on_next_page_is_another_table(tmp_path):
    first = [["ReqNo", "SFR-1"], ["Name", "A"], ["Detail", "a"]]
    second = [["ReqNo", "SFR-2"], ["Name", "B"], ["Detail", "b"]]
    assert pages_of_tables(tmp_path, (700, first), (110, second)) == [first, second]
    # 첫 줄이 똑같아도("분류 | 기능") 둘째 줄 이름까지 다시 나오면 새 표다. 머리글로 보고 지우면 안 된다
    first, second = [[["Class", "Func"], *t] for t in (first, second)]
    assert pages_of_tables(tmp_path, (700, first), (110, second)) == [first, second]


def test_cut_row_and_next_form_in_one_grid(tmp_path):
    # 앞 요구사항의 남은 줄과 다음 요구사항이 다음 쪽에서 한 표로 붙어 읽힌다
    first = [["ReqNo", "SFR-1"], ["Name", "A"], ["Detail", "a1"]]
    second = [["", "a2"], ["ReqNo", "SFR-2"], ["Name", "B"]]
    assert pages_of_tables(tmp_path, (700, first), (110, second)) == [
        first + [["Detail", "a2"]],
        [["ReqNo", "SFR-2"], ["Name", "B"]],
    ]


def part(xs, *cells):
    keys = ("row", "col", "rowspan", "colspan", "text")
    cells = [dict(zip(keys, c)) for c in cells]
    return {
        "xs": xs,
        "cols": len(xs) - 1,
        "rows": max(c["row"] + c["rowspan"] for c in cells),
        "cells": cells,
    }


def test_pages_with_different_column_count():
    a = part([70, 147, 521], (0, 0, 1, 1, "ReqNo"), (0, 1, 1, 1, "SFR-1"))
    b = part(
        [70, 109, 147, 521],
        (0, 0, 1, 1, "Detail"),
        (0, 1, 1, 1, "Def"),
        (0, 2, 1, 1, "a"),
    )
    assert same_table(a, b) and same_table(b, a)
    fit_columns(a, b["xs"])
    append_table(a, b, 2)
    assert to_grid(a) == [["ReqNo", "ReqNo", "SFR-1"], ["Detail", "Def", "a"]]
    assert not same_table(part([70, 521], (0, 0, 1, 1, "box")), b)  # 한 칸짜리 상자
    assert not same_table(part([70, 200, 521], (0, 0, 1, 2, "x")), b)  # 세로선이 다름


def test_cut_labels_are_filled_but_empty_values_stay():
    a = part(
        [0, 50, 100, 200],
        (0, 0, 1, 1, "Detail"),
        (0, 1, 1, 1, "Body"),
        (0, 2, 1, 1, "a1"),
    )
    append_table(
        a, part(a["xs"], (0, 0, 1, 1, ""), (0, 1, 1, 1, ""), (0, 2, 1, 1, "a2")), 2
    )
    assert to_grid(a) == [["Detail", "Body", "a1"], ["Detail", "Body", "a2"]]
    append_table(
        a, part(a["xs"], (0, 0, 1, 1, "Etc"), (0, 1, 1, 1, ""), (0, 2, 1, 1, "")), 3
    )
    assert to_grid(a)[-1] == ["Etc", "", ""]


def test_only_thin_empty_rows_are_dropped():
    t = part(
        [0, 50, 100],
        (0, 0, 1, 1, ""),
        (0, 1, 1, 1, ""),
        (1, 0, 3, 1, "A"),
        (1, 1, 1, 1, "a"),
        (2, 1, 1, 1, ""),
        (3, 1, 1, 1, "b"),
        (4, 0, 1, 1, ""),
        (4, 1, 1, 1, ""),
    )
    t["rows"] = drop_spacer_rows(
        t["cells"], [0, 5, 25, 30, 50, 70]
    )  # 5pt 빈 줄 2개, 20pt 빈 줄 1개
    assert to_grid(t) == [["A", "a"], ["A", "b"], ["", ""]]


def test_split_columns_handles_one_sided_and_crossing_objects():
    from parsing.extractors.pdf_layout import split_columns

    class Page:
        rect = pymupdf.Rect(0, 0, 200, 100)
        def __init__(self, images=(), drawings=()):
            self.images, self.drawings = images, drawings
        def get_image_info(self, xrefs=True):
            return [{"bbox": b} for b in self.images]
        def get_drawings(self):
            return [{"rect": pymupdf.Rect(b)} for b in self.drawings]

    left = [{"box": pymupdf.Rect(10, 10, 90, 30)}]
    assert len(split_columns(Page(), left, [])) == 2
    assert len(split_columns(Page(), [], [])) == 2
    assert len(split_columns(Page(), [{"box": pymupdf.Rect(90, 10, 110, 30)}], [])) == 1
    assert len(split_columns(Page(), left, [(pymupdf.Rect(90, 10, 110, 30), {})])) == 1
    assert len(split_columns(Page(images=[(90, 10, 110, 30)]), left, [])) == 1
    assert len(split_columns(Page(drawings=[(90, 10, 110, 30)]), left, [])) == 1
    portrait = Page()
    portrait.rect = pymupdf.Rect(0, 0, 100, 200)
    assert len(split_columns(portrait, left, [])) == 1
