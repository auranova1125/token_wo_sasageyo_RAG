import json

import pandas as pd

from src.data_pipeline.storage import select_storage_chunks


def test_complete_documents_keep_all_columns_and_original_order():
    chunks = pd.DataFrame(
        {
            "document_id": ["doc-b", "doc-a"],
            "chunk_id": ["b-0", "a-0"],
            "content": ["images/b.png", "원래 본문"],
            "embedding_text": ["이미지 캡션", "원래 본문"],
            "embedding": [[0.1, 0.2], [0.3, 0.4]],
            "attributes": [{"generated_image_caption": "이미지 캡션"}, {}],
        }
    )
    result = select_storage_chunks(chunks)
    pd.testing.assert_frame_equal(result, chunks)


def test_failed_row_defers_whole_document_and_logs_only(caplog):
    chunks = pd.DataFrame(
        {
            "document_id": ["doc-a", "doc-b", "doc-a"],
            "chunk_id": ["a-0", "b-0", "a-1"],
            "content": ["본문 A-0", "본문 B-0", "본문 A-1"],
            "embedding_text": ["본문 A-0", "본문 B-0", "본문 A-1"],
            "embedding": [[0.1, 0.2], [0.3, 0.4], None],
        },
        index=[10, 20, 30],
    )
    before = chunks.copy(deep=True)
    result = select_storage_chunks(chunks)
    pd.testing.assert_frame_equal(result, chunks.loc[[20]])
    pd.testing.assert_frame_equal(chunks, before)
    error = json.loads(caplog.records[-1].getMessage())
    assert error["event"] == "storage_document_deferred"
    assert error["document_id"] == "doc-a"
    assert error["chunk_ids"] == ["a-1"]


def test_missing_embedding_text_defers_document():
    chunks = pd.DataFrame(
        {
            "document_id": ["doc-a"],
            "chunk_id": ["a-0"],
            "embedding_text": [None],
            "embedding": [[0.1, 0.2]],
        }
    )
    assert select_storage_chunks(chunks).empty


def test_empty_frame_keeps_columns_without_logs(caplog):
    chunks = pd.DataFrame(
        columns=["document_id", "chunk_id", "embedding_text", "embedding"]
    )
    pd.testing.assert_frame_equal(select_storage_chunks(chunks), chunks)
    assert not caplog.records
