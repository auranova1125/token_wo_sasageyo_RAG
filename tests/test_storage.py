import json
import subprocess
import sys

import chromadb
import numpy as np
import pandas as pd
import pytest
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings

from src.data_pipeline import storage
from src.data_pipeline.config import StorageConfig
from src.data_pipeline.schemas import DocumentMetadata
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


@pytest.fixture
def stored_chunks():
    metadata = {field: None for field in DocumentMetadata.__annotations__}
    metadata.update(organization="가상기관", budget=100)
    return pd.DataFrame(
        {
            "document_id": ["doc-a", "doc-a", "doc-b"],
            "chunk_id": ["a-text", "a-image", "b-text"],
            "block_id": ["text-001", "image-001", "text-001"],
            "sequence_in_block": [0, 0, 0],
            "type": ["text", "image", "text"],
            "content": ["  원래 본문 A  ", "images/a.png", "본문 B"],
            "embedding_text": ["원래 본문 A", "이미지 캡션", "본문 B"],
            "embedding": [[1.0, 0.0], [0.0, 1.0], [0.5, 0.5]],
            "source_path": ["a.hwp", "a.hwp", "b.hwp"],
            "metadata": [dict(metadata) for _ in range(3)],
            "position": [{"page_start": None, "section": "본문"} for _ in range(3)],
            "attributes": [{}, {"generated_image_caption": "이미지 캡션"}, {}],
        }
    )


@pytest.fixture
def storage_config(tmp_path):
    return StorageConfig(tmp_path / "chroma", "rfp_chunks")


def get_collection(config):
    client = chromadb.PersistentClient(
        path=str(config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    return client.get_collection(config.collection_name, embedding_function=None)


def test_save_and_reload_keeps_content_caption_vectors_and_metadata(
    stored_chunks, storage_config
):
    before = stored_chunks.copy(deep=True)
    assert (
        storage.save_index(stored_chunks, storage_config)
        == storage_config.persist_directory
    )
    pd.testing.assert_frame_equal(stored_chunks, before)
    collection = get_collection(storage_config)
    image = collection.get(
        ids=["a-image"], include=["documents", "embeddings", "metadatas"]
    )
    assert image["documents"] == ["이미지 캡션"]
    np.testing.assert_allclose(image["embeddings"], [[0.0, 1.0]])
    metadata = image["metadatas"][0]
    assert metadata["content"] == "images/a.png"
    assert metadata["document_id"] == "doc-a"
    assert metadata["block_id"] == "image-001"
    assert metadata["sequence_in_block"] == 0
    assert metadata["parsed_document_file"] == "doc-a.json"
    assert metadata["organization"] == "가상기관"
    assert metadata["budget"] == 100
    assert json.loads(metadata["metadata"]) == stored_chunks.at[1, "metadata"]
    assert json.loads(metadata["position"]) == stored_chunks.at[1, "position"]
    assert json.loads(metadata["attributes"]) == stored_chunks.at[1, "attributes"]
    result = collection.query(query_embeddings=[[0.0, 1.0]], n_results=1)
    assert result["ids"] == [["a-image"]]
    assert result["documents"] == [["이미지 캡션"]]
    code = """
import sys
import chromadb
from chromadb.config import Settings
client = chromadb.PersistentClient(path=sys.argv[1], settings=Settings(anonymized_telemetry=False))
collection = client.get_collection(sys.argv[2], embedding_function=None)
print(collection.count())
"""
    output = subprocess.check_output(
        [
            sys.executable,
            "-c",
            code,
            str(storage_config.persist_directory),
            storage_config.collection_name,
        ],
        text=True,
    )
    assert output.strip() == "3"


def test_replacement_removes_old_chunk_ids_and_keeps_other_document(
    stored_chunks, storage_config
):
    storage.save_index(stored_chunks, storage_config)
    replacement = stored_chunks.iloc[[0]].copy()
    replacement["chunk_id"] = "a-new"
    replacement["content"] = "새 본문"
    replacement["embedding_text"] = "새 본문"
    assert storage.save_index(replacement, storage_config) is not None
    collection = get_collection(storage_config)
    assert set(collection.get()["ids"]) == {"a-new", "b-text"}
    assert collection.get(ids=["a-new"])["documents"] == ["새 본문"]
    assert collection.get(ids=["b-text"])["documents"] == ["본문 B"]


def test_partial_embedding_failure_preserves_a_and_still_updates_b(
    stored_chunks, storage_config
):
    storage.save_index(stored_chunks, storage_config)
    changed = stored_chunks.copy(deep=True)
    changed.at[1, "embedding"] = None
    changed.at[0, "embedding_text"] = "저장되면 안 되는 본문"
    changed.at[2, "embedding_text"] = "새 본문 B"
    assert storage.save_index(changed, storage_config) is not None
    collection = get_collection(storage_config)
    assert set(collection.get()["ids"]) == {"a-text", "a-image", "b-text"}
    assert collection.get(ids=["a-text"])["documents"] == ["원래 본문 A"]
    assert collection.get(ids=["a-image"])["documents"] == ["이미지 캡션"]
    assert collection.get(ids=["b-text"])["documents"] == ["새 본문 B"]


def test_no_completed_document_does_not_create_database(stored_chunks, storage_config):
    changed = stored_chunks.iloc[:2].copy()
    changed.at[1, "embedding"] = None
    assert storage.save_index(changed, storage_config) is None
    assert storage.save_index(stored_chunks.iloc[:0], storage_config) is None
    assert not storage_config.persist_directory.exists()


def test_null_metadata_clears_previous_filter_value(stored_chunks, storage_config):
    storage.save_index(stored_chunks, storage_config)
    changed = stored_chunks.iloc[[0]].copy()
    changed.at[0, "metadata"] = {**changed.at[0, "metadata"], "budget": None}
    storage.save_index(changed, storage_config)
    metadata = get_collection(storage_config).get(ids=["a-text"])["metadatas"][0]
    assert "budget" not in metadata
    assert json.loads(metadata["metadata"])["budget"] is None


def test_incompatible_dimensions_leave_previous_records(stored_chunks, storage_config):
    storage.save_index(stored_chunks, storage_config)
    changed = stored_chunks.iloc[:2].copy()
    changed["embedding"] = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    assert storage.save_index(changed, storage_config) is None
    collection = get_collection(storage_config)
    assert set(collection.get()["ids"]) == {"a-text", "a-image", "b-text"}
    np.testing.assert_allclose(
        collection.get(ids=["a-text"], include=["embeddings"])["embeddings"],
        [[1.0, 0.0]],
    )


def test_other_document_cannot_take_existing_chunk_id(stored_chunks, storage_config):
    storage.save_index(stored_chunks, storage_config)
    changed = stored_chunks.iloc[[0]].copy()
    changed["chunk_id"] = "b-text"
    assert storage.save_index(changed, storage_config) is None
    metadata = get_collection(storage_config).get(ids=["b-text"])["metadatas"][0]
    assert metadata["document_id"] == "doc-b"
    assert get_collection(storage_config).count() == 3


def test_failed_later_write_batch_restores_previous_document(
    stored_chunks, storage_config, monkeypatch
):
    storage.save_index(stored_chunks, storage_config)
    client = chromadb.PersistentClient(
        path=str(storage_config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    monkeypatch.setattr(client, "get_max_batch_size", lambda: 1)
    monkeypatch.setattr(storage.chromadb, "PersistentClient", lambda **kwargs: client)
    original = Collection.upsert
    failed = False

    def fail_second_batch(self, *args, **kwargs):
        nonlocal failed
        if kwargs["ids"] == ["a-new-1"] and not failed:
            failed = True
            raise ValueError("simulated second batch failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Collection, "upsert", fail_second_batch)
    changed = stored_chunks.iloc[:2].copy()
    changed["chunk_id"] = ["a-new-0", "a-new-1"]
    assert storage.save_index(changed, storage_config) is None
    assert failed
    collection = client.get_collection(
        storage_config.collection_name, embedding_function=None
    )
    assert set(collection.get()["ids"]) == {"a-text", "a-image", "b-text"}
    assert collection.get(ids=["a-text"])["documents"] == ["원래 본문 A"]
    assert collection.get(ids=["a-image"])["documents"] == ["이미지 캡션"]
