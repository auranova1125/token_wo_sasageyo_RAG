import json
import os
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import chromadb
import httpx
import numpy as np
import pandas as pd
import pytest
import tiktoken
import yaml
from chromadb.config import Settings
from openai import APIConnectionError

from src.common.embedding import embed_texts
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
            "content": ["  제출 방법  ", "a.png", "문의 안내"],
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
    assert result.loc[1, "content"] == "a.png"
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
    errors = [record.event_payload for record in caplog.records]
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


def test_long_table_preserves_rows_and_weights_segments_across_batches(
    chunks, api, monkeypatch, caplog
):
    monkeypatch.setattr(embedding, "MAX_INPUT_TOKENS", 8)
    table = "A\nB\nC\n12345678"
    chunks.at[12, "type"] = "table"
    chunks.at[12, "content"] = table
    client = api.return_value.__enter__.return_value
    client.embeddings.create.side_effect = [
        SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])]),
        SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.0, 1.0])]),
    ]
    with caplog.at_level("INFO", logger="src.data_pipeline.embedding"):
        result = embedding.embed_chunks(chunks.iloc[:1], replace(CONFIG, batch_size=1))
    assert [
        call.kwargs["input"] for call in client.embeddings.create.call_args_list
    ] == [
        ["A\nB\nC\n"],
        ["12345678"],
    ]
    assert result["chunk_id"].tolist() == ["a-text"]
    assert result.at[0, "content"] == result.at[0, "embedding_text"] == table
    assert result.at[0, "embedding"] == pytest.approx([0.6, 0.8])
    split = next(
        record.event_payload
        for record in caplog.records
        if record.event_payload["event"] == "embedding_table_split"
    )
    assert split["segment_token_counts"] == [6, 8]


def test_long_single_row_splits_at_unicode_boundaries_without_losing_text():
    encoding = tiktoken.encoding_for_model(CONFIG.model)
    text = "| 항목 | 설명 |\r\n| 1 | " + "검수📋" * 3000 + " |\r\n| 2 | 완료 |"
    segments = embedding._split_table(text, encoding)
    assert len(segments) > 2
    assert segments[0] == "| 항목 | 설명 |\r\n"
    assert "".join(segments) == text
    assert all(
        0 < len(encoding.encode(segment)) <= embedding.MAX_INPUT_TOKENS
        for segment in segments
    )


def test_zero_average_table_vector_is_rejected(chunks, api, monkeypatch, caplog):
    monkeypatch.setattr(embedding, "MAX_INPUT_TOKENS", 4)
    chunks.at[12, "type"] = "table"
    chunks.at[12, "content"] = "abc\ndefg"
    client = api.return_value.__enter__.return_value
    client.embeddings.create.side_effect = [
        SimpleNamespace(
            data=[
                SimpleNamespace(index=0, embedding=[1.0, 0.0]),
                SimpleNamespace(index=1, embedding=[-1.0, 0.0]),
            ]
        )
    ]
    result = embedding.embed_chunks(chunks.iloc[:1], CONFIG)
    assert result.at[0, "embedding"] is None
    assert "정규화" in caplog.records[-1].event_payload["reason"]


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


@pytest.mark.parametrize("filename", ["images/a.png", "../a.png", r"C:\images\a.png"])
def test_invalid_image_filename_does_not_get_embedded(chunks, api, caplog, filename):
    chunks.at[7, "content"] = filename
    result = embedding.embed_chunks(chunks, CONFIG)
    assert result.loc[1, "embedding"] is None
    assert result.loc[[0, 2], "embedding"].notna().all()
    assert any(
        record.event_payload.get("chunk_id") == "a-image" for record in caplog.records
    )
    assert select_storage_chunks(result)["document_id"].tolist() == ["doc-b"]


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
        embed_texts(["문장"], client=client, model=CONFIG.model)


@pytest.mark.parametrize("indices", [[0], [0, 0], [0, 2], [0, 1, 2]])
def test_embed_texts_rejects_missing_or_invalid_response_indices(indices):
    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=index, embedding=[0.1, 0.2]) for index in indices]
    )
    with pytest.raises(ValueError, match="인덱스"):
        embed_texts(["문장1", "문장2"], client=client, model=CONFIG.model)


def test_embed_texts_empty_input_does_not_call_api():
    client = Mock()
    assert embed_texts([], client=client, model=CONFIG.model) == []
    client.embeddings.create.assert_not_called()


def test_common_embedding_restores_input_order_and_rejects_dimension_mismatch():
    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[
            SimpleNamespace(index=1, embedding=[0.3, 0.4]),
            SimpleNamespace(index=0, embedding=[0.1, 0.2]),
        ]
    )
    assert embed_texts(["문서", "질문"], client=client, model=CONFIG.model) == [
        [0.1, 0.2],
        [0.3, 0.4],
    ]
    client.embeddings.create.assert_called_once_with(
        model=CONFIG.model, input=["문서", "질문"], encoding_format="float"
    )
    client.embeddings.create.return_value.data[0].embedding = [0.3]
    with pytest.raises(ValueError, match="차원"):
        embed_texts(["문서", "질문"], client=client, model=CONFIG.model)


@pytest.mark.parametrize("has_usage", [True, False])
def test_embedding_logs_response_usage_in_the_calling_package(caplog, has_usage):
    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.1, 0.2])],
        usage=SimpleNamespace(prompt_tokens=7, total_tokens=7) if has_usage else None,
    )
    with caplog.at_level("INFO", logger="src.data_pipeline.embedding"):
        result = embed_texts(
            ["질문"],
            client=client,
            model=CONFIG.model,
            log_module="src.data_pipeline.embedding",
        )
    assert result == [[0.1, 0.2]]
    event = caplog.records[-1].event_payload
    assert event["event"] == "token_usage"
    assert event["api"] == "embeddings"
    assert event["input_count"] == 1
    if has_usage:
        assert event["usage_source"] == "api"
        assert event["usage"] == {
            "input_tokens": 7,
            "output_tokens": 0,
            "total_tokens": 7,
        }
    else:
        assert event["usage_source"] == "unavailable"
        assert event["usage"] is None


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
    from src.data_pipeline import __main__ as data_main

    config = data_main.load_config(
        data_main.CONFIG_PATH, project_root=data_main.PROJECT_ROOT
    )
    sample_path = data_main.PROJECT_ROOT / "data/synthetic_examples/parsed/F001.json"
    input_path = tmp_path / sample_path.name
    input_path.write_bytes(sample_path.read_bytes())
    config = replace(
        config,
        input_path=input_path,
        storage=replace(config.storage, persist_directory=tmp_path / "chroma"),
    )
    monkeypatch.setattr(data_main, "load_config", Mock(return_value=config))
    monkeypatch.setattr(
        data_main, "LOG_PATH", tmp_path / "logs" / "data_pipeline.jsonl"
    )
    return config


def test_data_pipeline_entrypoint_saves_and_reloads_image_caption(api, pipeline_config):
    from src.data_pipeline.__main__ import prepare_data

    result = prepare_data()
    assert isinstance(result.chunks, pd.DataFrame)
    assert result.chunks["type"].tolist() == [
        "text",
        "table",
        "schedule",
        "diagram",
        "image",
    ]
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
    from src.data_pipeline.__main__ import prepare_data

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


def test_directory_pipeline_adds_all_documents_and_keeps_other_stored_documents(
    api, pipeline_config, tmp_path
):
    from src.data_pipeline.pipeline import run_pipeline

    document = json.loads(pipeline_config.input_path.read_text(encoding="utf-8"))
    document["document_id"] = "F099"
    previous_file = tmp_path / "F099.json"
    previous_file.write_text(json.dumps(document), encoding="utf-8")
    previous = run_pipeline(replace(pipeline_config, input_path=previous_file))

    folder = tmp_path / "parsed"
    nested = folder / "nested"
    nested.mkdir(parents=True)
    for document_id, parent in (("F000", folder), ("F001", nested)):
        document["document_id"] = document_id
        (parent / f"{document_id}.json").write_text(
            json.dumps(document), encoding="utf-8"
        )

    config = replace(pipeline_config, input_path=folder)
    result = run_pipeline(config)
    assert set(result.chunks["document_id"]) == {"F000", "F001"}
    assert result.chunks["embedding"].notna().all()
    collection = chromadb.PersistentClient(
        path=str(result.index_path), settings=Settings(anonymized_telemetry=False)
    ).get_collection(config.storage.collection_name, embedding_function=None)
    assert set(collection.get()["ids"]) == set(previous.chunks["chunk_id"]) | set(
        result.chunks["chunk_id"]
    )
    rerun = run_pipeline(config)
    assert rerun.chunks["chunk_id"].tolist() == result.chunks["chunk_id"].tolist()
    assert collection.count() == len(previous.chunks) + len(result.chunks)


def test_directory_validation_failure_happens_before_embedding_or_storage(
    api, pipeline_config, tmp_path
):
    from src.data_pipeline.pipeline import run_pipeline

    folder = tmp_path / "parsed"
    folder.mkdir()
    document = json.loads(pipeline_config.input_path.read_text(encoding="utf-8"))
    document["document_id"] = "F000"
    (folder / "F000.json").write_text(json.dumps(document), encoding="utf-8")
    (folder / "F001.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        run_pipeline(replace(pipeline_config, input_path=folder))
    api.assert_not_called()
    assert not pipeline_config.storage.persist_directory.exists()


def test_pipeline_failed_embedding_keeps_existing_index(api, pipeline_config):
    from src.data_pipeline.__main__ import prepare_data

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


def test_partial_table_failure_preserves_index_and_retry_returns_whole_table(
    api, pipeline_config, monkeypatch, caplog
):
    from src.data_pipeline.pipeline import run_pipeline
    from src.rag.config import ContextConfig, RetrievalConfig
    from src.rag.pipeline import build_ranked_context
    from src.rag.search.retrieval import open_collection, retrieve_chunks

    document = json.loads(pipeline_config.input_path.read_text())
    table = next(block for block in document["blocks"] if block["type"] == "table")
    table["content"] = "항목 | 값\n사업비 | 50\n검수 | 완료"
    document["blocks"] = [table]
    pipeline_config.input_path.write_text(json.dumps(document, ensure_ascii=False))
    # 표를 나눈 요청 수를 세므로 섹션 요청은 끈다.
    config = replace(
        pipeline_config,
        embedding=replace(pipeline_config.embedding, batch_size=1, section_weight=0.0),
    )
    previous = run_pipeline(config)
    retrieval = RetrievalConfig(
        persist_directory=config.storage.persist_directory,
        collection_name=config.storage.collection_name,
        embedding_model=config.embedding.model,
        top_k=1,
    )
    collection = open_collection(retrieval)
    fields = ["documents", "metadatas", "embeddings"]
    before = collection.get(include=fields)
    client = api.return_value.__enter__.return_value
    response = client.embeddings.create.side_effect
    monkeypatch.setattr(embedding, "MAX_INPUT_TOKENS", 10)
    # 첫 구간과 마지막 구간이 성공해도 중간 구간이 없으면 저장하지 않는다.
    client.embeddings.create.side_effect = [
        response(input=["항목 | 값\n"]),
        APIConnectionError(
            request=httpx.Request("POST", "https://example.invalid/embeddings")
        ),
        response(input=["검수 | 완료"]),
    ]
    failed = run_pipeline(config)
    assert failed.index_path is None
    assert failed.chunks.at[0, "embedding"] is None
    after = collection.get(include=fields)
    np.testing.assert_array_equal(after.pop("embeddings"), before.pop("embeddings"))
    assert after == before
    error = next(
        record.event_payload
        for record in caplog.records
        if record.event_payload["event"] == "embedding_failed"
    )
    assert error["segment_index"] == 1
    assert error["token_count"] == len("사업비 | 50\n")
    assert "APIConnectionError" in error["reason"]

    # 같은 원문을 재시도하면 청크 ID가 유지되고 검색 결과로 표 전체가 전달된다.
    client.embeddings.create.side_effect = response
    retried = run_pipeline(config)
    assert retried.chunks["chunk_id"].tolist() == previous.chunks["chunk_id"].tolist()
    assert collection.count() == 1
    hits = retrieve_chunks(
        "검수 결과는?", config=retrieval, collection=collection, client=client
    )
    context = build_ranked_context(
        hits,
        ContextConfig(image_directory=config.input_path.parent, metadata_fields=()),
        project_root=config.input_path.parent,
    )
    assert hits.at[0, "content"] == table["content"]
    assert context.content[0]["text"].endswith(table["content"])


def test_pipeline_without_searchable_chunks_skips_api_and_database(
    api, pipeline_config
):
    from src.data_pipeline.__main__ import prepare_data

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


@pytest.fixture
def notebook_cells():
    from src.data_pipeline import __main__ as data_main

    notebook = json.loads(
        (data_main.PROJECT_ROOT / "notebooks/baseline/data_pipeline.ipynb").read_text(
            encoding="utf-8"
        )
    )
    return [
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    ]


@pytest.fixture
def notebook_project(tmp_path, pipeline_config, monkeypatch):
    from src.data_pipeline import __main__ as data_main

    root = tmp_path / "notebook-project"
    (root / "configs").mkdir(parents=True)
    (root / "notebooks/baseline").mkdir(parents=True)
    (root / "src").symlink_to(data_main.PROJECT_ROOT / "src", target_is_directory=True)
    data = yaml.safe_load(data_main.CONFIG_PATH.read_text(encoding="utf-8"))
    data["input_path"] = str(pipeline_config.input_path)
    data["storage"]["persist_directory"] = str(
        pipeline_config.storage.persist_directory
    )
    (root / "configs/data_pipeline.yaml").write_text(
        yaml.safe_dump(data), encoding="utf-8"
    )
    (root / ".env").write_text("OPENAI_API_KEY=notebook-env-key\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "notebook-existing-key")
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.chdir(root / "notebooks/baseline")
    monkeypatch.setattr(
        data_main,
        "prepare_data",
        Mock(side_effect=AssertionError("노트북은 CLI 진입점에 의존하면 안 됩니다.")),
    )
    return root


def test_notebook_displays_current_logs_chunks_and_persisted_results(
    api, pipeline_config, notebook_cells, notebook_project
):
    log_path = notebook_project / "artifacts/logs/data_pipeline.jsonl"
    log_path.parent.mkdir(parents=True)
    log_path.write_text('{"event": "previous_run"}\n', encoding="utf-8")
    namespace = {}
    with patch("IPython.display.display"):
        for cell in notebook_cells:
            exec(compile(cell, "data_pipeline.ipynb", "exec"), namespace)  # noqa: S102 - 저장소의 노트북 셀을 모의 API로 검증한다.
    assert "previous_run" not in namespace["run_logs"]["event"].tolist()
    assert namespace["run_logs"]["event"].iloc[-1] == "pipeline_completed"
    assert len(namespace["chunk_view"]) == 5
    assert (
        namespace["chunk_view"]["content_length"].tolist()
        == namespace["chunks"]["content"].str.len().tolist()
    )
    assert (
        namespace["chunk_view"]["embedding_text_length"].tolist()
        == namespace["chunks"]["embedding_text"].str.len().tolist()
    )
    assert namespace["result"].index_path == pipeline_config.storage.persist_directory
    assert set(namespace["stored_chunks"]["chunk_id"]) == set(
        namespace["chunks"]["chunk_id"]
    )
    client = api.return_value.__enter__.return_value
    client.embeddings.create.assert_called_once()


@pytest.mark.parametrize("failure", ["input", "config"])
def test_notebook_shows_failure_logs_and_reraises(
    api, pipeline_config, notebook_cells, notebook_project, failure
):
    if failure == "input":
        pipeline_config.input_path.write_text("{}", encoding="utf-8")
    else:
        (notebook_project / "configs/data_pipeline.yaml").write_text(
            "[]", encoding="utf-8"
        )
    namespace = {}
    with patch("IPython.display.display"), pytest.raises((ValueError, TypeError)):
        for cell in notebook_cells:
            exec(compile(cell, "data_pipeline.ipynb", "exec"), namespace)  # noqa: S102 - 저장소의 노트북 셀을 모의 API로 검증한다.
    error = namespace["run_logs"].iloc[-1]
    assert error["event"] == (
        "pipeline_failed" if failure == "input" else "configuration_failed"
    )
    if failure == "input":
        assert error["stage"] == "input"
    assert error["level"] == "ERROR"
    assert error["exception"]
    api.assert_not_called()


def test_notebook_empty_result_skips_api_and_index_read(
    api, pipeline_config, notebook_cells, notebook_project
):
    document = json.loads(pipeline_config.input_path.read_text(encoding="utf-8"))
    document["blocks"] = [
        block for block in document["blocks"] if block["type"] in {"cover", "toc"}
    ]
    pipeline_config.input_path.write_text(json.dumps(document), encoding="utf-8")
    namespace = {}
    with patch("IPython.display.display"):
        for cell in notebook_cells:
            exec(compile(cell, "data_pipeline.ipynb", "exec"), namespace)  # noqa: S102 - 저장소의 노트북 셀을 모의 API로 검증한다.
    assert namespace["chunk_view"].empty
    assert namespace["stored_chunks"].empty
    assert namespace["result"].index_path is None
    api.assert_not_called()
    assert not pipeline_config.storage.persist_directory.exists()


@pytest.mark.parametrize("existing_key", [None, "already-configured-key"])
def test_data_pipeline_entrypoint_loads_dotenv_and_preserves_environment(
    api, pipeline_config, tmp_path, monkeypatch, existing_key
):
    from src.data_pipeline import __main__ as data_main

    (tmp_path / ".env").write_text("OPENAI_API_KEY=dotenv-test-key\n", encoding="utf-8")
    monkeypatch.setattr(data_main, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", existing_key or "temporary-key")
    if existing_key is None:
        monkeypatch.delenv("OPENAI_API_KEY")
    seen_keys = []
    context = api.return_value

    def client_with_environment(**kwargs):
        seen_keys.append(os.environ.get("OPENAI_API_KEY"))
        return context

    api.side_effect = client_with_environment
    data_main.main(["run"])
    assert seen_keys == [existing_key or "dotenv-test-key"]
    assert pipeline_config.storage.persist_directory.is_dir()


@pytest.mark.parametrize("ending", ["종료", EOFError, KeyboardInterrupt])
def test_root_entrypoint_handles_questions_without_running_data_pipeline(
    api, tmp_path, monkeypatch, capsys, ending
):
    import main
    from src.data_pipeline import pipeline
    from src.rag.schemas import RagResult

    run = Mock(
        side_effect=AssertionError("루트 진입점에서 데이터 준비를 실행하면 안 됩니다.")
    )
    monkeypatch.setattr(pipeline, "run_pipeline", run)
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(main, "configure_logging", Mock())
    monkeypatch.setattr(main, "load_config", Mock(return_value=object()))
    monkeypatch.setattr(
        main, "open_rag_chain", Mock(side_effect=lambda config: nullcontext(object()))
    )
    answer = Mock(return_value=RagResult("테스트 RAG 답변", []))
    monkeypatch.setattr(main, "run_rag", answer)
    inputs = iter(["   ", "제출 기한은?", "사업 예산은?", ending])

    def read_question(prompt):
        value = next(inputs)
        if isinstance(value, str):
            return value
        raise value

    monkeypatch.setattr(
        main, "PromptSession", Mock(return_value=Mock(prompt=read_question))
    )
    main.main()
    output = capsys.readouterr().out
    assert output.count("테스트 RAG 답변") == 2
    assert answer.call_count == 2
    assert "종료합니다." in output
    run.assert_not_called()
    api.assert_not_called()


def test_invalid_chunking_is_logged_with_document_and_stage(
    api, pipeline_config, monkeypatch
):
    from src.data_pipeline import __main__ as data_main

    config = replace(
        pipeline_config, chunking=replace(pipeline_config.chunking, chunk_size=0)
    )
    monkeypatch.setattr(data_main, "load_config", Mock(return_value=config))
    with pytest.raises(ValueError, match="chunk_size"):
        data_main.prepare_data()
    events = [json.loads(line) for line in data_main.LOG_PATH.read_text().splitlines()]
    chunking_error = next(
        event for event in events if event["event"] == "chunking_failed"
    )
    assert chunking_error["document_id"] == "F001"
    assert events[-1]["stage"] == "chunking"
    api.assert_not_called()


@pytest.fixture
def section_chunks(chunks):
    """표 둘은 같은 섹션, 하나는 섹션이 없고, 본문은 섹션이 있어도 섞지 않는다."""
    rows = pd.concat([chunks.iloc[[0]]] * 4, ignore_index=True)
    rows["chunk_id"] = ["text", "table-a", "diagram-b", "table-c"]
    rows["type"] = ["text", "table", "diagram", "table"]
    rows["content"] = ["본문", "표 하나", "도식 둘둘", "표"]
    rows["position"] = [
        {"section": s} for s in ("1. 개요", " 1. 개요 ", "1. 개요", None)
    ]
    return rows


def test_section_vector_is_mixed_into_visual_blocks_only(section_chunks, api):
    config = replace(CONFIG, section_weight=0.5)
    result = embedding.embed_chunks(section_chunks, config)

    def unit(vector):
        return np.asarray(vector) / np.linalg.norm(vector)

    def mixed(text):
        return unit(unit([len(text), 0.5]) + 0.5 * unit([len("1. 개요"), 0.5]))

    assert result.at[0, "embedding"] == [2.0, 0.5]
    np.testing.assert_allclose(result.at[1, "embedding"], mixed("표 하나"))
    np.testing.assert_allclose(result.at[2, "embedding"], mixed("도식 둘둘"))
    assert result.at[3, "embedding"] == [1.0, 0.5]
    assert result["embedding_text"].tolist() == section_chunks["content"].tolist()
    assert result["section_weight"].eq(0.5).all()
    client = api.return_value.__enter__.return_value
    sent = [
        text
        for call in client.embeddings.create.call_args_list
        for text in call.kwargs["input"]
    ]
    assert sent.count("1. 개요") == 1


def test_failed_section_request_defers_only_mixed_chunks(section_chunks, api, caplog):
    client = api.return_value.__enter__.return_value
    respond = client.embeddings.create.side_effect

    def create(**kwargs):
        if "1. 개요" in kwargs["input"]:
            raise APIConnectionError(
                request=httpx.Request("POST", "https://example.invalid/embeddings")
            )
        return respond(**kwargs)

    client.embeddings.create.side_effect = create
    result = embedding.embed_chunks(section_chunks, replace(CONFIG, section_weight=0.5))
    assert result["embedding"].isna().tolist() == [False, True, True, False]
    failed = [
        record.event_payload["chunk_id"]
        for record in caplog.records
        if record.event_payload["event"] == "embedding_failed"
    ]
    assert failed == ["table-a", "diagram-b"]
