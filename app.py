"""RAG 채팅 화면의 실행 진입점. `uv run python app.py`로 연다."""

import logging
import re
import time
from datetime import datetime
from html import escape
from pathlib import Path
from unicodedata import normalize
from urllib.parse import quote
from uuid import uuid4

import gradio as gr
from dotenv import load_dotenv

from src.agent.pipeline import open_agent
from src.common.logging_utils import KST, configure_logging
from src.rag.config import load_config
from src.rag.context import format_source_pages
from src.ui import conversations, theme
from src.ui.source_views import SourceGrid, render_grid

PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_ROOT / "configs" / "rag.yaml"
LOG_PATH = PROJECT_ROOT / "artifacts" / "logs" / "rag.jsonl"
logger = logging.getLogger("src.ui.app")

TITLE_LENGTH = 11  # 더 길면 방 목록에서 뒤에 붙는 시각이 잘린다.

# 답변을 기다리는 방. 방을 옮겨도 남아 있도록 화면이 아니라 서버에 둔다.
waiting: dict[str, dict] = {}
# 실패해서 입력창에 되돌려 줄 질문
failed: dict[str, str] = {}
# 이번 바퀴에서 이미 나온 배경
shown: list[Path] = []


def show_text(text: str) -> str:
    """물결표 사이가 취소선으로 바뀌지 않게 한다. 저장된 글은 그대로 둔다."""
    return text.replace("~", "&#126;")


def link_citations(answer: str, sources: list[dict]) -> str:
    """답변의 [S1]을 출처 항목으로 가는 링크로 바꾼다. 목록에 없는 번호는 그대로 둔다."""
    known = {source["id"] for source in sources}
    return re.sub(
        r"\[(S\d+)\]",
        lambda found: (
            f"[{found[0]}](#source-{found[1]})" if found[1] in known else found[0]
        ),
        answer,
    )


def inline_source(thread_id: str, number: str) -> gr.HTML | str:
    """출처 탭과 같은 원문을 답변의 구성 요소로 표시한다."""
    body, markdown = source_body(thread_id, number)
    if markdown:
        # Chatbot은 텍스트 블록 안에서 Mermaid를 직접 렌더링한다.
        return f"**{number}**\n\n{markdown}"
    return gr.HTML(
        f'<div class="inline-label">{escape(number)}</div>{body}',
        elem_classes=["inline-source"],
        padding=False,
        js_on_load=None,
    )


def show_chat(thread_id: str) -> list[dict]:
    """저장된 대화에 답변을 기다리는 질문을 덧붙인다."""
    # 대기 목록을 먼저 읽는다. 반대로 하면 그 사이 끝난 답변이 빠질 수 있다.
    pending = waiting.get(thread_id)
    messages, sources = conversations.load_conversation(thread_id)
    chat = []
    attachments = {}
    for message in messages:
        chat.append({"role": "user", "content": show_text(message["question"])})
        answer = link_citations(show_text(message["answer"]), sources)
        content: list[str | gr.HTML] = [answer]
        for number in message.get("attachments", []):
            if number not in attachments:
                attachments[number] = inline_source(thread_id, number)
            content.append(attachments[number])
        chat.append(
            {"role": "assistant", "content": content if len(content) > 1 else answer}
        )
    if pending and len(messages) == pending["answered"]:
        chat.append({"role": "user", "content": show_text(pending["question"])})
        chat.append(
            {
                "role": "assistant",
                "content": f'<span class="waiting">{theme.WAITING[0]}</span>',
            }
        )
    return chat


def show_progress(thread_id: str) -> str:
    """기다리는 방이면 질문을 보낸 뒤 지난 시간에 맞는 위치부터 막대를 움직인다."""
    pending = waiting.get(thread_id)
    if pending is None:
        return ""
    elapsed = time.monotonic() - pending["started"]
    return (
        f'<div class="march" style="--elapsed:-{elapsed:.1f}s">'
        '<div class="track"><div class="fill"></div>'
        f'<div class="rider">{theme.RIDER_SVG}</div></div>'
        f'<p class="note">{theme.WAITING_NOTE}</p></div>'
    )


def source_position(source: dict) -> str:
    """섹션과 쪽 중 확인된 것만 보여준다."""
    parts = [source["section"]] if source.get("section") else []
    pages = format_source_pages(source, source.get("printed_page_range"))
    if pages:
        parts.append(pages)
    return ", ".join(parts) or theme.NO_POSITION


def source_body(thread_id: str, number: str) -> tuple[str, str]:
    """셀 정보가 있으면 표를 복원하고, Mermaid는 Gradio에서 그린다."""
    content = conversations.read_source_content(thread_id, number)
    if not content:
        return f'<p class="source-body">{theme.SOURCE_UNAVAILABLE}</p>', ""
    expand = '<button type="button" class="zoom-markdown">크게 보기</button>'
    if isinstance(content, SourceGrid):
        return f'{expand}<div class="source-grid-wrap">{render_grid(content)}</div>', ""
    if isinstance(content, str):
        if "```mermaid" in content or re.search(r"^\s*\|\s*---", content, re.MULTILINE):
            # 캡션 바로 다음 줄에 표가 붙은 경우에도 별도 블록으로 읽는다.
            markdown = re.sub(r"(?m)^([^|\n].*)\n(?=\||```mermaid)", r"\1\n\n", content)
            return (
                expand,
                escape(markdown, quote=False).replace("&lt;br&gt;", "<br>"),
            )
        return f'<div class="source-body">{escape(content)}</div>', ""
    image = (
        f'<button type="button" class="zoom-image" aria-label="{number} 원본 이미지 확대" title="크게 보기">'
        f'<img alt="{number} 원본 이미지" src="data:{content["mime_type"]};base64,{content["base64"]}">'
        "</button>"
    )
    return image, ""


def show_sources(
    thread_id: str, search: str, *, selected: str = ""
) -> tuple[str, str, str]:
    """선택한 출처를 먼저 보여주고 검색 조건에 맞는 나머지 출처를 나열한다."""
    _, sources = conversations.load_conversation(thread_id)
    if not sources:
        return "", "", f'<p class="empty">{theme.NO_SOURCES}</p>'
    # 파일명은 한글 자모가 풀려 저장되기도 하므로 같은 형태로 맞춰 비교한다.
    words = normalize("NFC", search).casefold().split()
    items = []
    detail = markdown = ""
    has_match = False
    for source in sources:
        position = source_position(source)
        text = f"{source['id']} {source['file_name']} {position}"
        text = normalize("NFC", text).casefold()
        # 검색에서 숨긴 출처도 답변의 인용 미리보기에서 읽을 수 있게 남긴다.
        matched = all(word in text for word in words)
        has_match |= matched
        hidden = "" if matched else " hidden"
        number = source["id"]
        expanded = matched and source["id"] == selected
        card = (
            f'<div class="src" id="source-{escape(number)}"{hidden}>'
            f'<button type="button" class="source-heading" aria-expanded="{str(expanded).lower()}"><b>{escape(number)}</b>'
            f"<span>{escape(source['file_name'])}</span>"
            f"<small>{escape(position)}</small></button>"
        )
        if expanded:
            body, markdown = source_body(thread_id, number)
            detail = f"{card}{body}</div>"
        else:
            items.append(f"{card}</div>")
    if not has_match:
        items.append(f'<p class="empty">{theme.NO_MATCH}</p>')
    return detail, markdown, "".join(items)


def select_source(
    thread_id: str, search: str, event: gr.EventData
) -> tuple[str, str, str]:
    """대화방의 출처 목록에서 선택한 항목만 펼친다."""
    return show_sources(thread_id, search, selected=event.number)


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


def show_background(thread_id: str) -> str:
    """방의 배경 이미지를 입힌다. 이미지가 없으면 기본 풍경이 그대로 보인다."""
    image = theme.pick_background(thread_id)
    if image is None:
        return ""
    # 같은 이름으로 바꿔 넣은 이미지도 바로 보이게 수정 시각을 붙인다.
    url = f"/gradio_api/file={quote(image.as_posix())}?v={image.stat().st_mtime_ns}"
    return f"<style>:root{{--scene:url('{url}')}}</style>"


def render(thread_id: str, search: str):
    return (
        show_chat(thread_id),
        show_progress(thread_id),
        *show_sources(thread_id, search),
        show_rooms(thread_id),
    )


def open_room(thread_id: str):
    """방을 연다. 앞 방에서 쓰던 출처 검색어는 지운다."""
    # 다른 방을 보는 동안 실패한 질문은 입력창에 되돌리지 않는다.
    failed.pop(thread_id, None)
    return thread_id, "", show_background(thread_id), *render(thread_id, "")


def open_new():
    """새 방을 연다. 배경이 모두 한 번씩 나온 뒤에야 같은 배경을 다시 쓴다."""
    images = set(theme.list_backgrounds())
    left = images - set(shown)
    if not left and shown:
        left = images - {shown[-1]}  # 한 바퀴가 끝나도 연달아 나오지는 않게 한다.
        shown.clear()
    thread_id = uuid4().hex
    while left and theme.pick_background(thread_id) not in left:
        thread_id = uuid4().hex
    if images:
        shown.append(theme.pick_background(thread_id))
    return open_room(thread_id)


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
        "started": time.monotonic(),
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
        failed[thread_id] = pending["question"]
        gr.Warning(theme.FAILED)
    finally:
        waiting.pop(thread_id, None)


def finish(thread_id: str, search: str, text: str):
    """지금 보고 있는 방을 다시 그린다. 질문이 실패했으면 입력창에 되돌린다."""
    question = failed.pop(thread_id, None)
    box = question if question and not text.strip() else gr.skip()
    return box, *render(thread_id, search)


# 화면에서 배경 폴더의 이미지를 읽을 수 있게 한다. 다른 폴더는 열지 않는다.
gr.set_static_paths([theme.BACKGROUNDS])

with gr.Blocks(title=theme.APP_TITLE, fill_width=True) as demo:
    current_id = gr.State()
    sent_id = gr.State()
    scene = gr.HTML(elem_id="scene")

    with gr.Sidebar(position="left"):
        gr.HTML(theme.EMBLEM_SVG, elem_id="mark")
        new = gr.Button(theme.NEW_CHAT, elem_id="new")
        rooms = gr.Radio([], label=theme.ROOMS, elem_id="rooms")
    with gr.Sidebar(position="right", open=False):
        search = gr.Textbox(
            label=theme.FIND_SOURCE, placeholder=theme.FIND_HERE, elem_id="find"
        )
        source_click = """
            element.addEventListener("click", event => {
              const button = event.target.closest(".source-heading");
              if (!button) return;
              const expanded = button.getAttribute("aria-expanded") === "true";
              const number = button.parentElement.id.replace("source-", "");
              trigger("click", {number: expanded ? "" : number});
            });
        """
        with gr.Column(elem_id="sources"):
            detail = gr.HTML(js_on_load=source_click, padding=False)
            markdown = gr.Markdown(
                elem_id="source-markdown",
                sanitize_html=True,
                line_breaks=True,
                container=False,
                padding=False,
            )
            sources = gr.HTML(js_on_load=source_click, padding=False)
    with gr.Column(elem_id="stage"):
        # 출처 버튼과 인용 번호를 누르는 동작은 assets/page.js에 있다.
        gr.Button(theme.SOURCES, elem_id="open-src")
        chat = gr.Chatbot(
            elem_id="chat",
            show_label=False,
            buttons=["copy"],
            placeholder=f"<div id='hello'>{theme.HELLO}</div>",
        )
        progress = gr.HTML(elem_id="progress")
        box = gr.Textbox(
            elem_id="box",
            show_label=False,
            placeholder=theme.ASK_HERE,
            submit_btn=True,
            max_lines=5,
        )

    source_view = [detail, markdown, sources]
    view = [chat, progress, *source_view, rooms]
    room_view = [current_id, search, scene, *view]
    demo.load(open_new, None, room_view, show_progress="hidden")
    new.click(open_new, None, room_view, show_progress="hidden")
    # 빠르게 여러 방을 눌러도 마지막에 고른 방이 열리게 한다.
    rooms.input(
        open_room, rooms, room_view, show_progress="hidden", trigger_mode="always_last"
    )

    # input 이벤트는 백스페이스로 지우거나 붙여넣을 때 오지 않아 change를 쓴다.
    search.change(
        show_sources,
        [current_id, search],
        source_view,
        show_progress="hidden",
        trigger_mode="always_last",
    )
    gr.on(
        [sources.click, detail.click],
        select_source,
        [current_id, search],
        source_view,
        show_progress="hidden",
        trigger_mode="always_last",
    )

    # 기본 trigger_mode는 앞 질문이 끝나기 전에 다른 방에서 보낸 질문을 건너뛴다.
    sent = box.submit(begin, [box, current_id], [box, sent_id], show_progress="hidden")
    sent.then(
        render,
        [current_id, search],
        view,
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
        finish,
        [current_id, search, box],
        [box, *view],
        show_progress="hidden",
        trigger_mode="multiple",
    )


def main() -> None:
    """에이전트를 한 번만 열고, 화면이 떠 있는 동안 함께 쓴다."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    configure_logging(LOG_PATH, logger_name="src")
    config = load_config(CONFIG_PATH, project_root=PROJECT_ROOT)
    with open_agent(config) as agent:
        conversations.connect(agent)
        demo.launch(
            theme=gr.themes.Base(primary_hue="green", neutral_hue="stone"),
            css=theme.CSS,
            js=theme.PAGE_JS,
        )


if __name__ == "__main__":
    main()
