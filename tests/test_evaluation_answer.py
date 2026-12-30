"""답변 평가의 공통 규격과 재실행 없는 채점을 검사한다."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from pydantic import ValidationError

from src.evaluation import answer, pipeline, reports
from src.evaluation.results import fingerprint, load_json, save_json
from src.evaluation.schemas import CRITERIA, AnswerJudgment

ROOT = Path(__file__).resolve().parents[1]


def judgment():
    return {
        "observed_behavior": "answer",
        "behavior_reason": "요청한 사실을 제시함",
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
                "rag": {
                    "generation": {"model": "test-model"},
                    "retrieval": {"top_k": 5},
                },
                "evaluation": {"judge_model": "test-judge"},
            },
        },
    )
    save_json(
        tmp_path / "answers" / "answers.json",
        [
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
            }
            for question in questions[:2]
        ],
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
    monkeypatch.setattr(pipeline, "OpenAI", factory)
    return client, factory, response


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
    data["criteria"][0]["criterion"] = "citations"
    with pytest.raises(ValidationError, match="네 평가 항목"):
        AnswerJudgment.model_validate(data)


def test_evaluation_records_reason_tokens_and_skips_missing_answers(experiment, model):
    client, factory, _ = model
    directory = pipeline.evaluate_experiment(experiment)
    records = load_json(directory / "evaluations.json")
    assert len(records) == 10
    assert [record["status"] for record in records[:3]] == [
        "completed",
        "completed",
        "skipped",
    ]
    assert records[0]["total_tokens"] == 30
    report = (directory / "evaluations.md").read_text()
    assert "완료 2건 · 건너뜀 8건" in report
    assert "[기대 답변·실제 답변·출처표 보기](../../answers/answers.md#s001)" in report
    assert "<details>" not in report
    assert "원문 근거와 일치" in report
    assert "| [S009](#s009) | 건너뜀 |" in report
    assert len(records[0]["run_id"]) == 8
    assert client.responses.parse.call_count == 2
    request = client.responses.parse.call_args.kwargs
    assert request["store"] is False
    assert request["model"] == "test-judge"
    assert "실제 컨텍스트" in request["instructions"]
    assert "reference_answer" in request["input"][0]["content"][0]["text"]
    client.__exit__.assert_called_once()
    assert load_json(directory / "manifest.json")["prompt_version"] == "judge-v2"
    factory.assert_called_once_with(timeout=60.0, max_retries=2)


def test_regrade_preserves_original_and_rebuilds_with_revised_keys(experiment, model):
    original = load_json(experiment / "questions.json")
    revised = load_json(experiment / "questions.json")
    revised[0]["reference_answer"] = "수정한 기대 답변"
    path = experiment / "revised.json"
    save_json(path, revised)
    result = pipeline.evaluate_experiment(experiment, questions_path=path)
    assert load_json(experiment / "questions.json") == original
    assert load_json(result / "questions.json") == revised
    manifest = load_json(result / "manifest.json")
    assert manifest["source_dataset_sha256"] == fingerprint(original)
    assert manifest["dataset_sha256"] == fingerprint(revised)
    revised[0]["question"] = "다른 질문"
    save_json(path, revised)
    with pytest.raises(ValueError, match="질문 원문"):
        pipeline.evaluate_experiment(experiment, questions_path=path)
    reports.rebuild_reports(experiment)
    assert "수정한 기대 답변" in (result / "evaluations.md").read_text()
    assert "수정한 기대 답변" not in (experiment / "answers" / "answers.md").read_text()
    save_json(result / "questions.json", revised)
    with pytest.raises(ValueError, match="정답지 스냅샷"):
        reports.rebuild_reports(experiment)


def test_model_failure_is_not_zero_and_next_case_still_runs(experiment, model):
    client, _, response = model
    client.responses.parse.side_effect = [ValueError("가짜 채점 오류"), response]
    directory = pipeline.evaluate_experiment(experiment, question_ids=["S001", "S002"])
    records = load_json(directory / "evaluations.json")
    assert records[0]["status"] == "error"
    assert records[0]["judgment"] is None
    assert records[0]["context_recall"] == 0
    assert records[0]["behavior_match"] is None
    assert len(records[0]["retrieval"]) == 3
    assert records[1]["status"] == "completed"
    report = (directory / "evaluations.md").read_text()
    assert "| [S001](#s001) | 오류 |" in report
    assert "가짜 채점 오류" in report
    assert "S003" not in report


def test_all_skipped_does_not_even_open_api_client(experiment, model):
    _, factory, _ = model
    directory = pipeline.evaluate_experiment(experiment, question_ids=["S009"])
    assert load_json(directory / "evaluations.json")[0]["status"] == "skipped"
    factory.assert_not_called()


def test_interrupt_preserves_partial_score_and_closes_client(experiment, model):
    client, _, _ = model
    client.responses.parse.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        pipeline.evaluate_experiment(experiment, question_ids=["S001"])
    directory = next((experiment / "evaluations").iterdir())
    assert load_json(directory / "evaluations.json")[0]["status"] == "interrupted"
    assert load_json(directory / "manifest.json")["status"] == "interrupted"
    assert "중단 1건" in (directory / "evaluations.md").read_text()
    client.__exit__.assert_called_once()


def test_evaluation_comparison_uses_only_common_questions(experiment, model):
    from src.evaluation.analysis import compare_evaluations, load_answer_scores

    first = pipeline.evaluate_experiment(experiment, question_ids=["S001"])
    second = pipeline.evaluate_experiment(experiment, question_ids=["S001", "S002"])
    assert len(load_answer_scores(first)) == 4
    summaries = compare_evaluations([first, second])
    assert summaries["common_questions"].eq(1).all()
    assert len(summaries) == 16
    manifest = load_json(second / "manifest.json")
    manifest["dataset_sha256"] = "different"
    save_json(second / "manifest.json", manifest)
    with pytest.raises(ValueError, match="질문 세트와 원본"):
        compare_evaluations([first, second])


def test_abstention_is_unexpected_even_when_context_is_missing(experiment, model):
    _, _, response = model
    response.output_parsed.observed_behavior = "abstain"
    response.output_parsed.behavior_reason = "필수 자료를 받지 못함"
    directory = pipeline.evaluate_experiment(experiment, question_ids=["S001"])
    record = load_json(directory / "evaluations.json")[0]
    scores = {i["criterion"]: i["score"] for i in record["judgment"]["criteria"]}
    assert record["behavior_match"] is False
    assert scores["accuracy"] is None
    assert scores["completeness"] == 0
    assert record["context_recall"] == 0
    report = (directory / "evaluations.md").read_text()
    assert "근거 없음 1건" in report
    assert "기대와 다른 보류 · 근거 없음 | 1 | [S001](#s001)" in report


def test_judge_receives_actual_and_gold_image_bytes_with_distinct_labels(
    experiment, model
):
    import base64
    import hashlib
    from io import BytesIO

    from PIL import Image

    from src.evaluation.reports import write_answer_report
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

    # 이미지가 검색됐지만 읽기 실패로 모델에 전달되지 않은 경우다.
    run["retrieved_chunks"] = [
        {**block, "document_id": "F001", "chunk_id": "image-hit", "rank": 3}
    ]
    run["context"] = {"sources": [], "content": []}
    report = write_answer_report(
        experiment / "answers", [questions.iloc[0].to_dict()], [run], documents
    ).read_text()
    assert "블록 · 이미지" in report
    assert "3위 | 미전달" in report
    assert f"[원본 이미지](../images/F001/{path.name})" in report
    assert "미전달 | 3위 | 블록 · 이미지" in report


@pytest.mark.parametrize("metadata_id", ["C1", "D1"])
def test_rebuild_links_actual_citations_without_changing_json(
    experiment, model, metadata_id
):
    from src.evaluation.reports import rebuild_reports

    path = experiment / "answers/answers.json"
    runs = load_json(path)
    block = next(
        block
        for block in load_json(experiment / "documents/F001.json")["blocks"]
        if block["block_id"] == "text-001"
    )
    runs[0]["retrieved_chunks"] = [
        {**block, "rank": 2, "document_id": "F001", "chunk_id": "hit"}
    ]
    runs[0]["context"] = {
        "sources": [
            {
                "citation_id": metadata_id,
                "evidence_type": "metadata",
                "document_id": "F001",
            },
            {
                "citation_id": "C2",
                "evidence_type": "content",
                "document_id": "F001",
                "block_id": "text-001",
                "chunk_id": "hit",
            },
        ],
        "content": [
            {
                "type": "text",
                "text": f'[{metadata_id}] 문서 메타데이터\n출처: {{}}\n{{"project_name": "가상 사업"}}',
            },
            {"type": "text", "text": "[C2] 청크 원문\n내용:\n" + block["content"]},
        ],
    }
    save_json(path, runs)
    _, factory, response = model
    response.output_parsed.criteria[0].evidence = ["C2, C20", f"[{metadata_id}], D10"]
    directory = pipeline.evaluate_experiment(experiment, question_ids=["S001"])
    saved = {file: file.read_bytes() for file in (path, directory / "evaluations.json")}
    reports = rebuild_reports(experiment)
    assert all(file.read_bytes() == content for file, content in saved.items())
    factory.assert_called_once()
    answers, evaluations = [file.read_text() for file in reports]
    assert (
        f'<a id="s001-{metadata_id.lower()}"></a>{metadata_id} | — | 문서 메타데이터'
        in answers
    )
    assert (
        f"[{metadata_id}](../../answers/answers.md#s001-{metadata_id.lower()}), D10"
        in evaluations
    )
    assert '<a id="s001-c2"></a>C2 | 2위 | 블록 · 텍스트' in answers
    assert "제출 안내 및 주요 요구 조건" in answers
    assert "2위 | C2 |" in answers
    assert "[C2](../../answers/answers.md#s001-c2) · 블록 · 텍스트 · 2위" in evaluations
    assert "[C2](../../answers/answers.md#s001-c2), C20" in evaluations
    assert "S002" not in evaluations


def test_report_handles_agent_turn_without_search(experiment, model):
    path = experiment / "answers" / "answers.json"
    answers = load_json(path)
    answers[0]["searches"] = []
    save_json(path, answers)
    result = pipeline.evaluate_experiment(experiment, question_ids=["S001"])
    assert "검색 회차 없음" in (result / "evaluations.md").read_text()
