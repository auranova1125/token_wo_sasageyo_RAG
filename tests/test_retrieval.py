import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import chromadb
import httpx
import pandas as pd
import pytest
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings
from openai import APIConnectionError

from src.common.schemas import DocumentMetadata
from src.data_pipeline.config import StorageConfig
from src.data_pipeline.storage import read_chunks, save_chunks
from src.rag.config import RetrievalConfig
from src.rag.schemas import RetrievedChunk
from src.rag.search import retrieval


@pytest.fixture
def config(tmp_path):
    return RetrievalConfig(
        persist_directory=tmp_path / "chroma",
        collection_name="rfp_chunks",
        embedding_model="text-embedding-3-small",
        top_k=5,
    )


@pytest.fixture
def collection(config):
    types = ["text", "table", "schedule", "diagram", "image"]
    metadata = {field: None for field in DocumentMetadata.__annotations__}
    metadata.update(project_name="가상 사업", budget=0, file_name="가상.hwp")
    chunks = pd.DataFrame(
        [
            {
                "chunk_id": f"chunk-{index}",
                "document_id": "F001" if index < 3 else "F002",
                "block_id": f"block-{index}",
                "sequence_in_block": 0,
                "type": block_type,
                "content": "example.png"
                if block_type == "image"
                else f"  {block_type} 원문  ",
                "embedding_text": "이미지 캡션"
                if block_type == "image"
                else f"{block_type} 원문",
                "embedding": vector,
                "source_path": "data/raw/documents/가상.hwp",
                "metadata": metadata,
                "position": {"page_start": None, "section": "제출 방법"},
                "attributes": {"generated_image_caption": "이미지 캡션"}
                if block_type == "image"
                else {},
                "parsed_document_sha256": "a" * 64,
                "chunk_size": 1500,
                "chunk_overlap": 150,
                "embedding_model": config.embedding_model,
                "library_versions": '{"python": "test-runtime"}',
            }
            for index, (block_type, vector) in enumerate(
                zip(
                    types,
                    [[1.0, 0.0], [0.8, 0.1], [0.6, 0.1], [0.3, 0.2], [0.0, 1.0]],
                    strict=True,
                )
            )
        ]
    )
    save_chunks(chunks, StorageConfig(config.persist_directory, config.collection_name))
    return chromadb.PersistentClient(
        path=str(config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    ).get_collection(config.collection_name, embedding_function=None)


@pytest.fixture
def client():
    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])]
    )
    return client


def test_search_restores_all_types_and_source_fields_without_changing_storage(
    config, collection, client
):
    before = collection.get(include=["documents", "metadatas"])
    collection = retrieval.open_collection(config)
    client.embeddings.create.assert_not_called()

    chunks = retrieval.retrieve_chunks(
        "제출 방법은?", config=config, collection=collection, client=client
    )

    assert list(chunks.columns) == list(RetrievedChunk.__annotations__)
    assert chunks["rank"].tolist() == [1, 2, 3, 4, 5]
    assert chunks["type"].tolist() == ["text", "table", "schedule", "diagram", "image"]
    assert chunks["distance"].is_monotonic_increasing
    assert set(chunks["document_id"]) == {"F001", "F002"}
    assert chunks.iloc[0]["content"] == "  text 원문  "
    assert chunks.iloc[0]["embedding_text"] == "text 원문"
    assert chunks.iloc[0]["metadata"]["budget"] == 0
    assert chunks.iloc[0]["metadata"]["organization"] is None
    assert chunks.iloc[0]["position"] == {"page_start": None, "section": "제출 방법"}
    assert chunks.iloc[-1]["content"] == "example.png"
    assert chunks.iloc[-1]["attributes"]["generated_image_caption"] == "이미지 캡션"
    assert chunks.iloc[-1]["parsed_document_file"] == "F002.json"
    assert collection.get(include=["documents", "metadatas"]) == before
    stored = read_chunks(
        StorageConfig(config.persist_directory, config.collection_name),
        document_ids=["F001", "F002"],
    ).set_index("chunk_id")
    for chunk in chunks.to_dict("records"):
        for field in (
            "content",
            "embedding_text",
            "metadata",
            "position",
            "attributes",
        ):
            assert chunk[field] == stored.loc[chunk["chunk_id"], field]
    client.embeddings.create.assert_called_once_with(
        model=config.embedding_model, input=["제출 방법은?"], encoding_format="float"
    )


def test_search_reuses_opened_collection_across_questions(
    config, collection, client, monkeypatch
):
    database = Mock()
    database.get_collection.return_value = collection
    factory = Mock(return_value=database)
    monkeypatch.setattr(retrieval.chromadb, "PersistentClient", factory)
    config = replace(config, top_k=2)
    collection = retrieval.open_collection(config)

    first = retrieval.retrieve_chunks(
        "첫 질문", config=config, collection=collection, client=client
    )
    client.embeddings.create.return_value.data[0].embedding = [0.0, 1.0]
    second = retrieval.retrieve_chunks(
        "다음 질문", config=config, collection=collection, client=client
    )

    factory.assert_called_once()
    database.get_collection.assert_called_once_with(
        config.collection_name, embedding_function=None
    )
    assert first["chunk_id"].tolist() == ["chunk-0", "chunk-1"]
    assert second.iloc[0]["chunk_id"] == "chunk-4"
    assert len(second) == 2


def test_missing_database_does_not_create_directory(config, client):
    with pytest.raises(FileNotFoundError):
        retrieval.open_collection(config)
    assert not config.persist_directory.exists()
    client.embeddings.create.assert_not_called()


def test_missing_collection_is_not_created(config, collection, client):
    with pytest.raises(chromadb.errors.NotFoundError):
        retrieval.open_collection(replace(config, collection_name="missing_collection"))
    database = chromadb.PersistentClient(
        path=str(config.persist_directory),
        settings=Settings(anonymized_telemetry=False),
    )
    assert [item.name for item in database.list_collections()] == [
        config.collection_name
    ]
    client.embeddings.create.assert_not_called()


def test_open_collection_checks_metric_and_logs_search_policy(
    config, collection, client, caplog
):
    with caplog.at_level(logging.INFO, logger="src.rag.search.retrieval"):
        opened = retrieval.open_collection(config)
    ready = caplog.records[-1].event_payload
    assert ready["distance_metric"] == opened.configuration["hnsw"]["space"] == "cosine"
    assert ready["search_method"] == "dense"
    with pytest.raises(ValueError, match="거리 기준"):
        retrieval.open_collection(replace(config, distance_metric="l2"))
    client.embeddings.create.assert_not_called()


@pytest.mark.parametrize(
    "metadata",
    [
        {"embedding_model": "other-model", "embedding_dimensions": 2},
        {"embedding_dimensions": 2},
        {"embedding_model": "text-embedding-3-small"},
        {"embedding_model": "text-embedding-3-small", "embedding_dimensions": 0},
        {"embedding_model": "text-embedding-3-small", "embedding_dimensions": True},
    ],
)
def test_unknown_or_incompatible_embedding_provenance_is_rejected_before_api(
    config, collection, client, metadata
):
    collection.modify(metadata=metadata)
    with pytest.raises(ValueError):
        retrieval.open_collection(config)
    client.embeddings.create.assert_not_called()


def test_empty_collection_returns_empty_schema_without_embedding(
    config, collection, client
):
    collection.delete(ids=collection.get()["ids"])
    collection = retrieval.open_collection(config)
    result = retrieval.retrieve_chunks(
        "제출 방법은?", config=config, collection=collection, client=client
    )
    assert result.empty
    assert list(result.columns) == list(RetrievedChunk.__annotations__)
    client.embeddings.create.assert_not_called()


@pytest.mark.parametrize("question", ["  ", "too long"])
def test_invalid_question_is_logged_without_api_request(
    config, collection, client, monkeypatch, caplog, question
):
    if question == "too long":
        monkeypatch.setattr(retrieval, "MAX_INPUT_TOKENS", 1)
    collection = retrieval.open_collection(config)
    with pytest.raises(ValueError):
        retrieval.retrieve_chunks(
            question, config=config, collection=collection, client=client
        )
    event = caplog.records[-1].event_payload
    assert event["event"] == "retrieval_failed"
    assert event["stage"] == "question"
    client.embeddings.create.assert_not_called()


def test_query_vector_dimension_mismatch_is_logged_before_search(
    config, collection, client, monkeypatch, caplog
):
    collection = retrieval.open_collection(config)
    client.embeddings.create.return_value.data[0].embedding = [0.1]
    query = Mock(
        side_effect=AssertionError("차원이 다르면 DB 검색을 실행하면 안 됩니다.")
    )
    monkeypatch.setattr(Collection, "query", query)
    with pytest.raises(ValueError, match="차원"):
        retrieval.retrieve_chunks(
            "제출 방법은?", config=config, collection=collection, client=client
        )
    query.assert_not_called()
    assert caplog.records[-1].event_payload["stage"] == "embedding"


def test_api_failure_does_not_prevent_next_question(config, collection, client, caplog):
    collection = retrieval.open_collection(config)
    client.embeddings.create.side_effect = [
        APIConnectionError(request=httpx.Request("POST", "https://example.invalid")),
        SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])]),
    ]
    with pytest.raises(APIConnectionError):
        retrieval.retrieve_chunks(
            "첫 질문", config=config, collection=collection, client=client
        )
    assert caplog.records[-1].event_payload["stage"] == "embedding"
    assert not retrieval.retrieve_chunks(
        "다음 질문", config=config, collection=collection, client=client
    ).empty


def test_database_query_failure_is_logged_and_propagated(
    config, collection, client, monkeypatch, caplog
):
    collection = retrieval.open_collection(config)
    monkeypatch.setattr(
        Collection, "query", Mock(side_effect=RuntimeError("검색 실패"))
    )
    with pytest.raises(RuntimeError, match="검색 실패"):
        retrieval.retrieve_chunks(
            "제출 방법은?", config=config, collection=collection, client=client
        )
    event = caplog.records[-1].event_payload
    assert event["event"] == "retrieval_failed"
    assert event["stage"] == "search"


@pytest.mark.parametrize("invalid_value", ["not json", "[]"])
def test_corrupt_row_is_logged_and_skipped_without_renumbering_other_hits(
    config, collection, client, caplog, invalid_value
):
    collection.update(ids=["chunk-0"], metadatas=[{"position": invalid_value}])
    collection = retrieval.open_collection(config)
    chunks = retrieval.retrieve_chunks(
        "제출 방법은?", config=config, collection=collection, client=client
    )
    assert chunks["rank"].tolist() == [2, 3, 4, 5]
    assert "chunk-0" not in chunks["chunk_id"].tolist()
    event = caplog.records[-1].event_payload
    assert event["event"] == "retrieval_chunk_skipped"
    assert event["chunk_id"] == "chunk-0"
    assert event["rank"] == 1


def test_document_ids_limit_search_to_selected_documents(config, collection, client):
    chunks = retrieval.retrieve_chunks(
        "제출 방법은?",
        config=config,
        collection=collection,
        client=client,
        document_ids=("F002",),
    )
    assert chunks["document_id"].tolist() == ["F002", "F002"]
    assert chunks["rank"].tolist() == [1, 2]


def test_empty_document_ids_are_rejected_instead_of_searching_all(
    config, collection, client
):
    with pytest.raises(ValueError, match="문서 목록"):
        retrieval.retrieve_chunks(
            "제출 방법은?",
            config=config,
            collection=collection,
            client=client,
            document_ids=(),
        )
    client.embeddings.create.assert_not_called()
