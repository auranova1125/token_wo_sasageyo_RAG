"""PDF 인쇄 쪽번호와 읽기 면 연결 테스트."""
import sys
from pathlib import Path
import pymupdf
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from parsing.pdf_page_numbers import number_candidates, printed_page_range
from parsing.spec import METADATA_FIELDS, to_spec, validate
from parsing.common_rules import finalize
from data_pipeline.document_input import validate_document


def test_number_candidates_respects_reading_side():
    doc=pymupdf.open(); page=doc.new_page(width=600,height=300)
    page.insert_text((100,285),'- 106 -'); page.insert_text((400,285),'- 107 -')
    from parsing.pdf_extract import pdf_lines
    lines=pdf_lines(page)
    assert number_candidates(page,(0,0,300,300),lines)['인쇄 쪽번호']==106
    assert number_candidates(page,(300,0,600,300),lines)['인쇄 쪽번호']==107
    doc.close()


def block(page,side,end=None,end_side=None):
    return {'type':'text','text':'본문','part':'body','page':page,'page_end':end or page,
            'side_start':side,'side_end':end_side or side}


def test_printed_range_and_missing_boundaries():
    lookup=printed_page_range({(55,'왼쪽'):106,(55,'오른쪽'):107,(56,'전체'):None})
    assert lookup([block(55,'왼쪽',55,'오른쪽')])=={'page_start':106,'page_end':107}
    assert lookup([block(55,'오른쪽',56,'전체')])=={'page_start':107,'page_end':None}
    assert lookup([block(56,'전체')])=={'page_start':None,'page_end':None}
    with pytest.warns(RuntimeWarning):
        assert lookup([block(56,'전체',55,'오른쪽')])=={'page_start':None,'page_end':None}
    with pytest.warns(RuntimeWarning):
        assert printed_page_range({(1,'전체'):12,(2,'전체'):1})([block(1,'전체',2)])=={'page_start':None,'page_end':None}


def test_pdf_conversion_keeps_hwp_default_and_validates():
    meta={name:None for name,_ in METADATA_FIELDS.values()}
    blocks=[block(55,'왼쪽',55,'오른쪽')]
    pdf=to_spec(blocks,'F000','data/raw/documents/a.pdf',meta,page_range_fn=printed_page_range({(55,'왼쪽'):106,(55,'오른쪽'):107}))
    hwp=to_spec(blocks,'F000','data/raw/documents/a.hwp',meta)
    assert (pdf['blocks'][0]['position']['page_start'],pdf['blocks'][0]['position']['page_end'])==(106,107)
    assert (hwp['blocks'][0]['position']['page_start'],hwp['blocks'][0]['position']['page_end'])==(55,55)
    assert validate(pdf)==[]
    assert validate_document(pdf)['document_id']=='F000'
    partial=to_spec(blocks,'F000','data/raw/documents/a.pdf',meta,page_range_fn=printed_page_range({(55,'왼쪽'):106}))
    assert partial['blocks'][0]['position']['page_end'] is None
    assert validate(partial)==[]
    assert validate_document(partial)['document_id']=='F000'


def test_layout_table_preserves_sides(monkeypatch):
    import parsing.common_rules as common
    table={'type':'table','id':'1','parent':None,'rows':1,'cols':1,'caption':'','kind':'layout',
           'cells':[{'row':0,'col':0,'rowspan':1,'colspan':1,'text':'제목'}],
           'page':55,'page_end':55,'side_start':'왼쪽','side_end':'오른쪽'}
    monkeypatch.setattr(common,'classify_table',lambda b: ('layout',{}))
    monkeypatch.setattr(common,'merge_thin_rows',lambda b: 0)
    monkeypatch.setattr(common,'drop_empty_grid_lines',lambda b: 0)
    blocks=[table]
    finalize(blocks,'F000')
    assert blocks[0]['type']=='text'
    assert (blocks[0]['side_start'],blocks[0]['side_end'])==('왼쪽','오른쪽')
