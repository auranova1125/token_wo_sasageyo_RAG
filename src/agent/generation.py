"""에이전트의 최종 답변과 다음 질문에 이어질 대화 상태."""

import re

from langgraph.runtime import Runtime

from src.rag.citation_review import review_citations
from src.rag.generation import NO_EVIDENCE_ANSWER, generate_answer

from .sources import lookup_sources, number_sources, resolve_display_citations
from .state import AgentState, HistoryEntry, Turn


def finish(state: AgentState, runtime: Runtime[Turn]) -> AgentState:
    """근거가 있는 답변이나 보류 안내를 작성하고 다음 질문에 필요한 상태만 남긴다."""
    turn = runtime.context
    context = turn.evidence.context
    action = state["action"]
    question = state["standalone"]
    answer = ""
    if state["scope"] == "source":
        action, answer, question = lookup_sources(state, turn)
    elif action == "clarify":
        answer = state["message"] or "어느 사업에 대해 질문하셨나요?"
    elif not context.sources:
        answer = NO_EVIDENCE_ANSWER
    if not answer:
        if turn.evidence.display_ids:
            numbers = ", ".join(f"[{cid}]" for cid in turn.evidence.display_ids)
            question += (
                f"\n\n답변 아래에 다음 원본 자료를 표시합니다. {numbers} "
                "각 자료를 설명할 때 해당 번호를 인용하세요. "
                "자료 자체를 요청했다면 한두 문장으로 안내하고 표나 그림을 다시 만들지 마세요. "
                "추가로 물어본 내용이 있으면 직접 답하세요."
            )
        if any(
            block["type"] == "text" and re.search(r"\bM\s*\+\s*\d+", block["text"])
            for block in context.content
        ):
            question += (
                "\n\n답변에 M 또는 M+n을 쓰면 M이 무엇을 기준으로 한 월인지 설명하세요. "
                "문서가 M을 직접 정의하지 않으면 일정표의 첫 달이라는 점과 "
                "구체적인 기준월은 확인되지 않는다는 점을 구분하세요. "
                "본문에 계약 체결일 등 기간의 시작 기준이 있으면 해당 근거와 함께 밝히되, "
                "명시된 연결 근거 없이 그 기준을 M의 정의로 단정하지 마세요."
            )
        if action == "abstain":
            question += (
                "\n\n검색한 자료에서 확인 가능한 부분만 출처와 함께 설명하고, "
                "확인하지 못한 부분은 명시하세요. 근거가 부족한 결론을 내리지 마세요."
                f"\n검색 결과 점검: {state['reason']}"
            )
        answer = generate_answer(
            question,
            context,
            model=turn.model.answer_model,
            prompt_version=turn.tool.config.generation.prompt_version,
        )
        answer = resolve_display_citations(answer, turn.evidence.restored_citations)
        if turn.tool.config.generation.citation_review:
            answer = review_citations(
                state["standalone"], context, answer, model=turn.model.answer_model
            )
    cited = turn.evidence.cited_sources(answer) if action != "clarify" else []
    display, mapping, registry = number_sources(
        answer, cited, state.get("source_registry", {})
    )
    attachments = [mapping[cid] for cid in turn.evidence.display_ids if cid in mapping]
    entry = HistoryEntry(
        question=state["question"],
        answer=answer,
        display_answer=display,
        run_id=turn.run_id,
        citation_map=mapping,
        attachments=attachments,
    )
    updates: AgentState = {
        "action": action,
        "history": [*state.get("history", []), entry],
        "source_registry": registry,
        "last_sources": cited,
        "pending_question": state["standalone"] if action == "clarify" else "",
    }
    if state["scope"] == "source" and action == "clarify":
        updates["last_sources"] = state.get("last_sources", [])
    # 새 대상을 되묻는 경우 직전 사업을 다음 질문에 자동으로 이어받지 않는다.
    if state["scope"] == "clarify":
        previous = tuple(state.get("documents") or ())
        # 여러 사업 중 하나를 선택하는 턴에서만 종전 범위를 후보로 남긴다.
        updates["candidates"] = previous if len(previous) > 1 else ()
        updates["documents"] = ()
    return updates
