"""PDF 파싱 테스트. RFP 내용 없이 즉석에서 만든 PDF만 쓴다."""
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.pdf_extract import extract_pdf


def draw_table(page, top, rows):
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            box = pymupdf.Rect(50 + 200 * c, top + 30 * r, 250 + 200 * c, top + 30 * (r + 1))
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
    assert [b["type"] for b in blocks] == ["text", "table", "text"]      # 머리말·쪽 번호는 빠진다
    table = blocks[1]
    assert (table["page"], table["page_end"], table["rows"]) == (1, 2, 3)   # 이어 붙이고 반복된 머리글은 버린다
    assert [c["text"] for c in table["cells"]] == ["No", "Name", "1", "A", "2", "B"]
