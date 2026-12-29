import hashlib
import io

import pymupdf
import pytest
from PIL import Image

from src.parsing.extractors.pdf import image_exclusions as exclusions
from src.parsing.extractors.pdf.extractor import extract_pdf


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _sample(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (30, 120, 200)).save(buf, format="PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=300)
    page.insert_text((30, 30), "First text")
    page.insert_image(pymupdf.Rect(30, 50, 70, 90), stream=buf.getvalue())
    page.insert_image(pymupdf.Rect(120, 50, 160, 90), stream=buf.getvalue())
    page.insert_text((30, 120), "Second text")
    path = tmp_path / "sample.pdf"
    doc.save(path)
    doc.close()
    with pymupdf.open(path) as pdf:
        imgs = pdf[0].get_image_info(xrefs=True)
        assert len(imgs) == 2 and imgs[0]["xref"] == imgs[1]["xref"]
        xref = imgs[0]["xref"]
        raw = pdf.extract_image(xref)["image"]
        entry = {
            "page": 1,
            "placement": 1,
            "xref": xref,
            "bbox": tuple(imgs[0]["bbox"]),
            "reason": "검증된 실험 배치",
        }
        group = {
            "pdf_sha256": _sha(path.read_bytes()),
            "objects": {xref: {"image_sha256": _sha(raw)}},
            "placements": [entry],
        }
    return path, group


def test_only_selected_placement_is_excluded_and_text_is_preserved(
    tmp_path, monkeypatch
):
    path, group = _sample(tmp_path)
    monkeypatch.setattr(exclusions, "EXCLUSIONS", {})
    before = extract_pdf(path, tmp_path / "before", "F001")
    monkeypatch.setattr(exclusions, "EXCLUSIONS", {"F001": group})
    trace = {}
    after = extract_pdf(path, tmp_path / "after", "F001", trace=trace)
    assert [b for b in before if b["type"] != "image"] == [
        b for b in after if b["type"] != "image"
    ]
    assert sum(b["type"] == "image" for b in before) == 2
    assert sum(b["type"] == "image" for b in after) == 1
    assert [x["excluded_by_rule"] for x in trace[1]["images"]] == [True, False]
    assert not any(b["type"] == "_excluded_image" for b in after)


def test_changed_pdf_fingerprint_preserves_images(tmp_path, monkeypatch):
    path, group = _sample(tmp_path)
    group["pdf_sha256"] = "0" * 64
    monkeypatch.setattr(exclusions, "EXCLUSIONS", {"F001": group})
    with pytest.warns(RuntimeWarning, match="PDF 지문"):
        after = extract_pdf(path, tmp_path / "output", "F001")
    assert sum(b["type"] == "image" for b in after) == 2


def test_changed_bbox_or_wrong_document_is_not_excluded(tmp_path, monkeypatch):
    path, group = _sample(tmp_path)
    entry = group["placements"][0]
    entry["bbox"] = (0, 0, 1, 1)
    monkeypatch.setattr(exclusions, "EXCLUSIONS", {"F001": group})
    with pytest.warns(RuntimeWarning, match="위치 또는 xref"):
        after = extract_pdf(path, tmp_path / "bbox", "F001")
    assert sum(b["type"] == "image" for b in after) == 2
    other = extract_pdf(path, tmp_path / "other", "F002")
    assert sum(b["type"] == "image" for b in other) == 2
