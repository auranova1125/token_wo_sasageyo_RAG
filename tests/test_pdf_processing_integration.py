import pymupdf

from src.parsing.extractors.pdf.source import read_pdf
from src.parsing.postprocessing.pdf.blocks import prepare_pdf_blocks


def test_returns_intermediate_blocks_without_json(tmp_path):
    pdf_path = tmp_path / "input.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((70, 90), "sample body")
    doc.save(pdf_path)
    doc.close()
    with read_pdf(pdf_path, tmp_path / "images", "F000") as source:
        result = prepare_pdf_blocks(source, "F000")
    assert any(block.get("text") == "sample body" for block in result["blocks"])
    assert result["trace"][1]["areas"]
    assert "printed_pages" in result and "review" in result
    assert not list(tmp_path.rglob("*.json"))


def test_pdf_diagram_keeps_markdown_in_output_conversion():
    from src.parsing.block_text_conversion import convert_block_text

    markdown = "| A | B |\n| --- | --- |\n| 조직 | 역할 |"
    block = {"type": "table", "kind": "diagram", "_pdf_diagram_markdown": markdown}
    assert convert_block_text(block) == markdown
