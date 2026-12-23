import json
from pathlib import Path

import pytest

from src.data_pipeline.document_input import load_documents, validate_document

SAMPLE = Path(__file__).resolve().parents[1] / "data/examples/parsed/F001.json"


@pytest.fixture
def document():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("document_id", ["F000", "F001", "F099"])
def test_document_ids_use_agreed_range_without_assuming_catalog_mapping(
    document, document_id
):
    document["document_id"] = document_id
    assert validate_document(document)["document_id"] == document_id


@pytest.mark.parametrize(
    "document_id",
    [
        "F100",
        "F999",
        "F01",
        "F0001",
        "f001",
        "001",
        "F１２３",
        "F001 ",
        "sample-rfp-001",
    ],
)
def test_invalid_document_id_formats_are_rejected(document, document_id):
    document["document_id"] = document_id
    with pytest.raises(ValueError, match="F000~F099"):
        validate_document(document)


def test_filename_must_match_document_id(document, tmp_path):
    path = tmp_path / "F002.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="기대 파일명: F001.json"):
        load_documents(path)


def test_matching_filename_keeps_the_parsed_content(document, tmp_path):
    path = tmp_path / "F001.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert load_documents(path) == [document]


@pytest.mark.parametrize("filename", ["image-001.png", "시스템 구성도.jpg"])
def test_image_content_accepts_filename_without_resolving_a_file(
    document, caplog, filename
):
    image = next(block for block in document["blocks"] if block["type"] == "image")
    image["content"] = filename
    image["position"]["image_path"] = "different/unused-image.png"
    assert validate_document(document) is document
    assert not caplog.records


@pytest.mark.parametrize(
    "filename",
    [
        "",
        " ",
        ".",
        "..",
        "../image.png",
        "images/image.png",
        "/tmp/image.png",
        r"C:\images\image.png",
    ],
)
def test_invalid_image_filename_is_logged_without_losing_other_blocks(
    document, caplog, filename
):
    image = next(block for block in document["blocks"] if block["type"] == "image")
    image["content"] = filename
    assert validate_document(document) is document
    event = json.loads(caplog.records[-1].getMessage())
    assert event["event"] == "image_validation_failed"
    assert event["reason"] == "invalid_image_filename"
    assert event["block_id"] == image["block_id"]
