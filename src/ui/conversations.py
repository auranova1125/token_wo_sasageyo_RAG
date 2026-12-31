"""에이전트가 SQLite에 저장한 대화를 화면에 필요한 모양으로 읽는다."""

import logging
from datetime import datetime
from pathlib import Path

from chromadb.errors import ChromaError
from langchain_core.messages.content import ImageContentBlock
from langgraph.types import StateSnapshot
from PIL import Image

from src.agent.pipeline import Agent, run_agent
from src.data_pipeline.chunking import document_fingerprint
from src.data_pipeline.document_input import load_documents
from src.rag.context import read_image

from .source_views import SourceGrid

_agent: Agent | None = None

_FIELD_LABELS = {
    "project_name": "사업명",
    "organization": "발주 기관",
    "budget": "예산",
    "notice_id": "공고번호",
    "notice_round": "공고 차수",
    "published_date": "공고일",
    "bid_start_date": "입찰 시작",
    "bid_end_date": "입찰 마감",
    "file_name": "파일명",
}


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
            "attachments": entry.get("attachments", []),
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


def _source_grid(row: dict) -> SourceGrid | str:
    """분할 표의 셀 원문은 색인과 일치하는 파싱 문서에서만 복원한다."""
    attrs = row["attributes"]
    if not attrs.get("cells") or not attrs.get("rows") or not attrs.get("cols"):
        return row["content"]
    if "row_start" not in attrs:
        return SourceGrid(row)
    if attrs.get("row_offset") or attrs.get("row_end_offset") is not None:
        return row["content"]
    path = (
        _agent.tool.config.metadata_filter.documents_directory
        / f"{row['document_id']}.json"
    )
    try:
        document = load_documents(path)[0]
    except (OSError, ValueError, TypeError):
        return row["content"]
    if document_fingerprint(document) != row.get("parsed_document_sha256"):
        return row["content"]
    block = next(
        (b for b in document["blocks"] if b["block_id"] == row["block_id"]), None
    )
    if block is None:
        return row["content"]
    return SourceGrid(
        block,
        attrs["row_start"],
        attrs["row_end"],
        include_header=attrs["header_repeated"] or attrs["row_start"] == 1,
    )


def read_source_content(
    thread_id: str, number: str
) -> str | ImageContentBlock | SourceGrid | None:
    """현재 대화에서 선택한 출처 하나만 DB에서 읽는다. 모델 호출은 필요 없다."""
    source = _snapshot(thread_id).values.get("source_registry", {}).get(number)
    if source is None:
        return None
    tool = _agent.tool
    try:
        row = tool.read_source(source)
        if row is None:
            return None
        if source["evidence_type"] == "metadata":
            lines = []
            for field in tool.config.context.metadata_fields:
                value = row["metadata"].get(field)
                if value is None or field == "file_name":
                    continue
                if field == "budget":
                    value = f"{value:,}원"
                elif isinstance(value, list):
                    value = ", ".join(value)
                lines.append(f"{_FIELD_LABELS.get(field, field)}: {value}")
            return "\n".join(lines)
        if row["block_id"] != source["block_id"]:
            return None
        if source["evidence_type"] == "image":
            path = (
                tool.config.context.image_directory
                / row["document_id"]
                / row["content"]
            )
            return read_image(path, project_root=tool.config.project_root)
        if row["type"] in ("table", "schedule") or (
            row["type"] == "diagram" and "```mermaid" not in row["content"]
        ):
            return _source_grid(row)
        return row["content"]
    except (
        ChromaError,
        OSError,
        ValueError,
        LookupError,
        TypeError,
        RuntimeError,
        Image.DecompressionBombError,
    ):
        logging.getLogger(__name__).exception("출처 조회 실패: %s", number)
        return None


def ask(question: str, thread_id: str) -> None:
    """질문을 처리한다. 답변과 출처는 에이전트가 대화방에 저장한다."""
    run_agent(question, _agent, thread_id=thread_id)
