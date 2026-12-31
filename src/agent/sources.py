"""대화방의 표시 번호를 관리하고 해당 대화에서 인용한 원문만 다시 읽는다."""

import logging
import re

import pandas as pd
from chromadb.errors import ChromaError

from src.common.logging_utils import log_event
from src.rag.context import build_context
from src.rag.schemas import SourceReference

from .state import AgentState, Turn

CITATION = re.compile(r"\[([CD]\d+)\]")
SOURCE_NUMBER = re.compile(r"(?<![a-zA-Z0-9_-])S(\d+)(?![a-zA-Z0-9])", re.IGNORECASE)
UNAVAILABLE = "[출처 확인 불가]"


def source_numbers(question: str) -> list[str]:
    """괄호나 한국어 조사가 붙은 표시 번호도 처음 나온 순서로 읽는다."""
    return list(dict.fromkeys(f"S{n}" for n in SOURCE_NUMBER.findall(question)))


def _identity(source: SourceReference) -> tuple[str, str, str | None]:
    return source["evidence_type"], source["document_id"], source.get("chunk_id")


def number_sources(
    answer: str, cited: list[SourceReference], registry: dict[str, SourceReference]
) -> tuple[str, dict[str, str], dict[str, SourceReference]]:
    """검수된 인용을 이 대화의 표시 번호에 연결한다. 기존 체크포인트는 수정하지 않는다."""
    updated = registry.copy()
    known = {_identity(source): key for key, source in registry.items()}
    mapping = {}
    for source in cited:
        key = _identity(source)
        if key not in known:
            number = f"S{len(updated) + 1}"
            known[key] = number
            updated[number] = {**source, "citation_id": number}
        mapping[source["citation_id"]] = known[key]

    def replace(match: re.Match) -> str:
        internal = match[1]
        if internal not in mapping:
            log_event(
                __name__,
                "unknown_citation",
                level=logging.WARNING,
                citation_id=internal,
            )
            return UNAVAILABLE
        return f"[{mapping[internal]}]"

    return CITATION.sub(replace, answer), mapping, updated


def _read_source(turn: Turn, source: SourceReference) -> tuple[str, str] | None:
    """요청한 한 출처만 현재 질문의 컨텍스트에 복원한다."""
    row = turn.tool.read_source(source)
    if row is None:
        return None
    context = turn.evidence.context
    if source["evidence_type"] == "metadata":
        cid = f"D{len(turn.evidence.document_citations) + 1}"
        documents = {row["document_id"]: cid}
        chunks = {}
    else:
        cid = f"C{len(turn.evidence.chunk_citations) + 1}"
        documents = {}
        chunks = {row["chunk_id"]: cid}
    addition = build_context(
        pd.DataFrame([row]),
        turn.tool.config.context,
        project_root=turn.tool.config.project_root,
        document_citations=documents,
        chunk_citations=chunks,
    )
    if not addition.sources or _identity(addition.sources[0]) != _identity(source):
        return None
    context.sources.extend(addition.sources)
    context.content.extend(addition.content)
    turn.evidence.document_citations.update(documents)
    turn.evidence.chunk_citations.update(chunks)
    if source["evidence_type"] == "image":
        return cid, "원본 이미지"
    if source["evidence_type"] == "metadata":
        return cid, addition.content[0]["text"].split("\n", 2)[-1]
    return cid, row["content"]


def lookup_sources(state: AgentState, turn: Turn) -> tuple[str, str, str]:
    """원문 요청은 직접 반환한다. 설명 요청은 원문과 이전 인용을 함께 전달한다."""
    question = state["question"]
    registry = state.get("source_registry", {})
    numbers = source_numbers(question)
    history = state.get("history", [])
    uses = [
        entry
        for entry in history
        if set(entry.get("citation_map", {}).values()).intersection(numbers)
    ]
    show_history = re.search(r"답변|대답", question) and re.search(
        r"보여|다시|찾아", question
    )
    if show_history and uses and all(number in registry for number in numbers):
        numbers = list(
            dict.fromkeys(
                key for entry in uses for key in entry["citation_map"].values()
            )
        )
    available, missing = {}, []
    for number in numbers:
        source = registry.get(number)
        if source is None:
            missing.append(f"이 대화에는 {number}로 등록된 출처가 없습니다.")
            continue
        try:
            restored = _read_source(turn, source)
        except (
            ChromaError,
            OSError,
            LookupError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as error:
            log_event(
                __name__,
                "source_read_failed",
                level=logging.WARNING,
                source_id=number,
                reason=f"{type(error).__name__}: {error}",
            )
            restored = None
        if restored is None:
            missing.append(f"{number}의 원문을 확인할 수 없습니다.")
            continue
        available[number] = restored
        turn.evidence.restored_citations[number] = restored[0]

    log_event(
        __name__, "agent_source_lookup", requested=numbers, available=list(available)
    )
    if not available:
        return "abstain", "\n".join(missing), ""
    if len(uses) > 1 and re.search(r"그 답변|해당 답변|그때 답변", question):
        return (
            "clarify",
            "어느 답변을 말씀하시나요? 원래 질문이나 답변의 일부를 알려주세요.",
            "",
        )
    if missing:
        if "비교" in question:
            missing.append("일부 원문을 확인할 수 없어 비교하기 어렵습니다.")
        excerpts = [f"[{cid}] {text}" for cid, text in available.values()]
        return "answer", "\n\n".join(excerpts + missing), ""

    if show_history and uses:
        previous = []
        for entry in uses:
            mapped = entry["citation_map"]
            answer = CITATION.sub(
                lambda m, mapped=mapped: (
                    f"[{available[mapped[m[1]]][0]}]" if m[1] in mapped else UNAVAILABLE
                ),
                entry["answer"],
            )
            previous.append(f"{entry['question']}\n{answer}")
        return "answer", "\n\n".join(previous), ""
    show_original = re.search(
        r"보여|원문|내용|그대로|다시|열어|읽어", question
    ) and not re.search(r"설명|비교|이유|왜|요약|근거|차이|해석", question)
    if show_original or re.fullmatch(
        r"[\s\[\],.?!]*(?:[sS]\d+[\s\[\],.?!]*)+", question
    ):
        visual = turn.evidence.visual_sources()
        excerpts = []
        for cid, text in available.values():
            if cid in visual:
                turn.evidence.display_ids.append(cid)
                text = "원본 자료를 첨부했습니다."
            excerpts.append(f"[{cid}] {text}")
        return "answer", "\n\n".join(excerpts), ""

    references = "\n".join(
        f"{number} = [{cid}]" for number, (cid, _) in available.items()
    )
    prior = [
        f"질문: {entry['question']}\n당시 답변: {entry['display_answer']}"
        for entry in uses
    ]
    prompt = (
        f"{question}\n\n요청한 출처의 이번 인용 번호:\n{references}\n"
        "이전 답변은 어떤 주장을 검토할지 알아보기 위한 기록이다. "
        "제공된 원문으로만 확인하고 이번 인용 번호로 근거를 표시한다. "
        "인용 이유를 묻는다면 해당 출처를 인용한 모든 답변에서 뒷받침한 주장을 각각 설명한다.\n"
        + "\n".join(prior)
    )
    return "answer", "", prompt


def resolve_display_citations(draft: str, restored: dict[str, str]) -> str:
    """이번 턴에 원문을 복원한 표시 번호만 검수용 D/C 번호로 되돌린다."""

    def replace(match: re.Match) -> str:
        internal = restored.get(match[1])
        if internal is None:
            return UNAVAILABLE
        return f"[{internal}]"

    return re.sub(r"\[(S\d+)\]", replace, draft)
