"""대화 그래프의 저장 상태와 한 질문의 실행 결과."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypedDict

from src.rag.schemas import RagResult, SourceReference

if TYPE_CHECKING:
    from src.rag.search.tool import RagSearch

    from .decision import AgentModel
    from .evidence import Evidence


class Hit(TypedDict):
    rank: int
    chunk_id: str
    document_id: str
    block_id: str
    type: str
    citation_id: str | None


class SearchRound(TypedDict):
    number: int
    method: str
    missing: str
    query: str
    document_ids: tuple[str, ...] | None
    candidates: tuple[str, ...]
    selection_reason: str | None
    hits: list[Hit]


@dataclass
class AgentResult(RagResult):
    """답변과 제공한 출처, 실제 인용, 도구 호출별 순위표를 함께 반환한다."""

    behavior: str
    searches: list[SearchRound]
    cited_ids: list[str]
    thread_id: str
    run_id: str
    display_answer: str = ""
    display_sources: list[SourceReference] = field(default_factory=list)
    citation_map: dict[str, str] = field(default_factory=dict)
    attachments: list[str] = field(default_factory=list)


class HistoryEntry(TypedDict, total=False):
    question: str
    answer: str
    display_answer: str
    citation_map: dict[str, str]
    attachments: list[str]
    run_id: str


class AgentState(TypedDict, total=False):
    """SQLite에 기록할 대화와 현재 질문의 진행 상태."""

    history: list[HistoryEntry]
    source_registry: dict[str, SourceReference]
    documents: tuple[str, ...] | None  # None은 전체 문서 검색으로 확정한 경우
    pending_question: str
    candidates: tuple[str, ...]
    last_sources: list[SourceReference]
    question: str
    standalone: str
    scope: str
    method: str
    keywords: list[str]
    anchor: str
    missing: str
    query: str
    action: str
    reason: str
    message: str


@dataclass
class Turn:
    """한 번의 invoke에서만 공유하는 검색 자원과 누적 근거."""

    tool: "RagSearch"
    model: "AgentModel"
    evidence: "Evidence"
    run_id: str
