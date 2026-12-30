import json
import subprocess
import sys

import chromadb
import numpy as np
import pandas as pd
import pytest
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings

from src.common.schemas import DocumentMetadata
from src.data_pipeline import storage
from src.data_pipeline.config import StorageConfig
from src.data_pipeline.storage import select_storage_chunks


def test_complete_documents_keep_all_columns_and_original_order():
    chunks = pd.DataFrame(
        {
            "document_id": ["doc-b", "doc-a"],
            "chunk_id": ["b-0", "a-0"],
            "content": ["b.png", "원래 본문"],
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
    error = caplog.records[-1].event_payload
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
    metadata.update(organization=["가상기관"], budget=100)
    return pd.DataFrame(
        {
            "document_id": ["doc-a", "doc-a", "doc-b"],
            "chunk_id": ["a-text", "a-image", "b-text"],
            "block_id": ["text-001", "image-001", "text-001"],
            "sequence_in_block": [0, 0, 0],
            "type": ["text", "image", "text"],
            "content": ["  원래 본문 A  ", "a.png", "본문 B"],
            "embedding_text": ["원래 본문 A", "이미지 캡션", "본문 B"],
            "embedding": [[1.0, 0.0], [0.0, 1.0], [0.5, 0.5]],
            "source_path": ["a.hwp", "a.hwp", "b.hwp"],
            "metadata": [dict(metadata) for _ in range(3)],
            "position": [{"page_start": None, "section": "본문"} for _ in range(3)],
            "attributes": [{}, {"generated_image_caption": "이미지 캡션"}, {}],
            "parsed_document_sha256": ["a" * 64, "a" * 64, "b" * 64],
            "chunk_size": [1500, 1500, 1500],
            "chunk_overlap": [150, 150, 150],
            "embedding_model": ["text-embedding-3-small"] * 3,
            "library_versions": ['{"python": "test-runtime"}'] * 3,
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


def test_multiple_organizations_are_filterable_array_members(
    stored_chunks, storage_config
):
    stored_chunks.at[0, "metadata"]["organization"] = ["기관A", "기관B"]
    storage.save_chunks(stored_chunks, storage_config)
    collection = get_collection(storage_config)
    result = collection.get(where={"organization": {"$contains": "기관B"}})
    assert result["ids"] == ["a-text"]
    restored = storage.read_chunks(storage_config, chunk_ids=["a-text"])
    assert restored.iloc[0]["metadata"]["organization"] == ["기관A", "기관B"]


@pytest.mark.parametrize(
    ("old_value", "expected"),
    [("기관A", ["기관A"]), ("기관A, 기관B", ["기관A, 기관B"]), ("", None)],
)
def test_legacy_organization_is_normalized_only_when_reading(old_value, expected):
    saved = {
        "metadata": json.dumps({"organization": old_value}),
        "position": "{}",
        "attributes": "{}",
        "organization": old_value,
    }
    before = dict(saved)
    restored = storage.decode_chunk_metadata(saved)
    assert restored["metadata"]["organization"] == expected
    assert restored["organization"] == expected
    assert saved == before


def test_save_and_reload_keeps_content_caption_vectors_and_metadata(
    stored_chunks, storage_config
):
    before = stored_chunks.copy(deep=True)
    assert (
        storage.save_chunks(stored_chunks, storage_config)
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
    assert metadata["content"] == "a.png"
    assert metadata["document_id"] == "doc-a"
    assert metadata["block_id"] == "image-001"
    assert metadata["sequence_in_block"] == 0
    assert metadata["parsed_document_file"] == "doc-a.json"
    assert metadata["organization"] == ["가상기관"]
    assert metadata["budget"] == 100
    assert metadata["parsed_document_sha256"] == "a" * 64
    assert metadata["chunk_size"] == 1500
    assert metadata["chunk_overlap"] == 150
    assert metadata["embedding_model"] == "text-embedding-3-small"
    assert metadata["library_versions"] == stored_chunks.at[1, "library_versions"]
    assert collection.metadata["embedding_model"] == "text-embedding-3-small"
    assert collection.metadata["embedding_dimensions"] == 2
    assert collection.configuration["hnsw"]["space"] == "cosine"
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
    storage.save_chunks(stored_chunks, storage_config)
    replacement = stored_chunks.iloc[[0]].copy()
    replacement["chunk_id"] = "a-new"
    replacement["content"] = "새 본문"
    replacement["embedding_text"] = "새 본문"
    assert storage.save_chunks(replacement, storage_config) is not None
    collection = get_collection(storage_config)
    assert set(collection.get()["ids"]) == {"a-new", "b-text"}
    assert collection.get(ids=["a-new"])["documents"] == ["새 본문"]
    assert collection.get(ids=["b-text"])["documents"] == ["본문 B"]


def test_partial_embedding_failure_preserves_a_and_still_updates_b(
    stored_chunks, storage_config
):
    storage.save_chunks(stored_chunks, storage_config)
    changed = stored_chunks.copy(deep=True)
    changed.at[1, "embedding"] = None
    changed.at[0, "embedding_text"] = "저장되면 안 되는 본문"
    changed.at[2, "embedding_text"] = "새 본문 B"
    assert storage.save_chunks(changed, storage_config) is not None
    collection = get_collection(storage_config)
    assert set(collection.get()["ids"]) == {"a-text", "a-image", "b-text"}
    assert collection.get(ids=["a-text"])["documents"] == ["원래 본문 A"]
    assert collection.get(ids=["a-image"])["documents"] == ["이미지 캡션"]
    assert collection.get(ids=["b-text"])["documents"] == ["새 본문 B"]


def test_no_completed_document_does_not_create_database(stored_chunks, storage_config):
    changed = stored_chunks.iloc[:2].copy()
    changed.at[1, "embedding"] = None
    assert storage.save_chunks(changed, storage_config) is None
    assert storage.save_chunks(stored_chunks.iloc[:0], storage_config) is None
    assert not storage_config.persist_directory.exists()


def test_null_metadata_clears_previous_filter_value(stored_chunks, storage_config):
    storage.save_chunks(stored_chunks, storage_config)
    changed = stored_chunks.iloc[[0]].copy()
    changed.at[0, "metadata"] = {**changed.at[0, "metadata"], "budget": None}
    storage.save_chunks(changed, storage_config)
    metadata = get_collection(storage_config).get(ids=["a-text"])["metadatas"][0]
    assert "budget" not in metadata
    assert json.loads(metadata["metadata"])["budget"] is None


def test_incompatible_dimensions_leave_previous_records(stored_chunks, storage_config):
    storage.save_chunks(stored_chunks, storage_config)
    changed = stored_chunks.iloc[:2].copy()
    changed["embedding"] = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    with pytest.raises(ValueError, match="임베딩 모델·차원"):
        storage.save_chunks(changed, storage_config)
    collection = get_collection(storage_config)
    assert set(collection.get()["ids"]) == {"a-text", "a-image", "b-text"}
    np.testing.assert_allclose(
        collection.get(ids=["a-text"], include=["embeddings"])["embeddings"],
        [[1.0, 0.0]],
    )


def test_other_document_cannot_take_existing_chunk_id(stored_chunks, storage_config):
    storage.save_chunks(stored_chunks, storage_config)
    changed = stored_chunks.iloc[[0]].copy()
    changed["chunk_id"] = "b-text"
    assert storage.save_chunks(changed, storage_config) is None
    metadata = get_collection(storage_config).get(ids=["b-text"])["metadatas"][0]
    assert metadata["document_id"] == "doc-b"
    assert get_collection(storage_config).count() == 3


def test_failed_later_write_batch_restores_previous_document(
    stored_chunks, storage_config, monkeypatch
):
    storage.save_chunks(stored_chunks, storage_config)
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
    changed["parsed_document_sha256"] = "c" * 64
    changed["library_versions"] = '{"python": "failed-runtime"}'
    assert storage.save_chunks(changed, storage_config) is None
    assert failed
    collection = client.get_collection(
        storage_config.collection_name, embedding_function=None
    )
    assert set(collection.get()["ids"]) == {"a-text", "a-image", "b-text"}
    assert collection.get(ids=["a-text"])["documents"] == ["원래 본문 A"]
    assert collection.get(ids=["a-image"])["documents"] == ["이미지 캡션"]
    restored = collection.get(ids=["a-text"])["metadatas"][0]
    assert restored["parsed_document_sha256"] == "a" * 64
    assert json.loads(restored["library_versions"])["python"] == "test-runtime"


def test_reproducibility_update_is_scoped_to_replaced_document(
    stored_chunks, storage_config
):
    storage.save_chunks(stored_chunks, storage_config)
    changed = stored_chunks.iloc[:2].copy()
    changed["parsed_document_sha256"] = "c" * 64
    changed["chunk_size"] = 2000
    changed["library_versions"] = '{"python": "new-runtime"}'
    storage.save_chunks(changed, storage_config)
    collection = get_collection(storage_config)
    a = collection.get(ids=["a-text"])["metadatas"][0]
    b = collection.get(ids=["b-text"])["metadatas"][0]
    assert a["parsed_document_sha256"] == "c" * 64
    assert a["chunk_size"] == 2000
    assert json.loads(a["library_versions"])["python"] == "new-runtime"
    assert b["parsed_document_sha256"] == "b" * 64
    assert b["chunk_size"] == 1500
    assert json.loads(b["library_versions"])["python"] == "test-runtime"


def test_model_change_is_rejected_even_when_dimensions_match(
    stored_chunks, storage_config
):
    storage.save_chunks(stored_chunks, storage_config)
    changed = stored_chunks.copy(deep=True)
    changed["embedding_model"] = "text-embedding-3-large"
    with pytest.raises(ValueError, match="임베딩 모델·차원"):
        storage.save_chunks(changed, storage_config)
    collection = get_collection(storage_config)
    assert collection.metadata["embedding_model"] == "text-embedding-3-small"
    assert collection.count() == 3


def test_collection_without_model_provenance_is_not_relabelled(
    stored_chunks, storage_config
):
    client = chromadb.PersistentClient(
        path=str(storage_config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    collection = client.create_collection(
        storage_config.collection_name, embedding_function=None
    )
    collection.upsert(
        ids=["legacy"],
        documents=["기존 본문"],
        embeddings=[[1.0, 0.0]],
        metadatas=[{"document_id": "doc-a"}],
    )
    with pytest.raises(ValueError, match="해당 정보가 없습니다"):
        storage.save_chunks(stored_chunks, storage_config)
    collection = get_collection(storage_config)
    assert collection.metadata is None
    assert collection.get()["ids"] == ["legacy"]
    assert collection.get()["documents"] == ["기존 본문"]


def test_save_uses_cosine_distance_for_non_unit_vectors(stored_chunks, storage_config):
    chunks = stored_chunks.iloc[[0]].copy()
    chunks.at[0, "embedding"] = [2.0, 0.0]
    storage.save_chunks(chunks, storage_config)
    result = get_collection(storage_config).query(
        query_embeddings=[[1.0, 0.0]], n_results=1, include=["distances"]
    )
    assert result["ids"] == [["a-text"]]
    assert result["distances"][0][0] == pytest.approx(0.0, abs=1e-6)


def test_distance_mismatch_preserves_existing_collection(stored_chunks, storage_config):
    client = chromadb.PersistentClient(
        path=str(storage_config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    collection = client.create_collection(
        storage_config.collection_name,
        embedding_function=None,
        metadata={
            "embedding_model": "text-embedding-3-small",
            "embedding_dimensions": 2,
        },
        configuration={"hnsw": {"space": "l2"}},
    )
    collection.upsert(ids=["legacy"], embeddings=[[1.0, 0.0]], documents=["기존 본문"])
    with pytest.raises(ValueError, match="거리 기준"):
        storage.save_chunks(stored_chunks, storage_config)
    assert collection.get()["ids"] == ["legacy"]
    assert get_collection(storage_config).configuration["hnsw"]["space"] == "l2"


def test_read_chunks_filters_documents_and_returns_original_content(
    stored_chunks, storage_config
):
    storage.save_chunks(stored_chunks, storage_config)
    result = storage.read_chunks(storage_config, document_ids=["doc-a"])
    assert set(result["chunk_id"]) == {"a-text", "a-image"}
    assert "embedding" not in result.columns
    image = result.loc[result["type"].eq("image")].iloc[0]
    assert image["content"] == "a.png"
    assert image["embedding_text"] == "이미지 캡션"
    assert image["metadata"] == stored_chunks.at[1, "metadata"]
    assert image["position"] == stored_chunks.at[1, "position"]
    assert image["attributes"] == stored_chunks.at[1, "attributes"]
    assert list(result.columns) == list(
        storage.read_chunks(storage_config, document_ids=["missing"]).columns
    )
    assert list(result.columns) == list(
        storage.read_chunks(storage_config, document_ids=[]).columns
    )
    assert (
        len(storage.read_chunks(storage_config, document_ids=["doc-a"], limit=1)) == 1
    )


def test_read_chunks_does_not_create_missing_database(storage_config):
    assert storage.read_chunks(storage_config, document_ids=[]).empty
    with pytest.raises(FileNotFoundError, match="Chroma DB"):
        storage.read_chunks(storage_config, document_ids=["doc-a"])
    assert not storage_config.persist_directory.exists()


def test_read_chunks_by_id_preserves_content_and_does_not_change_records(
    stored_chunks, storage_config
):
    storage.save_chunks(stored_chunks, storage_config)
    collection = get_collection(storage_config)
    before = collection.get(include=["documents", "metadatas"])
    result = storage.read_chunks(storage_config, chunk_ids=["a-image", "b-text"])
    assert set(result["chunk_id"]) == {"a-image", "b-text"}
    image = result.loc[result["chunk_id"].eq("a-image")].iloc[0]
    assert image["content"] == "a.png"
    assert image["embedding_text"] == "이미지 캡션"
    assert image["position"] == stored_chunks.at[1, "position"]
    assert image["attributes"] == stored_chunks.at[1, "attributes"]
    assert "embedding" not in result.columns
    assert storage.read_chunks(storage_config, chunk_ids=["missing"]).empty
    assert (
        storage.read_chunks(storage_config, chunk_ids=[]).columns.tolist()
        == result.columns.tolist()
    )
    assert collection.get(include=["documents", "metadatas"]) == before


def test_read_chunks_combines_document_and_chunk_filters(stored_chunks, storage_config):
    storage.save_chunks(stored_chunks, storage_config)
    result = storage.read_chunks(
        storage_config, document_ids=["doc-a"], chunk_ids=["a-text", "b-text"]
    )
    assert result["chunk_id"].tolist() == ["a-text"]


def test_read_chunks_requires_a_lookup_condition(storage_config):
    with pytest.raises(ValueError, match="조회 조건"):
        storage.read_chunks(storage_config)
    assert not storage_config.persist_directory.exists()


def test_section_weight_is_recorded_and_not_mixed(stored_chunks, storage_config):
    plain = stored_chunks.assign(section_weight=0.0)
    mixed = stored_chunks.assign(section_weight=0.5)

    # 섞지 않은 DB는 이전과 같은 정보만 남긴다. 비율이 다른 벡터는 받지 않는다.
    storage.save_chunks(plain, storage_config)
    assert "section_weight" not in get_collection(storage_config).metadata
    storage.save_chunks(stored_chunks, storage_config)
    with pytest.raises(ValueError, match="섹션 벡터 비율"):
        storage.save_chunks(mixed, storage_config)

    other = StorageConfig(storage_config.persist_directory, "with_section")
    storage.save_chunks(mixed, other)
    assert get_collection(other).metadata["section_weight"] == 0.5
    with pytest.raises(ValueError, match="섹션 벡터 비율"):
        storage.save_chunks(plain, other)
