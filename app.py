"""RAG 채팅 화면의 실행 진입점. `uv run python app.py`로 연다."""

import logging
from datetime import datetime
from uuid import uuid4

import gradio as gr

from src.common.logging_utils import KST
from src.ui import sample as conversations
from src.ui import theme

logger = logging.getLogger("src.ui.app")

TITLE_LENGTH = 16

# 답변을 기다리는 방. 방을 옮겨도 남아 있도록 화면이 아니라 서버에 둔다.
waiting: dict[str, dict] = {}


def show_text(text: str) -> str:
    """물결표 사이가 취소선으로 바뀌지 않게 한다. 저장된 글은 그대로 둔다."""
    return text.replace("~", "&#126;")


def show_chat(thread_id: str) -> list[dict]:
    """저장된 대화에 답변을 기다리는 질문을 덧붙인다."""
    # 대기 목록을 먼저 읽는다. 반대로 하면 그 사이 끝난 답변이 빠질 수 있다.
    pending = waiting.get(thread_id)
    messages, _ = conversations.load_conversation(thread_id)
    chat = []
    for message in messages:
        chat.append({"role": "user", "content": show_text(message["question"])})
        chat.append({"role": "assistant", "content": show_text(message["answer"])})
    if pending and len(messages) == pending["answered"]:
        chat.append({"role": "user", "content": show_text(pending["question"])})
        chat.append(
            {
                "role": "assistant",
                "content": f'<span class="waiting">{theme.WAITING}</span>',
            }
        )
    return chat


def room_label(title: str, last_time: datetime) -> str:
    title = " ".join(title.split())
    if len(title) > TITLE_LENGTH:
        title = title[:TITLE_LENGTH].rstrip() + "…"
    last_time = last_time.astimezone(KST)
    today = last_time.date() == datetime.now(KST).date()
    return f"{title} · {last_time:{'%H:%M' if today else '%m.%d'}}"


def show_rooms(thread_id: str) -> dict:
    """대화방을 최신순으로 보여준다. 첫 답변을 기다리는 방도 넣는다."""
    pending = dict(waiting)
    rooms = {room["thread_id"]: room for room in conversations.list_rooms()}
    for pending_id, item in pending.items():
        title = rooms.get(pending_id, {}).get("title", item["question"])
        rooms[pending_id] = {
            "thread_id": pending_id,
            "title": title,
            "last_time": item["sent_at"],
        }
    ordered = sorted(rooms.values(), key=lambda room: room["last_time"], reverse=True)
    return gr.update(
        choices=[
            (room_label(room["title"], room["last_time"]), room["thread_id"])
            for room in ordered
        ],
        value=thread_id if thread_id in rooms else None,
    )


def render(thread_id: str):
    return show_chat(thread_id), show_rooms(thread_id)


def open_new():
    thread_id = uuid4().hex
    return thread_id, *render(thread_id)


def open_room(thread_id: str):
    return thread_id, *render(thread_id)


def begin(text: str, thread_id: str):
    """질문을 대기 목록에 올린다. 이미 기다리는 방이면 입력한 글을 그대로 둔다."""
    question = text.strip()
    if not question or thread_id in waiting:
        return gr.skip(), gr.skip()
    messages, _ = conversations.load_conversation(thread_id)
    waiting[thread_id] = {
        "question": question,
        "answered": len(messages),
        "sent_at": datetime.now(KST),
        "ready": True,
    }
    return "", thread_id


def run_question(thread_id: str | None) -> None:
    """질문을 보낸 방에서 답변을 만든다. 화면은 직접 바꾸지 않는다."""
    pending = waiting.get(thread_id)
    # 전송을 연달아 눌러도 한 질문은 한 번만 실행한다.
    if pending is None or not pending.pop("ready", False):
        return
    try:
        conversations.ask(pending["question"], thread_id)
    except Exception:
        # 예외를 다시 던지면 Gradio가 다음 순서인 화면 갱신을 부르지 않는다.
        logger.exception("질문 처리에 실패했습니다. thread_id=%s", thread_id)
        gr.Warning(theme.FAILED)
    finally:
        waiting.pop(thread_id, None)


with gr.Blocks(title=theme.APP_TITLE, fill_width=True) as demo:
    current_id = gr.State()
    sent_id = gr.State()

    with gr.Sidebar(position="left"):
        new = gr.Button(theme.NEW_CHAT, elem_id="new")
        rooms = gr.Radio([], label=theme.ROOMS, elem_id="rooms")
    with gr.Column(elem_id="stage"):
        chat = gr.Chatbot(
            elem_id="chat",
            show_label=False,
            buttons=["copy"],
            placeholder=f"<div id='hello'>{theme.HELLO}</div>",
        )
        box = gr.Textbox(
            elem_id="box",
            show_label=False,
            placeholder=theme.ASK_HERE,
            submit_btn=True,
            max_lines=5,
        )

    room_view = [current_id, chat, rooms]
    demo.load(open_new, None, room_view, show_progress="hidden")
    new.click(open_new, None, room_view, show_progress="hidden")
    # 빠르게 여러 방을 눌러도 마지막에 고른 방이 열리게 한다.
    rooms.input(
        open_room, rooms, room_view, show_progress="hidden", trigger_mode="always_last"
    )

    # 기본 trigger_mode는 앞 질문이 끝나기 전에 다른 방에서 보낸 질문을 건너뛴다.
    sent = box.submit(begin, [box, current_id], [box, sent_id], show_progress="hidden")
    sent.then(
        render,
        current_id,
        [chat, rooms],
        show_progress="hidden",
        trigger_mode="multiple",
    )
    # 답변이 끝나면 질문을 보낸 방이 아니라 지금 보고 있는 방을 다시 그린다.
    sent.then(
        run_question,
        sent_id,
        None,
        concurrency_limit=None,
        trigger_mode="multiple",
    ).then(
        render,
        current_id,
        [chat, rooms],
        show_progress="hidden",
        trigger_mode="multiple",
    )


if __name__ == "__main__":
    demo.launch()
