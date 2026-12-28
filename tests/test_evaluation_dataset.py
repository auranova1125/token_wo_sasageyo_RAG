import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.evaluation.dataset import load_questions, validate_questions
from src.evaluation.schemas import EvaluationQuestion

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = PROJECT_ROOT / "evaluation/datasets/synthetic_questions.json"
DOCUMENTS_DIRECTORY = PROJECT_ROOT / "data/synthetic_examples/parsed"


@pytest.fixture
def questions():
    return json.loads(DATASET_PATH.read_text(encoding="utf-8"))


def load_modified_questions(tmp_path, questions):
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(questions, ensure_ascii=False), encoding="utf-8")
    return load_questions(path, documents_directory=DOCUMENTS_DIRECTORY)


def test_synthetic_questions_preserve_required_and_alternative_evidence():
    questions = load_questions(DATASET_PATH, documents_directory=DOCUMENTS_DIRECTORY)
    assert questions.columns.tolist() == list(EvaluationQuestion.__annotations__)
    assert questions["question_id"].tolist() == [
        f"S{index:03d}" for index in range(1, 11)
    ]
    assert len(questions.loc[4, "evidence_groups"]) == 1
    assert len(questions.loc[4, "evidence_groups"][0]["alternatives"]) == 2
    assert len(questions.loc[5, "evidence_groups"]) == 2
    assert questions.loc[8, "evidence_groups"] == []
    assert questions.loc[8, "expected_behaviors"] == ["abstain"]
    assert questions.loc[9, "expected_behaviors"] == ["clarify", "answer"]


def test_empty_dataset_and_old_question_string_list_are_rejected():
    with pytest.raises(ValueError, match="하나 이상"):
        validate_questions([])
    with pytest.raises(ValidationError):
        validate_questions(["제출 방식은?"])


@pytest.mark.parametrize("field", ["question_id", "question", "reference_answer"])
def test_blank_required_text_is_rejected(questions, field):
    questions[0][field] = "  "
    with pytest.raises(ValueError, match=field):
        validate_questions(questions)


def test_duplicate_question_id_is_rejected(questions):
    questions.append(deepcopy(questions[0]))
    with pytest.raises(ValueError, match="중복된 question_id"):
        validate_questions(questions)


def test_unknown_fields_and_behavior_are_rejected(questions):
    invalid = deepcopy(questions)
    invalid[0]["question_note"] = "사용하지 않는 필드"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        validate_questions(invalid)
    questions[0]["expected_behaviors"] = ["guess"]
    with pytest.raises(ValidationError):
        validate_questions(questions)


@pytest.mark.parametrize("field", ["tags", "expected_behaviors"])
@pytest.mark.parametrize("duplicate", [False, True])
def test_empty_or_duplicate_labels_are_rejected(questions, field, duplicate):
    if duplicate:
        questions[0][field] *= 2
    else:
        questions[0][field] = []
    with pytest.raises(ValueError, match=field):
        validate_questions(questions)


def test_answerable_question_requires_evidence(questions):
    questions[0]["evidence_groups"] = []
    with pytest.raises(ValueError, match="정답 근거"):
        validate_questions(questions)


def test_evidence_group_requires_alternative(questions):
    questions[0]["evidence_groups"][0]["alternatives"] = []
    with pytest.raises(ValueError, match="alternatives"):
        validate_questions(questions)


@pytest.mark.parametrize("quotes", [[], ["   "]])
def test_block_evidence_requires_nonblank_quotes(questions, quotes):
    questions[0]["evidence_groups"][0]["alternatives"][0]["quotes"] = quotes
    with pytest.raises(ValueError, match="quotes|quote"):
        validate_questions(questions)


@pytest.mark.parametrize("document_id", ["F100", "../.env"])
def test_invalid_document_id_is_rejected_before_source_loading(questions, document_id):
    questions[0]["evidence_groups"][0]["alternatives"][0]["document_id"] = document_id
    with pytest.raises(ValueError, match="F000~F099"):
        validate_questions(questions)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("block_id", "missing-block", "없는 블록 근거"),
        ("quotes", ["문서에 존재하지 않는 정답"], "없는 근거 구절"),
    ],
)
def test_incorrect_block_or_quote_is_rejected(
    tmp_path, questions, field, value, message
):
    questions[0]["evidence_groups"][0]["alternatives"][0][field] = value
    with pytest.raises(ValueError, match=f"S001:.*{message}"):
        load_modified_questions(tmp_path, questions)


def test_missing_source_file_is_reported(tmp_path, questions):
    questions[0]["evidence_groups"][0]["alternatives"][0]["document_id"] = "F099"
    with pytest.raises(FileNotFoundError, match="F099.json"):
        load_modified_questions(tmp_path, questions)


def test_metadata_zero_is_valid_but_unknown_and_null_fields_are_not(
    tmp_path, questions
):
    question = deepcopy(questions[6])
    question["question"] = "가상 사업의 공고 차수는?"
    question["reference_answer"] = "공고 차수는 0이다."
    question["evidence_groups"] = [
        {
            "description": "공고 차수",
            "alternatives": [
                {"kind": "metadata", "document_id": "F001", "field": "notice_round"}
            ],
        }
    ]
    assert len(load_modified_questions(tmp_path, [question])) == 1
    question["evidence_groups"][0]["alternatives"][0]["field"] = "unknown_field"
    with pytest.raises(ValueError, match="metadata.unknown_field"):
        load_modified_questions(tmp_path, [question])

    source = json.loads((DOCUMENTS_DIRECTORY / "F001.json").read_text())
    source["metadata"]["notice_round"] = None
    (tmp_path / "F001.json").write_text(json.dumps(source), encoding="utf-8")
    question["evidence_groups"][0]["alternatives"][0]["field"] = "notice_round"
    path = tmp_path / "questions.json"
    path.write_text(json.dumps([question]), encoding="utf-8")
    with pytest.raises(ValueError, match="metadata.notice_round"):
        load_questions(path, documents_directory=tmp_path)


def test_image_and_text_evidence_are_not_interchangeable(tmp_path, questions):
    question = deepcopy(questions[0])
    reference = question["evidence_groups"][0]["alternatives"][0]
    reference["block_id"] = "image-001"
    reference["quotes"] = ["system_architecture.png"]
    with pytest.raises(ValueError, match="이미지 파일명"):
        load_modified_questions(tmp_path, [question])
    reference.pop("quotes")
    reference["kind"] = "image"
    reference["block_id"] = "text-001"
    with pytest.raises(ValueError, match="image 블록"):
        load_modified_questions(tmp_path, [question])


def test_dataset_with_only_abstention_questions_can_be_loaded(tmp_path, questions):
    result = load_modified_questions(tmp_path, [questions[8]])
    assert result.iloc[0]["question_id"] == "S009"
    assert result.iloc[0]["evidence_groups"] == []
