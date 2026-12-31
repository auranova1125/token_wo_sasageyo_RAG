from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from src.common import kure
from src.data_pipeline import embedding
from src.data_pipeline.config import load_config as load_data_config
from src.data_pipeline.pipeline import run_pipeline
from src.rag.config import load_config as load_rag_config
from src.rag.search.retrieval import open_collection, retrieve_chunks

ROOT = Path(__file__).resolve().parents[1]


def test_kure_document_and_query_use_same_revision_without_api(tmp_path, monkeypatch):
    pytest.importorskip("psutil")
    calls = []

    def encode(texts, **kwargs):
        assert kwargs["normalize_embeddings"]
        calls.extend(texts)
        return np.eye(len(texts), kure.KURE_DIMENSIONS)

    model = Mock()
    model.encode.side_effect = encode
    monkeypatch.setattr(kure, "encoder", lambda device: model)
    monkeypatch.setattr(kure, "token_count", lambda text: len(text) + 2)
    monkeypatch.setattr(
        embedding, "OpenAI", Mock(side_effect=AssertionError("API 호출"))
    )
    data = load_data_config("configs/data_pipeline_kure.yaml", project_root=ROOT)
    storage = replace(data.storage, persist_directory=tmp_path / "db")
    data = replace(
        data,
        storage=storage,
        input_path=ROOT / "data/synthetic_examples/parsed",
        embedding=replace(data.embedding, device="cpu"),
    )
    result = run_pipeline(data)
    rag = load_rag_config("configs/rag.yaml", project_root=ROOT)
    retrieval = replace(
        rag.retrieval,
        embedding_model=data.embedding.model,
        persist_directory=storage.persist_directory,
    )
    collection = open_collection(retrieval)
    assert collection.count() == len(result.chunks)
    assert collection.metadata["embedding_revision"] == kure.KURE_REVISION
    assert collection.metadata["embedding_dimensions"] == 1024
    assert collection.metadata["section_weight"] == 0.5
    found = retrieve_chunks(
        "예산은?", config=retrieval, collection=collection, client=None
    )
    assert not found.empty and calls[-1] == "예산은?"
    assert "image" in result.chunks.type.values
    assert all(text in calls for text in result.chunks.embedding_text)
    with pytest.raises(ValueError, match="임베딩 모델"):
        open_collection(replace(retrieval, embedding_model="text-embedding-3-small"))


def test_kure_rejects_over_limit_including_special_tokens(monkeypatch):
    pytest.importorskip("psutil")
    monkeypatch.setattr(kure, "token_count", lambda text: len(text) + 2)
    with pytest.raises(ValueError, match="8192"):
        kure.embed_kure(["가" * 8191], device="cpu", log_module=__name__)
