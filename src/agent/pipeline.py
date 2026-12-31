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
from src.common.model import create_model
from src.rag.config import RagConfig
from src.rag.schemas import SearchResult
from src.rag.search.followup import keyword_search, neighbor_search
from src.rag.search.metadata_filter import DocumentSelection
from src.rag.search.tool import RagSearch, open_rag_search

from .decision import AgentModel, decide, plan
from .evidence import Evidence
from .generation import finish
from .state import AgentResult, AgentState, Turn


def search(state: AgentState, runtime: Runtime[Turn]) -> AgentState:
    """검색 도구 한 번을 실행하고 회차별 순위와 누적 근거를 기록한다."""
    turn = runtime.context
    number = len(turn.evidence.searches) + 1
    scope = state["scope"] if number == 1 else "fixed"
    documents = state.get("documents")
    if documents is not None:
        documents = tuple(documents)
    method = state.get("method", "rag")
    log_event(
        __name__,
        "agent_search_started",
        method=method,
        missing=state.get("missing", ""),
        number=number,
        query=state["query"],
        scope=scope,
        previous_document_ids=documents,
        reason=state["reason"],
    )
    if method == "rag":
        result = turn.tool.search(
            state["query"],
            search_round=number,
            scope=scope,
            document_ids=documents,
            candidates=tuple(state.get("candidates", ())),
        )
    else:
        excluded = set(turn.evidence.chunk_citations)
        if method == "keyword":
            chunks = keyword_search(
                turn.tool.collection,
                documents[0],
                state["keywords"],
                excluded,
                turn.tool.config.retrieval.top_k,
            )
        else:
            source = next(
                s
                for s in turn.evidence.context.sources
                if s["citation_id"] == state["anchor"]
            )
            chunks = neighbor_search(
                turn.tool.collection,
                source,
                turn.tool.config.metadata_filter.documents_directory,
                excluded,
            )
        log_event(
            __name__,
            "reranking_skipped",
            number=number,
            method=method,
            reason="followup_search",
            result_count=len(chunks),
        )
        result = SearchResult(DocumentSelection("확정한 문서 범위", documents), chunks)
    turn.evidence.add(turn.tool, result.chunks)
    turn.evidence.record(
        state["query"], result, method=method, missing=state.get("missing", "")
    )
    selection = result.selection
    if selection and selection.message:
        return {
            "action": "clarify",
            "message": selection.message,
            "candidates": selection.candidates,
            "documents": (),
            "reason": selection.reason,
        }
    if selection is not None:
        documents = selection.document_ids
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
        models = {config.generation.model: model}

        def stage_model(name: str | None):
            name = name or config.generation.model
            if name not in models:
                models[name] = create_model(name, client=tool.client)
            return models[name]

        agent_model = AgentModel(
            model,
            planner=stage_model(config.generation.planner_model),
            decider=stage_model(config.generation.decision_model),
        )
        yield Agent(graph.compile(checkpointer=saver), tool, agent_model)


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
            context=Turn(agent.tool, agent.model, evidence, run_id),
        )
        if capture is not None:
            capture["context"] = evidence.context
            capture["searches"] = evidence.searches
            capture["round_chunks"] = evidence.captured_chunks
        entry = state["history"][-1]
        mapping = entry["citation_map"]
        result = AgentResult(
            answer=entry["answer"],
            display_answer=entry["display_answer"],
            display_sources=[state["source_registry"][key] for key in mapping.values()],
            citation_map=mapping,
            sources=evidence.context.sources,
            behavior=state["action"],
            searches=evidence.searches,
            cited_ids=list(mapping),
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
            citation_map=result.citation_map,
            display_answer=result.display_answer,
            answer=result.answer,
            sources=result.sources,
        )
        return result
