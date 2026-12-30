"""대화 상태를 복원하고 검색·판단·답변을 한 질문 단위로 실행한다."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from src.common.logging_utils import log_event, log_run
from src.rag.config import RagConfig
from src.rag.search.tool import RagSearch, open_rag_search

from .decision import AgentModel, decide, plan
from .evidence import Evidence
from .generation import finish
from .state import AgentResult, AgentState, Turn


def search(state: AgentState, runtime: Runtime[Turn]) -> AgentState:
    """검색 도구 한 번을 실행하고 회차별 순위와 누적 근거를 기록한다."""
    turn = runtime.context
    first = not turn.evidence.searches
    scope = state["scope"] if first else "fixed"
    documents = state.get("documents")
    if documents is not None:
        documents = tuple(documents)
    log_event(
        __name__,
        "agent_search_started",
        number=len(turn.evidence.searches) + 1,
        query=state["query"],
        scope=scope,
        previous_document_ids=documents,
        reason=state["reason"],
    )
    result = turn.tool.search(
        state["query"],
        scope=scope,
        document_ids=documents,
        candidates=tuple(state.get("candidates", ())),
    )
    selection = result.selection
    if selection and selection.message:
        turn.evidence.record(state["query"], result)
        return {
            "action": "clarify",
            "message": selection.message,
            "candidates": selection.candidates,
            "documents": (),
            "reason": selection.reason,
        }
    if selection is not None:
        documents = selection.document_ids
    turn.evidence.add(turn.tool, result.chunks)
    turn.evidence.record(state["query"], result)
    return {"action": "decide", "documents": documents, "candidates": ()}


def _next_step(state: AgentState) -> str:
    if state["action"] in {"search", "decide"}:
        return state["action"]
    return "finish"


@dataclass
class Agent:
    """CLI와 평가에서 재사용하는 그래프와 모델 자원."""

    graph: CompiledStateGraph
    tool: RagSearch
    model: AgentModel


@contextmanager
def open_agent(
    config: RagConfig, *, checkpoint_path: Path | None = None
) -> Generator[Agent, None, None]:
    """SQLite와 검색 자원을 열고 대화 그래프를 한 번 컴파일한다."""
    if config.metadata_filter is None or not config.metadata_filter.enabled:
        raise ValueError("대화형 검색에는 메타데이터 필터가 필요합니다.")
    if checkpoint_path is None:
        checkpoint_path = (
            config.project_root / "artifacts" / "agent" / "checkpoints.sqlite3"
        )
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    with (
        open_rag_search(config) as (tool, model),
        SqliteSaver.from_conn_string(str(checkpoint_path)) as saver,
    ):
        graph = StateGraph(AgentState, context_schema=Turn)
        graph.add_node("plan", plan)
        graph.add_node("search", search)
        graph.add_node("decide", decide)
        graph.add_node("finish", finish)
        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", _next_step, ["search", "finish"])
        graph.add_conditional_edges("search", _next_step, ["decide", "finish"])
        graph.add_conditional_edges("decide", _next_step, ["search", "finish"])
        graph.add_edge("finish", END)
        yield Agent(graph.compile(checkpointer=saver), tool, AgentModel(model))


def run_agent(
    question: str, agent: Agent, *, thread_id: str, capture: dict | None = None
) -> AgentResult:
    """질문 한 건을 처리한다. capture를 지정하면 평가용으로 모델 입력도 남긴다."""
    if not question.strip() or not thread_id.strip():
        raise ValueError("질문과 스레드 ID가 필요합니다.")
    with log_run(
        __name__, "agent_run", thread_id=thread_id, question=question
    ) as run_id:
        evidence = Evidence(captured_chunks=[] if capture is not None else None)
        state = agent.graph.invoke(
            {"question": question},
            {"configurable": {"thread_id": thread_id}},
            context=Turn(agent.tool, agent.model, evidence),
        )
        if capture is not None:
            capture["context"] = evidence.context
            capture["searches"] = evidence.searches
            capture["round_chunks"] = evidence.captured_chunks
        result = AgentResult(
            answer=state["history"][-1]["answer"],
            sources=evidence.context.sources,
            behavior=state["action"],
            searches=evidence.searches,
            cited_ids=[s["citation_id"] for s in state["last_sources"]],
            thread_id=thread_id,
            run_id=run_id,
        )
        log_event(
            __name__,
            "agent_answer",
            behavior=result.behavior,
            search_count=len(result.searches),
            document_ids=state.get("documents"),
            cited_ids=result.cited_ids,
            answer=result.answer,
            sources=result.sources,
        )
        return result
