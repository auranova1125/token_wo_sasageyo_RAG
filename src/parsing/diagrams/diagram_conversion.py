"""도식 후보를 판별하고 모델 응답과 연결 그래프로 Mermaid를 구성한다."""

import json

from pydantic import BaseModel

from ..block_text_conversion import table_markdown
from ..model_requests import MODEL, request_structured_response
from .diagram_graph import build_graph, graph_to_mermaid, validate_graph
from .diagram_rendering import cells_png

TASK = "diagrams_image_box2"  # 저장 폴더 이름. 바꾸면 이미 받은 답을 못 찾아 도식 전체를 다시 부른다.

INSTRUCTIONS = """아래 그림은 한글(HWP) 문서의 표 하나를 파서가 뽑은 칸(cells) 정보로 다시 그린 것이다.
칸 테두리가 보이는 변에만 검은 선을 그렸고, 칸 글자는 칸 가운데에 적었다. 칸 너비·높이는 원본과 달리 칸 글자 양에 맞춰 다시 정했다.

그림 다음에 칸 글자 목록((row,col) 글자)을 함께 준다. 노드 글자는 그림에서 읽지 말고 이 목록에서 그대로 복사한다.
- 테두리로 둘러싸인 칸들이 사이에 빈 칸 없이 위아래로 붙어 있으면(예: 위 칸 = 기관·단계 이름, 아래 칸 = 부서·설명) 한 상자다. 한 상자는 노드 하나로 쓰고, 글자는 n1["위 칸<br>아래 칸"]처럼 <br>로 잇는다. 한 상자 안의 칸끼리는 화살표로 잇지 않는다. 위 칸이 역할 이름(발주기관·사업 총괄 등)이어도, 맨 위 상자여도 같은 상자로 본다.

이게 무슨 그림인지 맞춰 보고, Mermaid로 그려 봐.

답 형식:
- connected: 칸끼리의 연결과 방향이 정보인 그림(조직도·흐름도·절차도·구성도)이면 true, 일반 표·서식·일정표·단순 나열이면 false.
- kind: 조직도, 흐름도, 구성도, 일반 표, 서식, 일정표, 기타 중 하나.
- reason: 판단 근거 한 줄.
- mermaid: connected가 true일 때만 flowchart TD로 그린다. false이면 빈 문자열. 노드 글자는 칸 글자 목록에 있는 글자로만 쓰고 지어내지 않는다."""


class DiagramAnswer(BaseModel):
    """LLM 답: 연결 표인가, 종류, 이유, Mermaid (연결 표가 아니면 빈 문자열)."""

    connected: bool
    kind: str
    reason: str
    mermaid: str


def cells_raw(cells):
    """cells 배열 그대로 (칸 하나는 한 줄). 그림 대신 열쇠에 쓴다. 출력: str"""
    return (
        "[\n"
        + ",\n".join(" " + json.dumps(c, ensure_ascii=False) for c in cells)
        + "\n]"
    )


def cells_texts(cells):
    """칸 글자 목록: 글자가 있는 칸만 한 줄에 하나씩 "(row,col) 글자". 출력: str"""
    return "## 칸 글자 목록\n" + "\n".join(
        f"({c['row']},{c['col']}) {' '.join(c['text'].split())}"
        for c in cells
        if (c.get("text") or "").strip()
    )


def request_diagram(block_id, cells, force=False, model=MODEL, cache=None):
    """칸 그림 + 칸 글자 목록을 LLM에 묻는다 (저장한 답이 있으면 그것, 그림도 그리지 않는다).
    그림 바이트는 글꼴·환경마다 달라 열쇠에 쓰지 않고, 그림의 바탕인 cells 원본 글을 쓴다. 출력: dict (request_structured_response 출력)"""
    texts = cells_texts(cells)
    return request_structured_response(
        TASK,
        block_id,
        INSTRUCTIONS,
        texts,
        DiagramAnswer,
        force,
        model=model,
        **({"cache": cache} if cache is not None else {}),
        image=lambda: cells_png(cells),
        key_text="[칸 그림]" + cells_raw(cells) + texts,
    )


def resolve_diagram(block_id, cells, force=False, model=MODEL, cache=None):
    """LLM 판별과 테두리·화살표 기반 연결을 조합해 도식 답을 반환한다."""
    saved = request_diagram(block_id, cells, force, model, cache)
    llm, usage = saved["answer"], saved.get("usage")
    if not llm["connected"]:
        return {**llm, "mermaid": "", "source": "not_connected", "usage": usage}
    g = build_graph(cells)
    ok, why = validate_graph(cells, g)
    if ok:
        return {
            **llm,
            "mermaid": graph_to_mermaid(g),
            "source": "mech",
            "why": why,
            "usage": usage,
        }
    return {
        **llm,
        "mermaid": _strip_fence(llm["mermaid"]),
        "source": "llm",
        "why": why,
        "usage": usage,
    }


def _strip_fence(m):
    """LLM이 ```mermaid 울타리를 붙여 답했으면 벗긴다."""
    lines = m.strip().splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def convert_diagrams(doc, force=False, model=MODEL, log=None, *, cache=None):
    """도식 블록을 Mermaid 또는 일반 표로 제자리 변환해 문서를 반환한다.

    LLM 캐시·API를 사용하며 log에 표별 변환 결과를 추가할 수 있다."""
    for b in doc["blocks"]:
        a = b.get("attributes") or {}
        if b["type"] != "diagram" or not a.get("cells"):
            continue
        # PDF에서 확인한 마크다운 표는 기존 HWP 모델 변환 대상으로 보내지 않는다.
        if a.get("pdf_diagram_source") == "line_detection":
            continue
        ans = resolve_diagram(b["block_id"], a["cells"], force, model, cache)
        caption = a.get("caption") or ""
        a.update(
            diagram_kind=ans["kind"],
            diagram_source=ans["source"],
            diagram_reason=ans["reason"],
        )
        if not ans["mermaid"].startswith(
            "flowchart"
        ):  # 연결 표 아님 (드물게 연결 표인데 Mermaid가 비면 표로 둔다)
            a["diagram_source"] = (
                "not_connected" if ans["source"] == "not_connected" else "llm_empty"
            )
            b["type"] = "table"
            a["kind"] = "data"
            b["content"] = (caption + "\n" + table_markdown(a)).strip()
        else:
            b["content"] = (
                caption + "\n```mermaid\n" + ans["mermaid"] + "\n```"
            ).strip()
        if log is not None:
            log.append(
                {
                    "block_id": b["block_id"],
                    "source": ans["source"],
                    "kind": ans["kind"],
                    "why": ans.get("why", ""),
                    "usage": ans["usage"],
                }
            )
    return doc
