import json
from copy import deepcopy
from pathlib import Path

import pytest

from src.data_pipeline.document_input import load_documents, validate_document

SAMPLE = (
    Path(__file__).resolve().parents[1] / "data/synthetic_examples/parsed/F001.json"
)


@pytest.fixture
def document():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("organizations", [["기관A"], ["기관A", "기관B"], None])
def test_organization_accepts_names_as_list_or_null(document, organizations):
    document["metadata"]["organization"] = organizations
    assert validate_document(document)["metadata"]["organization"] == organizations


@pytest.mark.parametrize("organizations", ["기관A", [], [""], ["  "], [123]])
def test_organization_rejects_invalid_names_or_container(document, organizations):
    document["metadata"]["organization"] = organizations
    with pytest.raises(ValueError, match="organization"):
        validate_document(document)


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


def test_directory_loads_nested_json_in_path_order_and_ignores_other_files(
    document, tmp_path
):
    nested = tmp_path / "nested"
    nested.mkdir()
    second = deepcopy(document)
    second["document_id"] = "F000"
    (nested / "F000.json").write_text(json.dumps(second), encoding="utf-8")
    (tmp_path / "F001.json").write_text(json.dumps(document), encoding="utf-8")
    (tmp_path / "notes.txt").write_text("JSON이 아닌 파일", encoding="utf-8")

    assert load_documents(tmp_path) == [document, second]


def test_empty_directory_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="JSON 파일이 없습니다"):
        load_documents(tmp_path)


def test_duplicate_document_ids_in_subdirectories_are_rejected(document, tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    for folder in (tmp_path, nested):
        (folder / "F001.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="중복된 document_id: F001"):
        load_documents(tmp_path)


def test_invalid_nested_file_is_identified_in_log(document, tmp_path, caplog):
    (tmp_path / "F001.json").write_text(json.dumps(document), encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    path = nested / "F002.json"
    path.write_text("잘못된 JSON", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        load_documents(tmp_path)
    event = caplog.records[-1].event_payload
    assert event["event"] == "document_load_failed"
    assert event["input_path"] == path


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
    event = caplog.records[-1].event_payload
    assert event["event"] == "image_validation_failed"
    assert event["reason"] == "invalid_image_filename"
    assert event["block_id"] == image["block_id"]


@pytest.mark.parametrize(
    ("caption", "logged"), [("", False), (" ", True), (None, True)]
)
def test_only_empty_string_caption_is_accepted_as_intentional(
    document, caplog, caption, logged
):
    image = next(block for block in document["blocks"] if block["type"] == "image")
    image["attributes"]["generated_image_caption"] = caption
    assert validate_document(document) is document
    reasons = [record.event_payload["reason"] for record in caplog.records]
    assert reasons == (["invalid_generated_image_caption"] if logged else [])
