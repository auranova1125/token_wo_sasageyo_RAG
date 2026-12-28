from typing import Annotated, Literal, TypedDict

from pydantic import ConfigDict, Field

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
