"""에이전트가 SQLite에 저장한 대화를 화면에 필요한 모양으로 읽는다."""

from datetime import datetime
from pathlib import Path

from langgraph.types import StateSnapshot

from src.agent.pipeline import Agent, run_agent

_agent: Agent | None = None


def connect(agent: Agent) -> None:
    """앱이 떠 있는 동안 사용할 에이전트를 지정한다."""
    global _agent
    _agent = agent


def _snapshot(thread_id: str) -> StateSnapshot:
    return _agent.graph.get_state({"configurable": {"thread_id": thread_id}})


def list_rooms() -> list[dict]:
    """대화방의 ID, 제목, 마지막 시각을 최신순으로 돌려준다."""
    # checkpoint_id는 시간순으로 정렬된다. cursor()가 다른 질문의 저장과 겹치지 않게 막는다.
    with _agent.graph.checkpointer.cursor(transaction=False) as cursor:
        rows = cursor.execute(
            "SELECT thread_id FROM checkpoints WHERE checkpoint_ns = '' "
            "GROUP BY thread_id ORDER BY MAX(checkpoint_id) DESC"
        ).fetchall()
    rooms = []
    for (thread_id,) in rows:
        snapshot = _snapshot(thread_id)
        history = snapshot.values.get("history")
        # 첫 질문이 실패했거나 아직 처리 중이면 완료된 답변이 없다.
        if history:
            rooms.append(
                {
                    "thread_id": thread_id,
                    "title": history[0]["question"],
                    "last_time": datetime.fromisoformat(snapshot.created_at),
                }
            )
    return rooms


def load_conversation(thread_id: str) -> tuple[list[dict], list[dict]]:
    """대화방의 메시지와 누적 출처를 돌려준다. 없는 방이면 둘 다 비어 있다."""
    values = _snapshot(thread_id).values
    messages = [
        {
            "question": entry["question"],
            # 출처 번호가 생기기 전에 저장한 대화에는 표시용 답변이 없다.
            "answer": entry.get("display_answer", entry["answer"]),
        }
        for entry in values.get("history", [])
    ]
    sources = []
    for number, source in values.get("source_registry", {}).items():
        position = source.get("position", {})
        sources.append(
            {
                "id": number,
                "file_name": source["file_name"] or Path(source["source_path"]).name,
                "section": position.get("section"),
                "page_start": position.get("page_start"),
                "page_end": position.get("page_end"),
                "printed_page_range": source.get("printed_page_range"),
            }
        )
    return messages, sorted(sources, key=lambda source: int(source["id"][1:]))


def ask(question: str, thread_id: str) -> None:
    """질문을 처리한다. 답변과 출처는 에이전트가 대화방에 저장한다."""
    run_agent(question, _agent, thread_id=thread_id)
