from pathlib import Path
import pymupdf
from parsing.pdf_processing_integration import prepare_pdf_blocks


def test_returns_intermediate_blocks_without_json(tmp_path):
    pdf_path = tmp_path / 'input.pdf'
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((70, 90), 'sample body')
    doc.save(pdf_path)
    doc.close()
    result = prepare_pdf_blocks(pdf_path, tmp_path / 'images', 'F000')
    assert any(block.get('text') == 'sample body' for block in result['blocks'])
    assert result['trace'][1]['areas']
    assert 'printed_pages' in result and 'review' in result
    assert not list(tmp_path.rglob('*.json'))


def test_pdf_diagram_keeps_markdown_in_output_conversion():
    from parsing.spec import block_content
    markdown = '| A | B |\n| --- | --- |\n| 조직 | 역할 |'
    block = {'type': 'table', 'kind': 'diagram', '_pdf_diagram_markdown': markdown}
    assert block_content(block) == markdown
