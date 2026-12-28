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
