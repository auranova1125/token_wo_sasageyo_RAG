"""PDF /SMask 합성 실험의 회귀 테스트."""
import sys
from io import BytesIO
from pathlib import Path
import pymupdf
import pytest
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from parsing.pdf_image_masks import combine_pdf_image_mask


def make_pdf(tmp_path, transparent):
    rgba=Image.new('RGBA',(4,3),(20,80,160,255))
    if transparent:rgba.putpixel((0,0),(20,80,160,0))
    buffer=BytesIO();rgba.save(buffer,format='PNG')
    doc=pymupdf.open();page=doc.new_page();xref=page.insert_image(pymupdf.Rect(10,10,90,70),stream=buffer.getvalue())
    return doc,xref


def test_soft_mask_combines_alpha(tmp_path):
    doc,xref=make_pdf(tmp_path,True)
    result=combine_pdf_image_mask(doc,xref)
    assert result['mask_xref'] is not None
    assert result['image_size']==result['output_size']==(4,3)
    assert result['alpha_range']==(0,255)
    assert Image.open(BytesIO(result['png'])).getpixel((0,0))[3]==0
    doc.close()


def test_without_mask_returns_image(tmp_path):
    doc=pymupdf.open();page=doc.new_page();rgb=Image.new('RGB',(3,2),'red');buffer=BytesIO();rgb.save(buffer,format='PNG')
    xref=page.insert_image(pymupdf.Rect(10,10,50,50),stream=buffer.getvalue())
    result=combine_pdf_image_mask(doc,xref)
    assert result['mask_xref'] is None and result['alpha_range']==(255,255)
    assert result['output_size']==(3,2)
    doc.close()


def test_rejects_non_image_object():
    doc=pymupdf.open();page=doc.new_page()
    with pytest.raises(ValueError):combine_pdf_image_mask(doc,page.xref)
    doc.close()


def test_parser_saves_masked_png_and_unmasked_original(tmp_path):
    from parsing.pdf_extract import extract_pdf
    from parsing.spec import METADATA_FIELDS, to_spec, validate
    doc=pymupdf.open();page=doc.new_page()
    rgba=Image.new('RGBA',(4,3),(20,80,160,255));rgba.putpixel((0,0),(20,80,160,0))
    buf=BytesIO();rgba.save(buf,format='PNG');page.insert_image(pymupdf.Rect(20,100,80,150),stream=buf.getvalue())
    rgb=Image.new('RGB',(3,2),'red');buf=BytesIO();rgb.save(buf,format='JPEG');page.insert_image(pymupdf.Rect(100,100,160,150),stream=buf.getvalue())
    path=tmp_path/'test.pdf';doc.save(path);doc.close()
    image_dir=tmp_path/'images';blocks=extract_pdf(path,image_dir,'F000');images=[b for b in blocks if b['type']=='image']
    assert len(images)==2
    masked=next(b for b in images if b['file'].endswith('.png'))
    unmasked=next(b for b in images if b['file'].endswith('.jpeg'))
    assert Image.open(image_dir/masked['file']).getpixel((0,0))[3]==0
    assert (image_dir/unmasked['file']).is_file()
    meta={name:None for name,_ in METADATA_FIELDS.values()}
    spec=to_spec([{**b,'part':'body'} for b in images],'F000','data/raw/documents/a.pdf',meta)
    assert [b['content'] for b in spec['blocks']]==[b['file'] for b in images]
    assert validate(spec)==[]


def test_parser_excluded_masked_image_is_not_saved(tmp_path,monkeypatch):
    from parsing import pdf_extract
    doc,xref=make_pdf(tmp_path,True);path=tmp_path/'test.pdf';doc.save(path);doc.close()
    monkeypatch.setattr(pdf_extract,'exclusion_reason',lambda *args: 'test exclusion')
    blocks=pdf_extract.extract_pdf(path,tmp_path/'images','F000')
    assert not any(b['type']=='image' for b in blocks)
    assert not list((tmp_path/'images').iterdir())


def test_parser_mask_failure_identifies_location(tmp_path,monkeypatch):
    from parsing import pdf_extract
    doc,xref=make_pdf(tmp_path,True);path=tmp_path/'test.pdf';doc.save(path);doc.close()
    def fail(*args):raise ValueError('test mask failure')
    monkeypatch.setattr(pdf_extract,'combine_pdf_image_mask',fail)
    with pytest.raises(RuntimeError,match=rf'F000, 물리 페이지 1, 배치 1, xref {xref}.*test mask failure'):
        pdf_extract.extract_pdf(path,tmp_path/'images','F000')
