from copy import deepcopy
from pathlib import Path

import pandas as pd
import pytest

from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.document_input import load_documents
from src.data_pipeline.schemas import Chunk

SAMPLE = (
    Path(__file__).resolve().parents[1] / "data/synthetic_examples/parsed/F001.json"
)


def test_sample_chunks_keep_order_position_formatting_and_reproducible_ids():
    document = load_documents(SAMPLE)[0]
    before = deepcopy(document)
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert isinstance(chunks, pd.DataFrame)
    assert chunks["type"].tolist() == ["text", "table", "schedule", "diagram", "image"]
    assert chunks["chunk_id"].nunique() == 5
    assert chunks["chunk_id"].str.fullmatch(r"[0-9a-f]{16}").all()
    pd.testing.assert_frame_equal(
        chunks, chunk_document(document, chunk_size=1500, chunk_overlap=150)
    )
    assert "content" in chunks.columns and "text" not in chunks.columns
    for row in chunks.itertuples(index=False):
        block = next(
            block for block in document["blocks"] if block["block_id"] == row.block_id
        )
        assert row.document_id == document["document_id"]
        assert row.source_path == document["source_path"]
        assert row.metadata == document["metadata"]
        assert row.position == block["position"]
        assert row.attributes == block["attributes"]
        assert row.content == block["content"]
    assert chunks.at[1, "attributes"]["cells"][3]["rowspan"] == 2
    assert chunks.at[2, "position"]["page_start"] is None
    chunks.at[1, "attributes"]["cells"][3]["text"] = "변경"
    assert document == before


def test_long_korean_body_splits_with_overlap_without_losing_content():
    document = load_documents(SAMPLE)[0]
    content = "".join(chr(0xAC00 + i) for i in range(4000))
    document["blocks"] = [
        next(block for block in document["blocks"] if block["type"] == "text")
    ]
    document["blocks"][0]["content"] = content
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert len(chunks) == 3
    assert chunks["content"].str.len().le(1500).all()
    assert chunks["sequence_in_block"].tolist() == [0, 1, 2]
    assert chunks.at[0, "content"][-150:] == chunks.at[1, "content"][:150]
    recovered = chunks.at[0, "content"] + "".join(
        value[150:] for value in chunks["content"].iloc[1:]
    )
    assert recovered == content
    assert chunks["block_id"].eq("text-001").all()


def test_trailing_space_does_not_create_an_empty_embedding_input():
    document = load_documents(SAMPLE)[0]
    block = next(block for block in document["blocks"] if block["type"] == "text")
    document["blocks"] = [block]
    block["content"] = "가" * 80 + " "

    chunks = chunk_document(document, chunk_size=80, chunk_overlap=8)

    assert chunks["content"].tolist() == ["가" * 80]
    assert chunks["sequence_in_block"].tolist() == [0]


def test_large_tables_schedules_and_diagrams_are_not_split():
    document = load_documents(SAMPLE)[0]
    document["blocks"] = [
        block
        for block in document["blocks"]
        if block["type"] in ("table", "schedule", "diagram")
    ]
    chunks = chunk_document(document, chunk_size=30, chunk_overlap=3)
    assert len(chunks) == 3
    for block, row in zip(
        document["blocks"], chunks.itertuples(index=False), strict=True
    ):
        assert len(row.content) > 30
        assert row.content == block["content"]
        assert row.attributes == block["attributes"]


@pytest.mark.parametrize("block_type", ["schedule", "diagram"])
def test_empty_whole_block_keeps_attributes_and_empty_body_is_skipped(block_type):
    document = load_documents(SAMPLE)[0]
    for block in document["blocks"]:
        if block["type"] == "text":
            block["content"] = " "
        elif block["type"] == block_type:
            block["content"] = ""
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert chunks["type"].tolist() == ["table", "schedule", "diagram", "image"]
    chunk = chunks.loc[chunks["type"].eq(block_type)].iloc[0]
    assert chunk["content"] == ""
    block = next(block for block in document["blocks"] if block["type"] == block_type)
    assert chunk["attributes"] == block["attributes"]


def test_excluded_blocks_return_empty_frame_with_chunk_columns():
    document = load_documents(SAMPLE)[0]
    document["blocks"] = [
        block for block in document["blocks"] if block["type"] in ("cover", "toc")
    ]
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    assert chunks.empty
    assert chunks.columns.tolist() == list(Chunk.__annotations__)


@pytest.mark.parametrize("size,overlap", [(0, 0), (100, -1), (100, 100)])
def test_invalid_chunk_settings_fail(size, overlap):
    with pytest.raises(ValueError):
        chunk_document(
            load_documents(SAMPLE)[0], chunk_size=size, chunk_overlap=overlap
        )


def test_document_fingerprint_ignores_object_key_order_but_tracks_source_changes():
    document = load_documents(SAMPLE)[0]
    original = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    reordered = dict(reversed(list(document.items())))
    reordered["metadata"] = dict(reversed(list(document["metadata"].items())))
    same_source = chunk_document(reordered, chunk_size=1500, chunk_overlap=150)
    assert same_source["parsed_document_sha256"].equals(
        original["parsed_document_sha256"]
    )
    assert original["parsed_document_sha256"].str.fullmatch(r"[0-9a-f]{64}").all()
    assert original["chunk_size"].eq(1500).all()
    assert original["chunk_overlap"].eq(150).all()
    changed = deepcopy(document)
    changed["metadata"]["budget"] = (
        123 if document["metadata"]["budget"] != 123 else 124
    )
    updated = chunk_document(changed, chunk_size=1500, chunk_overlap=150)
    assert updated["chunk_id"].equals(original["chunk_id"])
    assert (
        updated["parsed_document_sha256"].ne(original["parsed_document_sha256"]).all()
    )


@pytest.mark.parametrize(
    ("attributes", "kept"),
    [
        ({"generated_image_caption": ""}, False),
        ({"generated_image_caption": " "}, True),
        ({"generated_image_caption": None}, True),
        ({}, True),
        ({"generated_image_caption": "시스템 구성도"}, True),
    ],
)
def test_only_intentionally_empty_image_caption_is_skipped(attributes, kept):
    document = load_documents(SAMPLE)[0]
    image = next(block for block in document["blocks"] if block["type"] == "image")
    image["attributes"] = attributes
    chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
    # 누락·null·공백은 청크로 남아 임베딩 단계에서 오류가 된다.
    assert ("image" in chunks["type"].tolist()) is kept
    assert len(chunks) == 4 + kept
