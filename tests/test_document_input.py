import json
from pathlib import Path

import pytest

from src.data_pipeline.document_input import load_documents, validate_document

SAMPLE = Path(__file__).resolve().parents[1] / "data/examples/parsed/F001.json"


@pytest.fixture
def document():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("document_id", ["F001", "F100", "F999"])
def test_document_ids_use_format_without_assuming_catalog_mapping(
    document, document_id
):
    document["document_id"] = document_id
    assert validate_document(document)["document_id"] == document_id


@pytest.mark.parametrize(
    "document_id",
    ["F01", "F0001", "f001", "001", "F１２３", "F001 ", "sample-rfp-001"],
)
def test_invalid_document_id_formats_are_rejected(document, document_id):
    document["document_id"] = document_id
    with pytest.raises(ValueError, match="document_id는 F와 세 자리 숫자"):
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
