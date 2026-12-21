import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import chromadb
import httpx
import pandas as pd
import pytest
from chromadb.config import Settings
from openai import APIConnectionError

from src.data_pipeline import embedding
from src.data_pipeline.config import EmbeddingConfig
from src.data_pipeline.storage import select_storage_chunks

CONFIG = EmbeddingConfig(model="text-embedding-3-small", batch_size=2)


@pytest.fixture
def chunks():
    return pd.DataFrame(
        {
            "document_id": ["doc-a", "doc-a", "doc-b"],
            "chunk_id": ["a-text", "a-image", "b-text"],
            "block_id": ["text-001", "image-001", "text-001"],
            "type": ["text", "image", "text"],
            "sequence_in_block": [0, 0, 0],
            "content": ["  제출 방법  ", "images/a.png", "문의 안내"],
            "source_path": ["a.hwp", "a.hwp", "b.hwp"],
            "metadata": [{}, {}, {}],
            "position": [{}, {}, {}],
            "attributes": [{}, {"generated_image_caption": "  시스템 구성도  "}, {}],
        },
        index=[12, 7, 99],
    )


@pytest.fixture
def api(monkeypatch):
    factory = MagicMock()
    client = factory.return_value.__enter__.return_value
    client.embeddings.create.side_effect = lambda **kwargs: SimpleNamespace(
        data=[
            SimpleNamespace(index=i, embedding=[float(len(text)), 0.5])
            for i, text in reversed(list(enumerate(kwargs["input"])))
        ]
    )
    monkeypatch.setattr(embedding, "OpenAI", factory)
    monkeypatch.setattr(
        embedding.tiktoken,
        "encoding_for_model",
        lambda _: SimpleNamespace(encode=lambda text, **kwargs: range(len(text))),
    )
    return factory


def test_embedding_keeps_one_row_with_exact_api_input_and_matching_vector(chunks, api):
    before = chunks.copy(deep=True)
    with patch.object(
        embedding, "build_embedding_text", wraps=embedding.build_embedding_text
    ) as build:
        result = embedding.embed_chunks(chunks, CONFIG)
        assert build.call_count == len(chunks)
        selected = select_storage_chunks(result)
        assert build.call_count == len(chunks)
    pd.testing.assert_frame_equal(chunks, before)
    pd.testing.assert_frame_equal(result[chunks.columns], chunks.reset_index(drop=True))
    assert result["embedding_text"].tolist() == [
        "제출 방법",
        "시스템 구성도",
        "문의 안내",
    ]
    assert result["embedding"].tolist() == [[5.0, 0.5], [7.0, 0.5], [5.0, 0.5]]
    assert result["embedding_model"].eq(CONFIG.model).all()
    versions = json.loads(result.at[0, "library_versions"])
    assert {
        "python",
        "pandas",
        "numpy",
        "langchain-text-splitters",
        "tiktoken",
        "openai",
        "chromadb",
    } <= versions.keys()
    assert all(isinstance(value, str) and value for value in versions.values())
    client = api.return_value.__enter__.return_value
    sent = [
        text
        for call in client.embeddings.create.call_args_list
        for text in call.kwargs["input"]
    ]
    assert sent == result["embedding_text"].tolist()
    assert result.loc[1, "content"] == "images/a.png"
    pd.testing.assert_frame_equal(selected, result)


def test_failed_batch_keeps_rows_and_allows_next_document(chunks, api, caplog):
    client = api.return_value.__enter__.return_value
    client.embeddings.create.side_effect = [
        APIConnectionError(
            request=httpx.Request("POST", "https://example.invalid/embeddings")
        ),
        SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.1, 0.2])]),
    ]
    result = embedding.embed_chunks(chunks, CONFIG)
    assert result["chunk_id"].tolist() == chunks["chunk_id"].tolist()
    assert result["embedding"].isna().tolist() == [True, True, False]
    assert result["embedding_text"].notna().all()
    errors = [json.loads(record.getMessage()) for record in caplog.records]
    assert {error["chunk_id"] for error in errors} == {"a-text", "a-image"}
    assert select_storage_chunks(result)["document_id"].tolist() == ["doc-b"]


def test_invalid_inputs_keep_failed_rows_without_creating_api_client(
    chunks, api, caplog
):
    chunks.at[12, "content"] = " "
    chunks.at[7, "attributes"] = {}
    chunks.at[99, "content"] = "a" * (embedding.MAX_INPUT_TOKENS + 1)
    result = embedding.embed_chunks(chunks, CONFIG)
    assert len(result) == len(chunks)
    assert result["embedding"].isna().all()
    api.assert_not_called()
    assert len(caplog.records) == 3
    assert select_storage_chunks(result).empty


def test_empty_frame_keeps_schema_and_does_not_call_api(chunks, api):
    result = embedding.embed_chunks(chunks.iloc[:0], CONFIG)
    assert result.empty
    assert result.columns.tolist() == [
        *chunks.columns,
        "embedding_text",
        "embedding",
        "embedding_model",
        "library_versions",
    ]
    api.assert_not_called()


@pytest.mark.parametrize(
    "limit,value", [("MAX_REQUEST_INPUTS", 2), ("MAX_REQUEST_TOKENS", 20)]
)
def test_requests_respect_count_and_total_token_limits(
    chunks, api, monkeypatch, limit, value
):
    monkeypatch.setattr(embedding, limit, value)
    chunks["type"] = "text"
    chunks["content"] = "a" * 10
    result = embedding.embed_chunks(chunks, EmbeddingConfig(CONFIG.model, 100))
    assert result["embedding"].notna().all()
    client = api.return_value.__enter__.return_value
    assert [
        len(call.kwargs["input"]) for call in client.embeddings.create.call_args_list
    ] == [2, 1]


def test_vector_dimension_change_between_requests_is_logged_and_preserved_as_failure(
    chunks, api
):
    client = api.return_value.__enter__.return_value
    client.embeddings.create.side_effect = [
        SimpleNamespace(
            data=[
                SimpleNamespace(index=0, embedding=[0.1, 0.2]),
                SimpleNamespace(index=1, embedding=[0.3, 0.4]),
            ]
        ),
        SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.1])]),
    ]
    result = embedding.embed_chunks(chunks, CONFIG)
    assert result["embedding"].isna().tolist() == [False, False, True]


@pytest.mark.parametrize(
    "vector", [[], [float("nan")], [float("inf")], [True], ["0.1"]]
)
def test_embed_texts_rejects_invalid_vectors(vector):
    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=vector)]
    )
    with pytest.raises(ValueError):
        embedding.embed_texts(["문장"], client=client, model=CONFIG.model)


def test_embed_texts_rejects_missing_response_items():
    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.1, 0.2])]
    )
    with pytest.raises(ValueError, match="인덱스"):
        embedding.embed_texts(["문장1", "문장2"], client=client, model=CONFIG.model)


def test_embed_texts_empty_input_does_not_call_api():
    client = Mock()
    assert embedding.embed_texts([], client=client, model=CONFIG.model) == []
    client.embeddings.create.assert_not_called()


def test_failed_rerun_does_not_reuse_previous_vectors(chunks, api):
    previous = embedding.embed_chunks(chunks, CONFIG)
    client = api.return_value.__enter__.return_value
    client.embeddings.create.side_effect = APIConnectionError(
        request=httpx.Request("POST", "https://example.invalid/embeddings")
    )
    result = embedding.embed_chunks(previous, CONFIG)
    assert previous["embedding"].notna().all()
    assert result["embedding"].isna().all()
    assert select_storage_chunks(result).empty


@pytest.fixture
def pipeline_config(tmp_path, monkeypatch):
    import main

    config = main.load_data_config(
        main.DATA_CONFIG_PATH, project_root=main.PROJECT_ROOT
    )
    input_path = tmp_path / config.input_path.name
    input_path.write_bytes(config.input_path.read_bytes())
    config = replace(
        config,
        input_path=input_path,
        storage=replace(config.storage, persist_directory=tmp_path / "chroma"),
    )
    monkeypatch.setattr(main, "load_data_config", Mock(return_value=config))
    return config


def test_main_saves_pipeline_result_and_reloads_image_caption(api, pipeline_config):
    from main import prepare_data

    result = prepare_data()
    assert isinstance(result.chunks, pd.DataFrame)
    assert result.chunks["type"].tolist() == ["text", "table", "diagram", "image"]
    assert result.chunks["embedding"].notna().all()
    assert result.index_path == pipeline_config.storage.persist_directory
    collection = chromadb.PersistentClient(
        path=str(result.index_path), settings=Settings(anonymized_telemetry=False)
    ).get_collection(pipeline_config.storage.collection_name, embedding_function=None)
    assert set(collection.get()["ids"]) == set(result.chunks["chunk_id"])
    image = result.chunks.loc[result.chunks["type"].eq("image")].iloc[0]
    stored = collection.get(ids=[image["chunk_id"]], include=["documents", "metadatas"])
    assert stored["documents"] == [image["embedding_text"]]
    assert stored["metadatas"][0]["content"] == image["content"]
    assert (
        stored["metadatas"][0]["parsed_document_sha256"]
        == image["parsed_document_sha256"]
    )


def test_pipeline_rerun_replaces_changed_chunks(api, pipeline_config):
    from main import prepare_data

    previous = prepare_data()
    document = json.loads(pipeline_config.input_path.read_text(encoding="utf-8"))
    block = next(block for block in document["blocks"] if block["type"] == "text")
    block["content"] = "변경된 제출 방식: 전자 접수만 허용합니다."
    pipeline_config.input_path.write_text(json.dumps(document), encoding="utf-8")
    result = prepare_data()
    collection = chromadb.PersistentClient(
        path=str(result.index_path), settings=Settings(anonymized_telemetry=False)
    ).get_collection(pipeline_config.storage.collection_name, embedding_function=None)
    assert set(collection.get()["ids"]) == set(result.chunks["chunk_id"])
    obsolete = set(previous.chunks["chunk_id"]) - set(result.chunks["chunk_id"])
    assert obsolete
    assert not collection.get(ids=list(obsolete))["ids"]


def test_pipeline_failed_embedding_keeps_existing_index(api, pipeline_config):
    from main import prepare_data

    previous = prepare_data()
    collection = chromadb.PersistentClient(
        path=str(previous.index_path), settings=Settings(anonymized_telemetry=False)
    ).get_collection(pipeline_config.storage.collection_name, embedding_function=None)
    before = collection.get(include=["documents", "metadatas"])
    client = api.return_value.__enter__.return_value
    client.embeddings.create.side_effect = APIConnectionError(
        request=httpx.Request("POST", "https://example.invalid/embeddings")
    )
    result = prepare_data()
    assert result.index_path is None
    assert result.chunks["embedding"].isna().all()
    assert collection.get(include=["documents", "metadatas"]) == before


def test_pipeline_without_searchable_chunks_skips_api_and_database(
    api, pipeline_config
):
    from main import prepare_data

    document = json.loads(pipeline_config.input_path.read_text(encoding="utf-8"))
    document["blocks"] = [
        block for block in document["blocks"] if block["type"] in {"cover", "toc"}
    ]
    assert document["blocks"]
    pipeline_config.input_path.write_text(json.dumps(document), encoding="utf-8")
    result = prepare_data()
    assert result.index_path is None
    assert result.chunks.empty
    assert "embedding" in result.chunks.columns
    api.assert_not_called()
    assert not pipeline_config.storage.persist_directory.exists()
