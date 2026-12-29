"""실제 임시 Chroma에서 RAG 실행·스냅샷·재채점까지 연결한다. 외부 API는 대체한다."""

from pathlib import Path
from unittest.mock import MagicMock, Mock

import pandas as pd
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.config import StorageConfig
from src.data_pipeline.document_input import load_documents
from src.data_pipeline.embedding import build_embedding_text
from src.data_pipeline.storage import save_chunks
from src.evaluation import pipeline, topk
from src.evaluation.config import EvaluationConfig
from src.evaluation.results import load_answers, load_json
from src.evaluation.schemas import CRITERIA, AnswerJudgment
from src.rag import pipeline as rag_pipeline
from src.rag import retrieval

ROOT = Path(__file__).resolve().parents[1]


def test_real_index_and_existing_rag_are_used_without_live_api(tmp_path, monkeypatch):
    for relative in (
        "configs/evaluation_rag.yaml",
        "tests/fixtures/evaluation/questions.json",
        "data/synthetic_examples/parsed/F000.json",
        "data/synthetic_examples/parsed/F001.json",
    ):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    documents = load_documents(tmp_path / "data/synthetic_examples/parsed")
    chunks = pd.concat(
        [
            chunk_document(document, chunk_size=1500, chunk_overlap=150)
            for document in documents
        ],
        ignore_index=True,
    )
    chunks["embedding_text"] = chunks.apply(build_embedding_text, axis=1)
    chunks["embedding"] = [[1.0, 0.0] for _ in range(len(chunks))]
    chunks["embedding_model"] = "text-embedding-3-small"
    chunks["library_versions"] = "{}"
    config = StorageConfig(
        tmp_path / "data/synthetic_examples/vector_store", "rfp_chunks", "cosine"
    )
    save_chunks(chunks, config)
    client = Mock()
    monkeypatch.setattr(rag_pipeline, "OpenAI", Mock(return_value=client))
    monkeypatch.setattr(retrieval, "embed_texts", Mock(return_value=[[1.0, 0.0]]))
    model = RunnableLambda(
        lambda messages: AIMessage(
            content="테스트용 답변 [C1]",
            usage_metadata={"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
        )
    )
    model.model_name = "test-model"
    monkeypatch.setattr(rag_pipeline, "create_model", Mock(return_value=model))
    evaluation = EvaluationConfig(
        tmp_path,
        tmp_path / "tests/fixtures/evaluation/questions.json",
        tmp_path / "data/synthetic_examples/parsed",
        tmp_path / "configs/evaluation_rag.yaml",
        tmp_path / "artifacts/experiments",
    )
    directory = pipeline.run_experiment(evaluation)
    runs = load_answers(directory)
    assert runs["status"].eq("completed").all()
    assert runs["total_tokens"].eq(3).all()
    assert all(len(rows) == 5 for rows in runs["retrieved_chunks"])
    assert all(context["sources"] for context in runs["context"])
    assert load_json(directory / "manifest.json")["index"]["chunk_count"] == len(chunks)
    client.close.assert_called_once()
    judge = MagicMock()
    judge.return_value.__enter__.return_value.responses.parse.return_value = Mock(
        model="test-model",
        usage=None,
        output_parsed=AnswerJudgment(
            observed_behavior="answer",
            behavior_reason="답변을 제시함",
            criteria=[
                {
                    "criterion": key,
                    "score": 1,
                    "reason": "테스트",
                    "evidence": [],
                    "issues": [],
                }
                for key in CRITERIA
            ],
        ),
    )
    monkeypatch.setattr(pipeline, "OpenAI", judge)
    scored = pipeline.evaluate_experiment(directory)
    cases = load_json(scored / "evaluations.json")
    assert len(cases) == 10
    assert all(case["status"] == "completed" for case in cases)
    # 재채점에서는 벡터 검색도 다시 수행하지 않는다.
    retrieval.embed_texts.assert_called()
    before = retrieval.embed_texts.call_count
    pipeline.evaluate_experiment(directory)
    assert retrieval.embed_texts.call_count == before

    # k 비교는 질문당 한 번만 검색하고, 답변 생성은 선택한 순위에서 재사용한다.
    monkeypatch.setattr(topk, "OpenAI", MagicMock())
    search = topk.search_topk(evaluation, directory, ks=(5, 10, 20))
    assert retrieval.embed_texts.call_count == before + len(runs)
    ranking = load_json(search / "search.json")
    contexts = load_json(search / "contexts.json")
    assert len(contexts) == 3 * len(runs)
    selected = topk.run_topk_candidate(evaluation, directory, search, k=10)
    assert retrieval.embed_texts.call_count == before + len(runs)
    candidate = load_answers(selected)
    assert candidate["status"].eq("completed").all()
    for row, stored in zip(candidate.itertuples(), ranking, strict=True):
        assert (
            row.retrieved_chunks[0]["chunk_id"]
            == stored["retrieved_chunks"][0]["chunk_id"]
        )
        assert len(row.retrieved_chunks) == min(10, len(stored["retrieved_chunks"]))
    result = pipeline.evaluate_experiment(selected)
    scores = load_json(result / "evaluations.json")
    for record in scores:
        expected = next(
            row
            for row in contexts
            if row["question_id"] == record["question_id"] and row["k"] == 10
        )
        for field in ("context_recall", "context_precision", "all_context_evidence"):
            assert record[field] == expected[field]
