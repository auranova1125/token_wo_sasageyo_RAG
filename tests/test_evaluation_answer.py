"""사람·자동 답변 평가의 공통 규격과 재실행 없는 채점을 검사한다."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from pydantic import ValidationError

from src.evaluation import answer
from src.evaluation.results import fingerprint, load_json, save_json
from src.evaluation.schemas import CRITERIA, AnswerJudgment

ROOT = Path(__file__).resolve().parents[1]


def judgment():
    return {
        "observed_behavior": "answer",
        "criteria": [
            {
                "criterion": criterion,
                "score": 2,
                "reason": "원문 근거와 일치",
                "evidence": ["C1"],
                "issues": [],
            }
            for criterion in CRITERIA
        ],
    }


@pytest.fixture
def experiment(tmp_path):
    questions = load_json(ROOT / "tests/fixtures/evaluation/questions.json")
    docs = [
        load_json(ROOT / f"data/synthetic_examples/parsed/{did}.json")
        for did in ("F000", "F001")
    ]
    save_json(tmp_path / "questions.json", questions)
    for doc in docs:
        save_json(tmp_path / "documents" / f"{doc['document_id']}.json", doc)
    save_json(
        tmp_path / "manifest.json",
        {
            "experiment_id": "test-experiment",
            "dataset_sha256": fingerprint(questions),
            "corpus_sha256": "corpus",
            "documents": {doc["document_id"]: fingerprint(doc) for doc in docs},
            "images": {},
            "settings": {
                "rag": {"generation": {"model": "test-model"}},
                "evaluation": {"judge_model": "test-judge"},
            },
        },
    )
    for ordinal, question in enumerate(questions[:2], 1):
        save_json(
            tmp_path / "runs" / f"{ordinal:04d}.json",
            {
                "question_id": question["question_id"],
                "question": question["question"],
                "status": "completed",
                "answer": "원문에 근거한 답변 [C1]",
                "context": {
                    "content": [{"type": "text", "text": "[C1] 원문 근거"}],
                    "sources": [],
                },
                "retrieved_chunks": [],
            },
        )
    return tmp_path


@pytest.fixture
def model(monkeypatch):
    response = SimpleNamespace(
        model="test-judge",
        output_parsed=AnswerJudgment.model_validate(judgment()),
        usage=SimpleNamespace(input_tokens=20, output_tokens=10),
    )
    client = MagicMock()
    client.responses.parse.return_value = response
    client.__enter__.return_value = client
    factory = Mock(return_value=client)
    monkeypatch.setattr(answer, "OpenAI", factory)
    return client, factory, response


def test_human_reviews_preserve_null_reason_and_previous_scores(experiment):
    reviews = answer.create_human_reviews(experiment, question_ids=["S001"])
    assert len(reviews) == 5
    assert reviews["score"].isna().all()
    with pytest.raises(ValueError, match="검토 완료"):
        answer.save_human_reviews(experiment, reviews, reviewer="검토자")
    reviews["observed_behavior"] = "answer"
    reviews["reason"] = "기대 사실과 원문 근거에 일치"
    reviews["score"] = 2
    reviews.loc[reviews["criterion"].eq("citations"), "score"] = None
    first = answer.save_human_reviews(experiment, reviews, reviewer="검토자")
    second = answer.save_human_reviews(experiment, reviews, reviewer="검토자")
    assert first != second
    record = load_json(first / "cases.json")[0]
    assert (
        next(
            item
            for item in record["judgment"]["criteria"]
            if item["criterion"] == "citations"
        )["score"]
        is None
    )
    with pytest.raises(ValueError, match="평가자"):
        answer.save_human_reviews(experiment, reviews, reviewer="")


def test_invalid_or_duplicate_criteria_are_rejected():
    data = judgment()
    data["criteria"][0]["score"] = True
    with pytest.raises(ValidationError):
        AnswerJudgment.model_validate(data)
    data = judgment()
    data["criteria"][0]["reason"] = " "
    with pytest.raises(ValidationError):
        AnswerJudgment.model_validate(data)
    data = judgment()
    data["criteria"][0]["criterion"] = "behavior"
    with pytest.raises(ValidationError, match="다섯 평가 항목"):
        AnswerJudgment.model_validate(data)


def test_automatic_evaluation_records_reason_tokens_and_skips_missing_answers(
    experiment, model
):
    client, factory, _ = model
    directory = answer.evaluate_answers(experiment)
    records = load_json(directory / "cases.json")
    assert len(records) == 10
    assert [record["status"] for record in records[:3]] == [
        "completed",
        "completed",
        "skipped",
    ]
    assert records[0]["total_tokens"] == 30
    report = (directory / "automatic.md").read_text()
    assert "완료 2건 · 건너뜀 8건" in report
    assert "원문에 근거한 답변 [C1]" in report
    assert "원문 근거와 일치" in report
    assert "| S009 | 건너뜀 |" in report
    assert len(records[0]["run_id"]) == 8
    assert client.responses.parse.call_count == 2
    request = client.responses.parse.call_args.kwargs
    assert request["store"] is False
    assert request["model"] == "test-judge"
    assert "실제 컨텍스트" in request["instructions"]
    assert "reference_answer" in request["input"][0]["content"][0]["text"]
    client.__exit__.assert_called_once()
    assert load_json(directory / "manifest.json")["prompt_version"] == "judge-v1"
    factory.assert_called_once_with(timeout=60.0, max_retries=2)


def test_model_failure_is_not_zero_and_next_case_still_runs(experiment, model):
    client, _, response = model
    client.responses.parse.side_effect = [ValueError("가짜 채점 오류"), response]
    directory = answer.evaluate_answers(experiment, question_ids=["S001", "S002"])
    records = load_json(directory / "cases.json")
    assert records[0]["status"] == "error"
    assert records[0]["judgment"] is None
    assert records[1]["status"] == "completed"
    report = (directory / "automatic.md").read_text()
    assert "| S001 | 오류 |" in report
    assert "가짜 채점 오류" in report
    assert "S003" not in report


def test_all_skipped_does_not_even_open_api_client(experiment, model):
    _, factory, _ = model
    directory = answer.evaluate_answers(experiment, question_ids=["S009"])
    assert load_json(directory / "cases.json")[0]["status"] == "skipped"
    factory.assert_not_called()


def test_interrupt_preserves_partial_score_and_closes_client(experiment, model):
    client, _, _ = model
    client.responses.parse.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        answer.evaluate_answers(experiment, question_ids=["S001"])
    directory = next((experiment / "evaluations").iterdir())
    assert load_json(directory / "cases.json")[0]["status"] == "interrupted"
    assert load_json(directory / "manifest.json")["status"] == "interrupted"
    assert "중단 1건" in (directory / "automatic.md").read_text()
    client.__exit__.assert_called_once()


def test_human_and_automatic_reviews_can_be_compared(experiment, model):
    from src.evaluation.analysis import (
        compare_answer_experiments,
        compare_reviews,
        load_answer_scores,
    )

    reviews = answer.create_human_reviews(experiment, question_ids=["S001"])
    reviews["observed_behavior"] = "answer"
    reviews["reason"] = "사람이 확인한 근거"
    reviews["score"] = 1
    human = answer.save_human_reviews(experiment, reviews, reviewer="검토자")
    automatic = answer.evaluate_answers(experiment, question_ids=["S001", "S002"])
    assert len(load_answer_scores(human)) == 5
    compared = compare_reviews(human, automatic)
    paired = compared.loc[compared["question_id"].eq("S001")]
    assert paired["score_difference"].eq(1).all()
    assert not paired["agreement"].any()
    summaries = compare_answer_experiments([human, automatic])
    assert summaries["common_questions"].eq(1).all()
    assert set(summaries["mean_score"]) == {1, 2}
    manifest = load_json(automatic / "manifest.json")
    manifest["dataset_sha256"] = "different"
    save_json(automatic / "manifest.json", manifest)
    with pytest.raises(ValueError, match="질문 세트와 원본"):
        compare_reviews(human, automatic)


def test_judge_receives_actual_and_gold_image_bytes_with_distinct_labels(
    experiment, model
):
    import base64
    import hashlib
    from io import BytesIO

    from PIL import Image

    from src.evaluation.results import load_snapshot

    image = Image.new("RGB", (1, 1), "white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    data = buffer.getvalue()
    doc = load_json(experiment / "documents/F001.json")
    block = next(block for block in doc["blocks"] if block["type"] == "image")
    path = experiment / "images/F001" / block["content"]
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    questions = load_json(experiment / "questions.json")
    questions[0]["evidence_groups"] = [
        {
            "description": "시각 근거",
            "alternatives": [
                {"kind": "image", "document_id": "F001", "block_id": block["block_id"]}
            ],
        }
    ]
    save_json(experiment / "questions.json", questions)
    manifest = load_json(experiment / "manifest.json")
    manifest["dataset_sha256"] = fingerprint(questions)
    manifest["images"] = {f"F001/{path.name}": hashlib.sha256(data).hexdigest()}
    save_json(experiment / "manifest.json", manifest)
    _, questions, runs, documents = load_snapshot(experiment)
    run = runs.iloc[0].to_dict()
    run["context"]["content"] += [
        {"type": "text", "text": "[C2] 원본 이미지"},
        {
            "type": "image",
            "mime_type": "image/png",
            "base64": base64.b64encode(data).decode(),
        },
    ]
    inputs = answer._judge_input(
        questions.iloc[0].to_dict(), run, documents, experiment
    )[0]["content"]
    images = [item for item in inputs if item["type"] == "input_image"]
    assert len(images) == 2
    assert images[0]["image_url"] == images[1]["image_url"]
    labels = [item["text"] for item in inputs if item["type"] == "input_text"]
    assert any("실제 전달 컨텍스트 이미지: [C2]" in text for text in labels)
    assert any("정답 원본 이미지: F001/" in text for text in labels)
    assert base64.b64encode(data).decode() not in inputs[0]["text"]
