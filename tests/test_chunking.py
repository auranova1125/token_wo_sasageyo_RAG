from copy import deepcopy
from pathlib import Path

import pytest

from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.document_input import load_documents

SAMPLE = (
    Path(__file__).resolve().parents[1] / "data/examples/parsed_document_example.json"
)


def test_sample_chunks_keep_order_position_formatting_and_reproducible_ids():
    document = load_documents(SAMPLE)[0]
    before = deepcopy(document)
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert [c["type"] for c in chunks] == ["text", "table", "diagram", "image"]
    assert len({c["chunk_id"] for c in chunks}) == 4
    assert chunks == chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert all(
        "content" in block and "text" not in block for block in document["blocks"]
    )
    assert all("content" in chunk and "text" not in chunk for chunk in chunks)
    assert document == before
    blocks_by_id = {block["block_id"]: block for block in document["blocks"]}
    for chunk in chunks:
        block = blocks_by_id[chunk["block_id"]]
        assert chunk["document_id"] == document["document_id"]
        assert chunk["block_id"] == block["block_id"]
        assert chunk["source_path"] == document["source_path"]
        assert chunk["position"] == block["position"]
        assert chunk["metadata"] == document["metadata"]
        assert chunk["attributes"] == block["attributes"]
    assert chunks[1]["attributes"]["cells"][3]["rowspan"] == 2
    assert chunks[2]["position"]["page_start"] is None
    chunks[1]["attributes"]["cells"][3]["text"] = "변경"
    assert document == before


def test_long_korean_body_splits_with_overlap_without_losing_content():
    document = load_documents(SAMPLE)[0]
    content = "".join(chr(0xAC00 + i) for i in range(4000))
    document["blocks"] = [next(block for block in document["blocks"] if block["type"] == "text")]
    document["blocks"][0]["content"] = content
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert len(chunks) == 3
    assert all(len(c["content"]) <= 1500 for c in chunks)
    assert [c["sequence_in_block"] for c in chunks] == [0, 1, 2]
    assert chunks[0]["content"][-150:] == chunks[1]["content"][:150]
    recovered = chunks[0]["content"] + "".join(c["content"][150:] for c in chunks[1:])
    assert recovered == content
    assert all(c["block_id"] == "text-001" for c in chunks)


def test_large_tables_and_diagrams_are_not_split():
    document = load_documents(SAMPLE)[0]
    document["blocks"] = [block for block in document["blocks"] if block["type"] in ("table", "diagram")]
    chunks = chunk_document(document, chunk_size=30, chunk_overlap=3)
    assert len(chunks) == 2
    for block, chunk in zip(document["blocks"], chunks):
        assert len(chunk["content"]) > 30
        assert chunk["content"] == block["content"]
        assert chunk["attributes"] == block["attributes"]


def test_empty_diagram_retains_structure_and_empty_body_is_skipped():
    document = load_documents(SAMPLE)[0]
    for block in document["blocks"]:
        if block["type"] == "text":
            block["content"] = " "
        elif block["type"] == "diagram":
            block["content"] = ""
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert [c["type"] for c in chunks] == ["table", "diagram", "image"]
    assert chunks[1]["content"] == ""
    diagram = next(block for block in document["blocks"] if block["type"] == "diagram")
    assert chunks[1]["attributes"] == diagram["attributes"]


@pytest.mark.parametrize("size,overlap", [(0, 0), (100, -1), (100, 100)])
def test_invalid_chunk_settings_fail(size, overlap):
    with pytest.raises(ValueError):
        chunk_document(
            load_documents(SAMPLE)[0], chunk_size=size, chunk_overlap=overlap
        )
