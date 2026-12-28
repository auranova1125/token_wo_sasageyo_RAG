"""도식(diagram) 블록을 Mermaid로 바꾼다: LLM(칸 그림) + 코드(mech)를 섞는 mix.

팀 규격: diagram 블록의 content는 조직도·흐름도의 관계를 표현한 Mermaid flowchart TD다 (파이프라인은 Mermaid를 만들지 않음).

판정 흐름 (표 하나마다):
  ① LLM: cells로 다시 그린 칸 그림 + 칸 글자 목록을 보고 연결 표인지·종류·Mermaid를 답한다.
     연결 표가 아니면 → 블록 type을 table로 바꾸고 content는 일반 표 마크다운.
  ② 코드(mech): 상자가 모두 한 덩어리로 이어졌고 ③ 상자 밖 글자가 없으면 → 연결은 mech의 Mermaid.
     아니면 → 연결은 LLM의 Mermaid (도형 화살표·(YES)/(NO) 라벨 등은 코드가 못 옮긴다).
  어느 쪽이든 종류·이유는 LLM 답이고, attributes에 연결을 만든 쪽(diagram_source)을 남긴다.

칸 그림은 원본 HWP 그림이 아니라 파서가 뽑은 cells(위치·테두리·글자)만으로 다시 그린 것이다. 메모리에서만 만들고 저장하지 않는다.
답은 data/processed/llm_sections/diagrams_image_box2/{block_id}.json에 저장하고, 모델·지시문·칸이 같으면 다시 부르지 않는다.
결과 확인: notebooks/diagram_check.ipynb / 버린 방식의 기록: notebooks/ai_diagram.ipynb (실행하지 않음).
"""

import io
import json

from pydantic import BaseModel

from .diagram_mech import mech_graph, mech_mermaid, mech_ok
from .llm import MODEL, call_llm
from .rendering import table_markdown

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

# 칸 그림 글꼴: 앞에서부터 설치된 것을 쓴다 (Windows 맑은 고딕, macOS, Linux·GCP 나눔·Noto). 뒤의 둘은 ⑯ 같은 기호 대체용.
KOREAN_FONTS = [
    "Malgun Gothic",
    "AppleGothic",
    "NanumGothic",
    "Noto Sans CJK KR",
    "Noto Sans KR",
]
SYMBOL_FONTS = ["Segoe UI Symbol", "DejaVu Sans"]


class DiagramAnswer(BaseModel):
    """LLM 답: 연결 표인가, 종류, 이유, Mermaid (연결 표가 아니면 빈 문자열)."""

    connected: bool
    kind: str
    reason: str
    mermaid: str


# ─── LLM 입력 ────────────────────────────────────────────────────────────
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


def _text_w(s, fs=8):
    """글자 폭 어림 (인치). 한글·전각은 1.15em, 나머지(영문·숫자·기호)는 0.6em."""
    return sum(1.15 if ord(ch) > 0x2E7F else 0.6 for ch in s) * fs / 72


def _wrap(t, maxw, fs=8):
    """글을 폭 maxw(인치)에 맞춰 줄바꿈. 띄어쓰기에서 먼저 끊고, 한 단어가 너무 길면 글자 단위로 자른다."""
    lines, cur = [], ""
    for word in t.split():
        cand = f"{cur} {word}" if cur else word
        if _text_w(cand, fs) <= maxw:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        while _text_w(word, fs) > maxw and len(word) > 1:
            k = 1
            while k < len(word) - 1 and _text_w(word[: k + 1], fs) <= maxw:
                k += 1
            lines.append(word[:k])
            word = word[k:]
        cur = word
    return lines + ([cur] if cur else [])


def fit_grid(cells, fs=8, pad=0.2, maxw=1.8, least=0.3):
    """칸 크기를 글자 양에 맞춘 격자. 열 폭은 그 열 글자 중 가장 긴 것(최대 maxw인치)에, 행 높이는 줄 수에 맞춘다.
    (모든 칸을 같은 크기로 그리면 긴 글자가 상자 밖으로 넘쳐 선과 겹쳤다: 실험 23개 중 16개 표)
    출력: (열 폭 list W, 행 높이 list H (인치), 칸별 줄바꿈 글 {id(칸): [줄]})"""
    rows = max(c["row"] + c["rowspan"] for c in cells)
    cols = max(c["col"] + c["colspan"] for c in cells)
    W, H = [least] * cols, [least] * rows
    texts = [
        (c, " ".join(c["text"].split())) for c in cells if (c.get("text") or "").strip()
    ]
    for c, t in sorted(texts, key=lambda x: x[0]["colspan"]):  # 폭: 좁은 칸부터
        span = range(c["col"], c["col"] + c["colspan"])
        need = min(_text_w(t, fs), maxw) + pad
        have = sum(W[j] for j in span)
        if have < need:
            for j in span:
                W[j] += (need - have) / c["colspan"]
    wrapped = {}
    for c, t in sorted(texts, key=lambda x: x[0]["rowspan"]):  # 높이: 줄 수에 맞춰
        width = sum(W[j] for j in range(c["col"], c["col"] + c["colspan"])) - pad
        wrapped[id(c)] = _wrap(t, width, fs)
        span = range(c["row"], c["row"] + c["rowspan"])
        need = len(wrapped[id(c)]) * fs * 1.3 / 72 + pad
        have = sum(H[i] for i in span)
        if have < need:
            for i in span:
                H[i] += (need - have) / c["rowspan"]
    return W, H, wrapped


def _fonts():
    from matplotlib import font_manager

    have = {f.name for f in font_manager.fontManager.ttflist}
    korean = [f for f in KOREAN_FONTS if f in have]
    if not korean:
        raise RuntimeError(
            f"칸 그림에 쓸 한글 글꼴이 없습니다. 다음 중 하나를 설치하세요: {KOREAN_FONTS}"
        )
    return korean[:1] + [f for f in SYMBOL_FONTS if f in have]


def cells_png(cells, fs=8, pad=0.2, maxw=1.8, least=0.3):
    """cells를 칸 그림(PNG)으로: 테두리가 true인 변만 검은 선, 글자는 칸 가운데, 칸 크기는 글자 양에 맞춘다.
    borders가 None인 칸(PDF 표 등 테두리 정보 없음)은 네 변을 모두 그린다. 화면 없이 그린다(pyplot 안 씀).
    출력: PNG bytes"""
    from matplotlib.figure import Figure

    rows = max(c["row"] + c["rowspan"] for c in cells)
    cols = max(c["col"] + c["colspan"] for c in cells)
    W, H, wrapped = fit_grid(cells, fs, pad, maxw, least)
    X = [sum(W[:j]) for j in range(cols + 1)]
    total = sum(H)
    Y = [total - sum(H[:i]) for i in range(rows + 1)]  # 위에서부터
    fonts = _fonts()
    fig = Figure(figsize=(X[-1] + 0.4, total + 0.4))
    ax = fig.subplots()
    for c in cells:
        x0, x1 = X[c["col"]], X[c["col"] + c["colspan"]]
        y1, y0 = Y[c["row"]], Y[c["row"] + c["rowspan"]]
        l, r, t, b = c["borders"] or [True] * 4
        for on, xy in [
            (l, ([x0, x0], [y0, y1])),
            (r, ([x1, x1], [y0, y1])),
            (t, ([x0, x1], [y1, y1])),
            (b, ([x0, x1], [y0, y0])),
        ]:
            if on:
                ax.plot(*xy, color="black", lw=1.5, solid_capstyle="butt")
        if id(c) in wrapped:
            ax.text(
                (x0 + x1) / 2,
                (y0 + y1) / 2,
                "\n".join(wrapped[id(c)]),
                ha="center",
                va="center",
                fontsize=fs,
                linespacing=1.15,
                fontfamily=fonts,
            )
    ax.set_xlim(-0.2, X[-1] + 0.2)
    ax.set_ylim(-0.2, total + 0.2)
    ax.set_aspect("equal")
    ax.axis("off")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    return buf.getvalue()


# ─── 섞기 (mix) ──────────────────────────────────────────────────────────
def ask_llm(block_id, cells, force=False, model=MODEL):
    """칸 그림 + 칸 글자 목록을 LLM에 묻는다 (저장한 답이 있으면 그것, 그림도 그리지 않는다).
    그림 바이트는 글꼴·환경마다 달라 열쇠에 쓰지 않고, 그림의 바탕인 cells 원본 글을 쓴다. 출력: dict (call_llm 출력)"""
    texts = cells_texts(cells)
    return call_llm(
        TASK,
        block_id,
        INSTRUCTIONS,
        texts,
        DiagramAnswer,
        force,
        model=model,
        image=lambda: cells_png(cells),
        key_text="[칸 그림]" + cells_raw(cells) + texts,
    )


def diagram_answer(block_id, cells, force=False, model=MODEL):
    """표 하나의 mix 답. 출력: dict {connected, kind, reason, mermaid, source, usage}
    source: "mech"(코드가 연결을 만듦) / "llm"(LLM이 만듦) / "not_connected"(연결 표 아님)"""
    saved = ask_llm(block_id, cells, force, model)
    llm, usage = saved["answer"], saved.get("usage")
    if not llm["connected"]:
        return {**llm, "mermaid": "", "source": "not_connected", "usage": usage}
    g = mech_graph(cells)
    ok, why = mech_ok(cells, g)
    if ok:
        return {
            **llm,
            "mermaid": mech_mermaid(g),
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


def apply_diagrams(doc, force=False, model=MODEL, log=None):
    """규격 문서(spec.to_spec 결과)의 diagram 블록을 mix 답으로 바꾼다 (doc을 고쳐서 돌려준다).
    연결 표: content = 캡션 + ```mermaid 블록, attributes에 diagram_kind·diagram_source·diagram_reason.
    연결 표 아님: type = table, content = 캡션 + 일반 표 마크다운, attributes.kind = "data".
    log: 표마다 결과를 받을 list (선택)."""
    for b in doc["blocks"]:
        a = b.get("attributes") or {}
        if b["type"] != "diagram" or not a.get("cells"):
            continue
        ans = diagram_answer(b["block_id"], a["cells"], force, model)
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
