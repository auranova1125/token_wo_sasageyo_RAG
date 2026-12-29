"""PDF 통합 경로의 합성 사례만 검사한다. 네트워크나 실제 문서는 사용하지 않는다."""

from contextlib import nullcontext
from io import BytesIO

import pymupdf
from PIL import Image

from src.data_pipeline.document_input import validate_document
from src.parsing.document_format import collect_document_errors
from src.parsing.document_parser import parse_document
from src.parsing.extractors.pdf.image_masks import (
    combine_pdf_image_mask,
    composite_png_on_white,
)
from src.parsing.extractors.pdf.source import PdfSource

META = {
    "notice_id": None,
    "notice_round": None,
    "project_name": "합성",
    "budget": None,
    "organization": ["합성기관"],
    "published_date": None,
    "bid_start_date": None,
    "bid_end_date": None,
    "summary": None,
    "file_format": "pdf",
    "file_name": "example.pdf",
}


def synthetic_pdf(tmp_path):
    folder = tmp_path / "data/raw/documents"
    folder.mkdir(parents=True)
    path = folder / "example.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 70), "sample body")
    image = Image.new("RGBA", (6, 6), (20, 80, 160, 255))
    image.putpixel((0, 0), (20, 80, 160, 0))
    stream = BytesIO()
    image.save(stream, format="PNG")
    page.insert_image(pymupdf.Rect(80, 120, 140, 180), stream=stream.getvalue())
    doc.save(path)
    doc.close()
    return path


def test_real_pdf_pipeline_validates_synthetic_document_without_external_calls(
    tmp_path, monkeypatch
):
    from src.parsing import model_requests

    def forbid(*a, **k):
        raise AssertionError("외부 모델 호출 금지")

    monkeypatch.setattr(model_requests, "request_structured_response", forbid)
    path = synthetic_pdf(tmp_path)
    images = tmp_path / "data/images"
    doc = parse_document(
        path,
        "F000",
        META,
        image_root=images,
        project_root=tmp_path,
        image_reference_root=images,
        headings="rule",
        diagrams=False,
        captions=False,
    )
    assert collect_document_errors(doc, image_directory=images / "F000") == []
    assert validate_document(doc) is doc
    picture = next(b for b in doc["blocks"] if b["type"] == "image")
    image = Image.open(images / "F000" / picture["content"])
    assert image.mode == "RGB" and image.getpixel((0, 0)) == (255, 255, 255)
    assert not list(tmp_path.rglob("*.json"))


def test_pdf_diagram_keeps_markdown_and_does_not_call_diagram_model(
    tmp_path, monkeypatch
):
    from src.parsing.diagrams import diagram_conversion

    path = synthetic_pdf(tmp_path)
    images = tmp_path / "data/images"
    markdown = "| 역할 | 내용 |\n| --- | --- |\n| 책임자 | 총괄 |"
    table = {
        "type": "diagram",
        "id": "1",
        "parent": None,
        "rows": 2,
        "cols": 2,
        "caption": "",
        "cells": [
            {
                "row": 0,
                "col": 0,
                "rowspan": 1,
                "colspan": 1,
                "text": "역할",
                "bg": None,
                "borders": None,
            },
            {
                "row": 0,
                "col": 1,
                "rowspan": 1,
                "colspan": 1,
                "text": "내용",
                "bg": None,
                "borders": None,
            },
            {
                "row": 1,
                "col": 0,
                "rowspan": 1,
                "colspan": 1,
                "text": "책임자",
                "bg": None,
                "borders": None,
            },
            {
                "row": 1,
                "col": 1,
                "rowspan": 1,
                "colspan": 1,
                "text": "총괄",
                "bg": None,
                "borders": None,
            },
        ],
        "has_children": False,
        "page": 1,
        "page_end": 1,
        "side_start": "전체",
        "side_end": "전체",
        "_pdf_diagram_markdown": markdown,
    }

    def prepare(path, image_dir, did):
        image_dir.mkdir(parents=True)
        return nullcontext(PdfSource([], [table], {}, []))

    monkeypatch.setattr("src.parsing.document_parser.read_pdf", prepare)
    monkeypatch.setattr(
        diagram_conversion,
        "resolve_diagram",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("PDF 도식은 모델 호출 금지")
        ),
    )
    doc = parse_document(
        path,
        "F000",
        META,
        image_root=images,
        project_root=tmp_path,
        image_reference_root=images,
        headings="rule",
        diagrams=True,
        captions=False,
    )
    block = next(b for b in doc["blocks"] if b["type"] == "diagram")
    assert block["content"] == markdown
    assert collect_document_errors(doc, image_directory=images / "F000") == []
    assert validate_document(doc) is doc


def test_pdf_existing_image_files_preserved_after_dedup(tmp_path, monkeypatch):

    path = synthetic_pdf(tmp_path)
    images = tmp_path / "data/images"

    def prepare(path, image_dir, did):
        image_dir.mkdir(parents=True)
        im = Image.new("RGB", (3, 3), "red")
        im.save(image_dir / "a.png")
        im.save(image_dir / "b.png")
        blocks = [
            {"type": "text", "text": "body", "page": 1, "page_end": 1},
            {
                "type": "image",
                "name": "a.png",
                "file": "a.png",
                "page": 1,
                "page_end": 1,
            },
            {
                "type": "image",
                "name": "b.png",
                "file": "b.png",
                "page": 1,
                "page_end": 1,
            },
        ]
        return nullcontext(PdfSource([], blocks, {}, []))

    monkeypatch.setattr("src.parsing.document_parser.read_pdf", prepare)
    doc = parse_document(
        path,
        "F000",
        META,
        image_root=images,
        project_root=tmp_path,
        image_reference_root=images,
        headings="rule",
        diagrams=False,
        captions=False,
    )
    assert (images / "F000/a.png").is_file() and (images / "F000/b.png").is_file()
    assert collect_document_errors(doc, image_directory=images / "F000") == []


def test_explicit_pdf_mask_white_png_matches_pdf_page():
    from PIL import ImageChops

    rgb = Image.new("RGB", (8, 8), (200, 30, 20))
    buf = BytesIO()
    rgb.save(buf, format="PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=80, height=80)
    xref = page.insert_image(pymupdf.Rect(0, 0, 80, 80), stream=buf.getvalue())
    mask = doc.get_new_xref()
    doc.update_object(
        mask,
        "<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ImageMask true /BitsPerComponent 1 >>",
    )
    doc.update_stream(mask, bytes([0xF0] * 8))
    doc.xref_set_key(xref, "Mask", f"{mask} 0 R")
    result = combine_pdf_image_mask(doc, xref)
    assert result["mask_kind"] == "Mask"
    white = (
        Image.open(BytesIO(composite_png_on_white(result["png"])))
        .convert("RGB")
        .resize((80, 80), Image.Resampling.NEAREST)
    )
    expected = Image.open(BytesIO(page.get_pixmap(alpha=False).tobytes("png"))).convert(
        "RGB"
    )
    assert ImageChops.difference(white, expected).getbbox() is None
    doc.close()


def test_white_composite_retains_fractional_alpha():
    source = Image.new("RGBA", (2, 1))
    source.putpixel((0, 0), (0, 0, 0, 0))
    source.putpixel((1, 0), (0, 0, 0, 128))
    buffer = BytesIO()
    source.save(buffer, format="PNG")
    result = Image.open(BytesIO(composite_png_on_white(buffer.getvalue())))
    assert result.mode == "RGB" and result.getpixel((0, 0)) == (255, 255, 255)
    assert result.getpixel((1, 0)) == (127, 127, 127)


def test_intermediate_export_keeps_section_image_and_physical_pages(tmp_path):
    import csv
    import json

    from src.parsing.document_input import METADATA_FIELDS
    from src.parsing.inspection.intermediate_export import export_intermediate

    synthetic_pdf(tmp_path)
    csv_path = tmp_path / "data/raw/data_list.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=METADATA_FIELDS)
        writer.writeheader()
        writer.writerow(
            {"파일명": "example.pdf", "파일형식": "pdf", "발주 기관": "합성기관"}
        )
    out = tmp_path / "data/experiments/intermediate/test"
    rows = export_intermediate(tmp_path, out, ["F000"])
    payload = json.loads((out / "parsed/F000.json").read_text(encoding="utf-8"))
    assert (
        payload["format"] == "pdf_intermediate_v2" and rows[0]["document_id"] == "F000"
    )
    ids = [b["block_id"] for b in payload["blocks"]]
    assert len(ids) == len(set(ids))
    block = next(b for b in payload["blocks"] if b["type"] == "image")
    assert block["page"] == 1 and "printed_page_start" in block and "section" in block
    assert (out / "images/F000" / block["content"]).is_file()
    assert not (tmp_path / "data/parsed/F000.json").exists()


def test_pdf_toc_roman_number_variants_match_only_unique_title(monkeypatch):
    from src.parsing.postprocessing.pdf import headings as h

    monkeypatch.setattr(h, "pdf_headings", lambda blocks: {})
    monkeypatch.setattr(
        h, "parse_toc", lambda blocks: [{"title": "Ⅱ. 현황 및 문제점", "level": 1}]
    )
    body = {
        "type": "text",
        "part": "body",
        "text": "II  현황 및 문제점",
        "page": 8,
        "page_end": 8,
    }
    info = h.pdf_headings_with_bookmarks([body], [])
    assert info["pdf_roman_matches"] == 1
    assert body["heading_text"] == "II  현황 및 문제점" and body["heading_level"] == 1
    repeated = [
        {"type": "text", "part": "body", "text": "II 현황 및 문제점"} for _ in range(2)
    ]
    assert h.pdf_headings_with_bookmarks(repeated, [])["pdf_roman_matches"] == 0
    assert all("heading_level" not in b for b in repeated)


def test_data_pipeline_document_id_range_and_optional_image_path():
    from copy import deepcopy

    import pytest

    from src.data_pipeline.document_input import validate_document

    base = {
        "document_id": "F099",
        "source_path": "data/raw/documents/example.pdf",
        "metadata": deepcopy(META),
        "blocks": [
            {
                "block_id": "F099-image",
                "type": "image",
                "content": "a.png",
                "position": {"image_path": "다른-참고값"},
                "attributes": {"generated_image_caption": ""},
            }
        ],
    }
    assert validate_document(base) is base
    base["blocks"][0]["position"].pop("image_path")
    assert validate_document(base) is base
    base["document_id"] = "F100"
    with pytest.raises(ValueError, match="F000~F099"):
        validate_document(base)


def test_data_pipeline_image_filename_is_not_a_path():
    import pytest

    from src.data_pipeline.document_input import validate_image_filename

    validate_image_filename("a.png")
    for filename in (
        "",
        "..",
        ".",
        "data/images/a.png",
        r"C:\images\a.png",
        "a\x00.png",
    ):
        with pytest.raises(ValueError):
            validate_image_filename(filename)
