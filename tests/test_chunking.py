from copy import deepcopy
from pathlib import Path

import pytest

from src.chunking import chunk_document
from src.document_input import load_parsed_document

SAMPLE = Path(__file__).parent / "fixtures/parsed_document.json"


def test_sample_chunks_keep_order_source_formatting_and_reproducible_ids():
    document = load_parsed_document(SAMPLE)
    before = deepcopy(document)
    chunks = chunk_document(document)
    assert [c["type"] for c in chunks] == ["text", "table", "diagram"]
    assert len({c["chunk_id"] for c in chunks}) == 3
    assert chunks == chunk_document(document)
    assert document == before
    for block, chunk in zip(document["blocks"], chunks):
        assert chunk["document_id"] == document["document_id"]
        assert chunk["block_id"] == block["block_id"]
        assert chunk["source_path"] == document["source_path"]
        assert chunk["source"] == block["source"]
        assert chunk["metadata"] == document["metadata"]
        assert chunk["attributes"] == block["attributes"]
    assert chunks[1]["attributes"]["cells"][3]["rowspan"] == 2
    assert chunks[2]["source"]["page_start"] is None
    chunks[1]["attributes"]["cells"][3]["text"] = "변경"
    assert document == before


def test_long_korean_body_splits_with_overlap_without_losing_content():
    document = load_parsed_document(SAMPLE)
    text = "".join(chr(0xAC00 + i) for i in range(4000))
    document["blocks"] = [document["blocks"][0]]
    document["blocks"][0]["text"] = text
    chunks = chunk_document(document)
    assert len(chunks) == 3
    assert all(len(c["text"]) <= 1500 for c in chunks)
    assert [c["chunk_index"] for c in chunks] == [0, 1, 2]
    assert chunks[0]["text"][-150:] == chunks[1]["text"][:150]
    recovered = chunks[0]["text"] + "".join(c["text"][150:] for c in chunks[1:])
    assert recovered == text
    assert all(c["block_id"] == "text-001" for c in chunks)


def test_large_tables_and_diagrams_are_not_split():
    document = load_parsed_document(SAMPLE)
    document["blocks"] = document["blocks"][1:]
    chunks = chunk_document(document, chunk_size=30, chunk_overlap=3)
    assert len(chunks) == 2
    for block, chunk in zip(document["blocks"], chunks):
        assert len(chunk["text"]) > 30
        assert chunk["text"] == block["text"]
        assert chunk["attributes"] == block["attributes"]


def test_empty_diagram_retains_structure_and_empty_body_is_skipped():
    document = load_parsed_document(SAMPLE)
    document["blocks"][0]["text"] = " "
    document["blocks"][2]["text"] = ""
    chunks = chunk_document(document)
    assert [c["type"] for c in chunks] == ["table", "diagram"]
    assert chunks[1]["text"] == ""
    assert chunks[1]["attributes"] == document["blocks"][2]["attributes"]


@pytest.mark.parametrize("size,overlap", [(0, 0), (100, -1), (100, 100)])
def test_invalid_chunk_settings_fail(size, overlap):
    with pytest.raises(ValueError):
        chunk_document(load_parsed_document(SAMPLE), size, overlap)
