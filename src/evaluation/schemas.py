from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ExpectedBehavior = Literal["answer", "abstain", "clarify"]


class BlockEvidence(TypedDict):
    """원본 블록과 그 안에서 확인할 수 있는 정답 근거 구절."""

    __pydantic_config__ = ConfigDict(extra="forbid")

    kind: Literal["block"]
    document_id: str
    block_id: str
    quotes: list[str]


class MetadataEvidence(TypedDict):
    """문서 메타데이터의 특정 필드에 있는 정답 근거."""

    __pydantic_config__ = ConfigDict(extra="forbid")

    kind: Literal["metadata"]
    document_id: str
    field: str


class ImageEvidence(TypedDict):
    """원본 이미지를 참조하는 근거. 캡션을 이미지 정답으로 대신하지 않는다."""

    __pydantic_config__ = ConfigDict(extra="forbid")

    kind: Literal["image"]
    document_id: str
    block_id: str


EvidenceReference = Annotated[
    BlockEvidence | MetadataEvidence | ImageEvidence, Field(discriminator="kind")
]


class EvidenceGroup(TypedDict):
    """필수 근거 항목 하나. alternatives 중 하나를 확보하면 그 항목을 충족한다."""

    __pydantic_config__ = ConfigDict(extra="forbid")

    description: str
    alternatives: list[EvidenceReference]


class EvaluationQuestion(TypedDict):
    """평가 질문 한 건. evidence_groups는 모두 필요하며 허용 응답 행동은 대안이다."""

    __pydantic_config__ = ConfigDict(extra="forbid")

    question_id: str
    question: str
    tags: list[str]
    expected_behaviors: list[ExpectedBehavior]
    reference_answer: str
    evidence_groups: list[EvidenceGroup]


# 자동 응답과 사람 입력에 같은 답변 평가 규격을 적용한다.

Criterion = Literal["accuracy", "completeness", "faithfulness", "citations", "behavior"]
Issue = Literal[
    "wrong_fact",
    "missing_condition",
    "incomplete_answer",
    "unsupported_claim",
    "wrong_source",
    "wrong_behavior",
    "source_image_unavailable",
    "other",
]
CRITERIA = ("accuracy", "completeness", "faithfulness", "citations", "behavior")


class CriterionScore(BaseModel):
    """평가 항목 하나의 점수·판정 이유·근거·오류 유형."""

    model_config = ConfigDict(extra="forbid")
    criterion: Criterion
    score: Literal[0, 1, 2] | None
    reason: str = Field(min_length=1)
    evidence: list[str]
    issues: list[Issue]

    @field_validator("score", mode="before")
    @classmethod
    def reject_boolean(cls, value):
        if isinstance(value, bool):
            raise ValueError("score에 bool을 사용할 수 없습니다.")  # noqa: TRY004 - Pydantic 필드 오류로 보고한다.
        return value

    @field_validator("reason")
    @classmethod
    def require_reason(cls, value):
        if not value.strip():
            raise ValueError("판정 이유는 비어 있을 수 없습니다.")
        return value


class AnswerJudgment(BaseModel):
    """답변 한 건의 관찰된 응답 행동과 다섯 평가 항목."""

    model_config = ConfigDict(extra="forbid")
    observed_behavior: Literal["answer", "abstain", "clarify", "other"]
    criteria: list[CriterionScore]

    @model_validator(mode="after")
    def require_all_criteria(self):
        if len(self.criteria) != len(CRITERIA) or {
            item.criterion for item in self.criteria
        } != set(CRITERIA):
            raise ValueError("다섯 평가 항목이 중복 없이 모두 필요합니다.")
        return self
