"""파서의 CSV·JSON 규격이 데이터 준비와 RAG 검색까지 이어지는지 검사한다."""

import csv
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.data_pipeline import embedding
from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.config import EmbeddingConfig, StorageConfig
from src.data_pipeline.document_input import load_documents
from src.data_pipeline.storage import read_chunks, save_chunks
from src.parsing.document_format import build_document, collect_document_errors
from src.parsing.document_input import METADATA_FIELDS, load_metadata
from src.parsing.postprocessing.block_processing import assign_block_ids
from src.rag.config import RetrievalConfig
from src.rag.search.retrieval import open_collection, retrieve_chunks


@pytest.mark.parametrize("merge_duplicates", [False, True])
def test_parser_metadata_survives_ingestion_and_retrieval(
    tmp_path, monkeypatch, merge_duplicates
):
    csv_path = tmp_path / "data_list.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=METADATA_FIELDS)
        writer.writeheader()
        for name, filename in [("기관A", "a.hwp"), ("기관B", "b.hwp")]:
            writer.writerow(
                {
                    "공고 번호": "20241001798",
                    "공고 차수": "0.0",
                    "사업명": "합성 사업",
                    "사업 금액": "130000000.0",
                    "발주 기관": name,
                    "공개 일자": "2024-10-04 13:51:23",
                    "입찰 참여 시작일": "",
                    "입찰 참여 마감일": "2024-10-15 17:00:00",
                    "사업 요약": "합성 문서",
                    "파일형식": "hwp",
                    "파일명": filename,
                }
            )
    duplicates = {"F001": "F000"} if merge_duplicates else {}
    document_id, metadata = load_metadata(csv_path, duplicates=duplicates)["a.hwp"]
    expected = ["기관A", "기관B"] if merge_duplicates else ["기관A"]
    blocks = [{"type": "text", "text": "제안서는 전자 제출합니다.", "part": "body"}]
    assign_block_ids(blocks, document_id)
    document = build_document(
        blocks,
        document_id,
        "data/raw/documents/a.hwp",
        metadata,
    )
    assert collect_document_errors(document) == []
    path = tmp_path / f"{document_id}.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    chunks = chunk_document(load_documents(path)[0], chunk_size=1500, chunk_overlap=150)

    factory = MagicMock()
    client = factory.return_value.__enter__.return_value
    client.embeddings.create.side_effect = lambda **kwargs: SimpleNamespace(
        data=[
            SimpleNamespace(index=i, embedding=[1.0, 0.0])
            for i in range(len(kwargs["input"]))
        ]
    )
    monkeypatch.setattr(embedding, "OpenAI", factory)
    monkeypatch.setattr(
        embedding.tiktoken,
        "encoding_for_model",
        lambda _: SimpleNamespace(encode=lambda text, **kwargs: range(len(text))),
    )
    model = "text-embedding-3-small"
    embedded = embedding.embed_chunks(chunks, EmbeddingConfig(model, 32))
    storage_config = StorageConfig(tmp_path / "chroma", "rfp_chunks")
    assert save_chunks(embedded, storage_config) == storage_config.persist_directory
    assert (
        read_chunks(storage_config, document_ids=[document_id]).iloc[0]["metadata"][
            "organization"
        ]
        == expected
    )

    retrieval_config = RetrievalConfig(
        persist_directory=storage_config.persist_directory,
        collection_name=storage_config.collection_name,
        embedding_model=model,
        distance_metric="cosine",
        top_k=5,
    )
    collection = open_collection(retrieval_config)
    result = retrieve_chunks(
        "제출 방식은?", config=retrieval_config, collection=collection, client=client
    )
    assert result["chunk_id"].tolist() == chunks["chunk_id"].tolist()
    assert result.iloc[0]["metadata"]["organization"] == expected
