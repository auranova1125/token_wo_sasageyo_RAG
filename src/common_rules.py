"""olefile과 kordoc 결과에 똑같이 쓰는 공통 규칙.

두 도구가 표·글을 각자 읽어 오면, 그 뒤의 정리(합친 칸, 표 종류, 일정 막대, 표지·목차, 중복 그림, 마크다운)는
모두 이 파일의 함수로 처리한다. 정리 규칙이 같아야 두 도구를 공정하게 비교할 수 있다.

블록 형식 (두 도구 공통)
- 글:   {"type": "text", "text": str, "heading_level": int | None}
- 그림: {"type": "image", "name": str, "file": str | None}
- 표:   {"type": "table", "id": "12" | "12-1", "parent": None | "12", "rows": int, "cols": int,
         "caption": str, "cells": [칸, ...]}
  칸:   {"row", "col", "rowspan", "colspan", "text", "bg": "#RRGGBB" | None, "borders": [왼, 오, 위, 아래] (보이면 True)}
처리 뒤에는 블록마다 "part"(cover/toc/body)와 "heading_path"가 붙고, 표에는 "kind"가 붙는다.
"""
import json
import re
from pathlib import Path

ARROWS = re.compile(r"[→←↑↓↔⇒⇐⇔▶◀▲▼►◄➡➔➜⇨⇦]")
MONTH_LIKE = re.compile(r"\d{1,2}\s*월|M\s*\+\s*\d|^\s*\d{1,2}\s*$|\d+\s*주|분기|\d{4}|상반기|하반기|전반|후반|^\s*\d{1,2}\s*/")
WHITE = {"#FFFFFF", None}


def cell_text(cell):
    return (cell.get("text") or "").strip()


# ─── ⓪ 쓸모없는 행·열 지우기 ──────────────────────────────────────────────
def drop_empty_grid_lines(table):
    """칸이 하나도 시작되지 않는 행·열(모든 칸이 합쳐져 지나가기만 하는 줄)을 지운다.

    원본 표는 칸 너비를 맞추려고 보이지 않는 격자 줄을 두는 경우가 많다. 이 줄을 그대로 두면 합친 칸을
    반복할 때 같은 글자가 한 번 더 들어가 토큰만 늘어난다 (정보는 그대로).
    kordoc은 원래 이렇게 지워서 내보내므로, olefile에도 같게 적용해 두 도구의 표 모양을 맞춘다.
    """
    rows = sorted({c["row"] for c in table["cells"]})
    cols = sorted({c["col"] for c in table["cells"]})
    if len(rows) == table["rows"] and len(cols) == table["cols"]:
        return 0
    r_new = {r: i for i, r in enumerate(rows)}
    c_new = {k: i for i, k in enumerate(cols)}
    for c in table["cells"]:
        end_r, end_c = c["row"] + c["rowspan"], c["col"] + c["colspan"]
        c["rowspan"] = max(1, sum(1 for r in rows if c["row"] <= r < end_r))
        c["colspan"] = max(1, sum(1 for k in cols if c["col"] <= k < end_c))
        c["row"], c["col"] = r_new[c["row"]], c_new[c["col"]]
    removed = (table["rows"] - len(rows)) + (table["cols"] - len(cols))
    table["rows"], table["cols"] = len(rows), len(cols)
    return removed


# ─── ① 합친 칸: 모든 줄에 반복 ─────────────────────────────────────────────
def to_grid(table, repeat=True):
    """표를 2차원 목록으로 펼친다.

    [결정] 합친 칸은 덮고 있던 모든 자리에 같은 값을 반복한다 (repeat=True, 계획서 10절 ①).
    청크가 표 중간에서 잘려도 각 줄이 혼자서 뜻이 통하게 하려는 것이다. 토큰은 늘어난다.
    """
    grid = [[""] * table["cols"] for _ in range(table["rows"])]
    for c in table["cells"]:
        for r in range(c["row"], min(c["row"] + c["rowspan"], table["rows"])):
            for k in range(c["col"], min(c["col"] + c["colspan"], table["cols"])):
                if repeat or (r == c["row"] and k == c["col"]):
                    grid[r][k] = cell_text(c)
    return grid


def color_grid(table):
    """칸 배경색을 2차원 목록으로 (합친 칸은 덮는 모든 자리에 같은 색)."""
    grid = [[None] * table["cols"] for _ in range(table["rows"])]
    for c in table["cells"]:
        for r in range(c["row"], min(c["row"] + c["rowspan"], table["rows"])):
            for k in range(c["col"], min(c["col"] + c["colspan"], table["cols"])):
                grid[r][k] = c.get("bg")
    return grid


# ─── ② 일정 막대 찾기 ─────────────────────────────────────────────────────
def find_bars(table):
    """칸 배경색으로 그린 일정 막대를 찾아 요약 문장을 만든다.

    규칙 (막대 = 글자 없이 색칠된 칸)
      1. 글자가 있는 칸에 쓰인 색(예: 회색 머리글)은 막대 색이 아니다.
      2. 남은 색으로 칠해진 빈칸이 2개 이상이어야 한다.
      3. 그 칸들이 있는 열의 머리글(막대 줄보다 위쪽 글자)에 월·주·분기·M+n 같은 기간 표시가 있어야 한다.
         → 색칠된 빈칸만으로 정하면 도식·서식 표를 일정표로 착각하기 때문.
    돌려주는 값: {"cells": [(행, 열), ...], "colors": [...], "summary": ["업무: 시작 ~ 끝", ...]} 또는 None
    """
    if table["rows"] < 2 or table["cols"] < 3:
        return None
    text = to_grid(table)
    color = color_grid(table)
    text_colors = {color[r][k] for r in range(table["rows"]) for k in range(table["cols"]) if text[r][k]}
    bar = [(r, k) for r in range(table["rows"]) for k in range(table["cols"])
           if not text[r][k] and color[r][k] not in WHITE and color[r][k] not in text_colors]
    if len(bar) < 2:
        return None
    first_bar_row = min(r for r, _ in bar)
    span = range(min(k for _, k in bar), max(k for _, k in bar) + 1)
    labels = {}
    for k in span:
        labels[k] = []
        for r in range(first_bar_row):
            t = text[r][k]
            if t and t not in labels[k]:
                labels[k].append(t)
    if not any(MONTH_LIKE.search(" ".join(v)) for v in labels.values()):
        return None
    # 요약에는 열마다 막대 바로 위의 머리글 한 줄(가장 아래 글: 8월, M+1 …)만 쓴다.
    # 위쪽의 큰 제목(예: "월별 일정", "행정소요")은 여러 열에 걸쳐 반복되므로 뺀다.
    header = {k: (v[-1] if v else "?") for k, v in labels.items()}

    bar_set = set(bar)
    summary = []
    for r in sorted({r for r, _ in bar}):
        cols = sorted(k for k in range(table["cols"]) if (r, k) in bar_set)
        label = " ".join(dict.fromkeys(t for k, t in enumerate(text[r]) if t and k < cols[0])) or f"{r + 1}행"
        segs, start = [], cols[0]
        for a, b in zip(cols, cols[1:] + [None]):
            if b != a + 1:
                s, e = header.get(start, "?"), header.get(a, "?")
                segs.append(s if s == e else f"{s} ~ {e}")    # 반달 단위 표처럼 시작·끝 머리글이 같으면 한 번만
                start = b
        summary.append(f"{label}: {', '.join(segs)}")
    return {"cells": bar, "colors": sorted({color[r][k] for r, k in bar}), "summary": summary}


# ─── ③ 표 종류 구분: 꾸미기 / 일정 / 도식 / 일반 ─────────────────────────────
def classify_table(table):
    """표를 네 종류로 나눈다. 어떤 근거로 나눴는지도 함께 돌려준다.

    - layout  (꾸미기용): 1칸짜리이거나 서로 다른 글이 2개 이하 (제목 상자 등) → 글로 바꾼다
    - schedule(일정표)  : find_bars()가 막대를 찾은 표 → 표 + ■ + 막대 요약 문장
    - diagram (도식)    : 표로 그린 그림 (조직도·흐름도·구성도) → 구조 파일로 따로 저장
        근거: 화살표가 든 칸 2개 이상, 또는 (칸 6개 이상 + 테두리가 안 보이는 칸 30% 이상 + 빈칸 40% 이상)
              (도식은 칸을 위치 잡기용으로 써서 테두리 없는 빈칸이 많다. 서식 표는 빈칸이 많아도 테두리가 있다)
        한계: 글자 모양·테두리만 보는 추측 규칙이다. 테두리 없는 서명란·그림 모음 표를 도식으로,
              테두리를 다 그린 도식을 일반 표로 볼 수 있다 (10개 문서에서 확인됨).
    - data    (일반 표) : 나머지 → 마크다운 표
    """
    texts = [cell_text(c) for c in table["cells"]]
    distinct = set(texts) - {""}
    n = len(table["cells"])
    if table["rows"] * table["cols"] <= 1 or len(distinct) <= 2:
        return "layout", {"distinct_texts": len(distinct)}
    bars = find_bars(table)
    if bars:
        table["bars"] = bars
        return "schedule", {"bar_cells": len(bars["cells"]), "bar_colors": bars["colors"]}
    arrow_cells = sum(1 for t in texts if ARROWS.search(t))
    borderless = sum(1 for c in table["cells"] if c.get("borders") is not None and not any(c["borders"]))
    empty = sum(1 for t in texts if not t)
    info = {"cells": n, "arrow_cells": arrow_cells,
            "borderless_ratio": round(borderless / n, 2), "empty_ratio": round(empty / n, 2)}
    if n >= 4 and (arrow_cells >= 2 or (n >= 6 and borderless / n >= 0.3 and empty / n >= 0.4)):
        return "diagram", info
    return "data", info


# ─── ④ 표지·목차 분리 ─────────────────────────────────────────────────────
# "목차" 표시: 앞뒤 꾸밈 기호(- 목 차 -, 【목차】, <목차>, • 목차 •)와 글자 사이 띄어쓰기를 허용한다.
# 표시 뒤에 목차 항목이 같은 줄에 붙어 있으면 그 나머지를 group(2)로 돌려준다.
TOC_MARK = re.compile(r"^[\W_]*(목\s*차|차\s*례|contents|table\s+of\s+contents)(?![가-힣A-Za-z])[\W_]*(.*)$", re.I)
TOC_LINE = re.compile(r"\S.*(\t|[.·…‥ㆍ]{3,}|\s{3,})\s*-?\s*\d{1,3}\s*-?\s*$")   # 제목 + (탭/점선/긴 공백) + 쪽 번호
TOC_ENTRY = re.compile(r"[^\t\s][^\t]*?\t\s*-?\s*\d{1,3}\s*-?(?=\s|$)")              # 한 줄에 여러 항목이 붙은 경우 항목 하나
IMG_MARK = re.compile(r"\[그림:[^\]]*\]")
TOC_MAX_BLOCKS, TOC_MAX_CHARS = 120, 8000   # 목차가 이보다 길면 잘못 잡은 것으로 본다 (본문을 통째로 지우지 않도록)
COVER_MAX_BLOCKS, COVER_MAX_CHARS = 30, 3000  # 표지가 이보다 길면 본문 속 "목차"(예: 제안서 목차 양식)를 잘못 잡은 것으로 본다


def compact(s):
    return re.sub(r"\s+", "", s or "")


def block_text(b):
    if b["type"] == "text":
        return b["text"]
    if b["type"] == "table":
        return "\n".join(" ".join(t for t in row if t) for row in to_grid(b, repeat=False))
    return ""


def lines_of(b):
    """블록의 글 줄 목록 (빈 줄과 [그림: …] 표시는 뺀다)."""
    return [l for l in (IMG_MARK.sub("", x) for x in block_text(b).split("\n")) if compact(l)]


def toc_mark(line):
    """줄이 "목차" 표시면 표시 뒤에 붙은 나머지 글(없으면 "")을, 아니면 None을 돌려준다.
    "제안서 목차를 따른다"처럼 문장 속 "목차"는 표시로 보지 않는다 (줄 맨 앞이어야 하고, 뒤에 글이 있으면
    그 글이 쪽 번호 달린 목차 항목이어야 함)."""
    m = TOC_MARK.match(line.strip())
    if not m:
        return None
    rest = m.group(2).strip()
    if rest and not (TOC_ENTRY.search(rest) or TOC_LINE.search(rest)):
        return None
    return rest


def many_entries(b, n=3):
    """한 블록 안에 "제목⇥쪽" 항목이 n개 이상 붙어 있으면 목차 덩어리로 본다."""
    return b["type"] in ("text", "table") and sum(len(TOC_ENTRY.findall(l)) for l in lines_of(b)) >= n


def title_key(s):
    """제목 비교용: 글자·숫자만 남긴다 (문장부호·띄어쓰기 무시)."""
    return "".join(ch for ch in s if ch.isalnum())


def entry_key(line):
    """목차 항목 한 줄에서 첫 제목만 떼어 비교용으로 (탭·점선·긴 공백 뒤는 쪽 번호라 버림).
    kordoc처럼 쪽 번호 앞이 빈칸 하나인 경우("Ⅰ. 사업 개요 1")도 끝의 쪽 번호를 뗀다."""
    head = re.split(r"\t|[.·…‥ㆍ]{3,}|\s{3,}", IMG_MARK.sub("", line).strip())[0]
    return title_key(re.sub(r"\s+-?\s*\d{1,3}\s*-?\s*$", "", head))


def mark_lines(b):
    """블록 앞부분의 "목차" 표시가 몇 줄인지 (없으면 0). "목", "차"가 두 줄로 나뉜 경우(세로쓰기)는 2줄로 본다.
    돌려주는 값: (표시가 끝나는 줄 번호, 표시 뒤 같은 줄에 붙은 나머지 글)"""
    if b["type"] not in ("text", "table"):
        return 0, ""
    ls = lines_of(b)[:3]
    for i, l in enumerate(ls[:2]):
        if (rest := toc_mark(l)) is not None:
            return i + 1, rest
        if i + 1 < len(ls) and len(compact(l)) == 1 and (rest := toc_mark(l + ls[i + 1])) is not None:
            return i + 2, rest
    return 0, ""


def split_cover_toc(blocks):
    """앞부분을 표지(cover)·목차(toc)·본문(body)으로 나눠 블록마다 "part"를 붙인다.

    - 목차 시작: 앞쪽 300블록 안에서 "목차/차례/CONTENTS" 표시가 있는 블록 (toc_mark).
      꾸밈 기호(- 목 차 -, 【목차】, <목차>), 같은 줄의 그림 표시, 표시 뒤에 붙은 항목, "목"·"차"가 두 줄로
      나뉜 세로쓰기까지 허용한다 (mark_lines).
      표시 바로 앞 블록이 "제목⇥쪽" 항목 덩어리면(표 안 목차가 표시보다 먼저 나온 경우) 거기서부터 목차로 본다.
    - 목차 끝: 목차의 첫 항목 제목이 쪽 번호 없이 본문에 다시 나오기 직전까지.
      첫 항목 제목은 탭·점선 앞부분만 쓰고(예: "Ⅰ. 사업 개요⇥1" → "Ⅰ. 사업 개요"), 비교할 때는 문장부호·띄어쓰기를
      무시한다 ("Ⅰ. 사업 개요" = "Ⅰ 사업개요"). 쪽 번호가 없는 목차도 이 방법으로 끝을 찾는다.
      첫 항목이 다시 안 나오면, 표시 뒤로 쪽 번호 달린 줄(또는 항목 덩어리)만 이어지는 동안을 목차로 본다.
    - "목차" 표시가 없으면: 끝에 쪽 번호가 붙은 한 줄짜리 글이 3개 이상 이어지거나,
      한 블록에 "제목⇥쪽" 항목이 3개 이상 붙은 덩어리가 있는 첫 구간을 목차로 본다.
    - 안전장치: 목차로 잡힌 구간이 TOC_MAX_BLOCKS 블록이나 TOC_MAX_CHARS 글자를 넘거나, 그 앞(표지)이
      COVER_MAX_BLOCKS 블록이나 COVER_MAX_CHARS 글자를 넘으면 잘못 잡은 것으로 보고 다음 "목차" 표시를 본다
      (본문 속 "§ 목차"처럼 제안서 목차 양식을 목차로 잡아 앞쪽 본문을 표지로 만드는 일을 막음).
    - 표지: 목차 앞의 블록. 목차가 없으면 표지도 없는 것으로 둔다 (본문을 잘못 자르지 않도록).
    [결정] 표지는 본문 글에 남긴다 (사업명이 표지에 있음). 목차는 본문 글에서 빼고 따로 보관한다
    (제목을 한 번 더 적은 것이라 토큰만 늘어남).
    돌려주는 값: 기록용 정보 {"toc_found", "cover_blocks", "toc_blocks", "toc_end_by"}
    """
    for b in blocks:
        b["part"] = "body"
    none = {"toc_found": False, "cover_blocks": 0, "toc_blocks": 0, "toc_end_by": ""}

    def looks_toc(b):
        ls = lines_of(b)
        return bool(ls) and (many_entries(b) or all(TOC_LINE.search(l) for l in ls))

    def is_mark(b):
        return mark_lines(b)[0] > 0

    def still_toc(k):
        """k번째 블록이 목차의 이어짐인가: 항목 줄·항목 덩어리, 다음 쪽의 "목차" 표시 반복,
        또는 쪽 번호 없는 장 제목 한 줄(예: "Ⅱ. 과업의 범위") 바로 뒤에 항목 줄이 오는 경우."""
        if k >= len(blocks):
            return False
        b = blocks[k]
        if b["type"] == "image":
            return k + 1 < len(blocks) and (looks_toc(blocks[k + 1]) or is_mark(blocks[k + 1]))
        if looks_toc(b) or is_mark(b):
            return True
        ls = lines_of(b)
        return (b["type"] == "text" and len(ls) == 1 and len(compact(ls[0])) <= 30
                and k + 1 < len(blocks) and looks_toc(blocks[k + 1]))

    def accept(start, end, end_by):
        while still_toc(end):                    # 목차가 여러 쪽·여러 표로 나뉜 경우 뒤쪽 조각까지
            end += 1
        size = sum(len(block_text(b)) for b in blocks[start:end])
        if end - start > TOC_MAX_BLOCKS or size > TOC_MAX_CHARS:
            return None
        if start > COVER_MAX_BLOCKS or sum(len(block_text(b)) for b in blocks[:start]) > COVER_MAX_CHARS:
            return None
        for b in blocks[:start]:
            b["part"] = "cover"
        for b in blocks[start:end]:
            b["part"] = "toc"
        return {"toc_found": True, "cover_blocks": start, "toc_blocks": end - start, "toc_end_by": end_by}

    for mark in (i for i, b in enumerate(blocks[:300]) if is_mark(b)):
        start = mark
        while start > 0 and blocks[start - 1]["type"] != "image" and many_entries(blocks[start - 1]):
            start -= 1
        # 첫 항목 제목: 목차 구간 첫 블록부터 차례로, "목차" 표시 줄은 표시 뒤 나머지만 본다
        first_key, i = None, start
        while first_key is None and i < min(len(blocks), mark + 50):
            ls = lines_of(blocks[i])
            if i == mark:                        # "목차" 표시 줄은 빼고, 표시 뒤에 붙은 글만 본다
                n, rest = mark_lines(blocks[i])
                ls = [rest] + ls[n:]
            for l in ls:
                if k := entry_key(l):
                    first_key = k
                    break
            i += 1
        end = None
        for j in range(max(i, mark + 1), min(len(blocks), mark + 400)):
            ls = lines_of(blocks[j])
            if ls and title_key(ls[0]) == first_key and not TOC_LINE.search(ls[0]) and not many_entries(blocks[j]):
                end = j                              # 첫 항목 제목이 쪽 번호 없이 다시 나오면 본문 시작
                break
        end_by = "첫 항목 재등장"
        if end is None:
            # 첫 항목이 본문에 같은 모양으로 다시 안 나오면(예: 본문 제목이 제목 상자에 두 줄로 들어 있음),
            # "목차" 블록 뒤로 쪽 번호가 붙은 줄만 이어지는 동안을 목차로 본다
            end = mark + 1                       # 뒤쪽 항목 줄은 accept에서 이어 붙인다
            end_by = "쪽 번호 줄"
        got = accept(start, end, end_by)
        if got:
            return got

    # "목차" 표시가 없거나 그림인 문서: 끝에 쪽 번호가 붙은 한 줄짜리 글(예: "1. 사업 개요⇥1")이
    # 3개 이상 이어지거나, 항목이 3개 이상 붙은 덩어리가 있는 첫 구간을 목차로 본다
    run = []
    for i, b in enumerate(blocks[:300]):
        t = block_text(b).strip()
        if (b["type"] == "text" and "\n" not in t and TOC_LINE.search(t)) or many_entries(b):
            run.append(i)
            continue
        if len(run) >= 3 or any(many_entries(blocks[k]) for k in run):
            break
        run = []
    if run and (len(run) >= 3 or any(many_entries(blocks[k]) for k in run)):
        return accept(run[0], run[-1] + 1, "쪽 번호 줄(표시 없음)") or none
    return none


# ─── ⑤ 제목 경로 ──────────────────────────────────────────────────────────
def add_heading_path(blocks):
    """블록마다 자기가 속한 제목들의 목록(예: ["Ⅲ. 제안요청", "2. 기능 요구사항"])을 붙인다.
    청크를 나눌 때 "이 내용이 문서 어디에 있는지"를 함께 넘기려는 것이다 (쪽 번호를 대신함)."""
    path = []
    for b in blocks:
        lv = b.get("heading_level") if b["type"] == "text" else None
        if lv and b.get("part") == "body":
            path = path[:lv - 1] + [b["text"].strip()]
            b["heading_path"] = list(path)
        else:
            b["heading_path"] = list(path)


# ─── ⑥ 마크다운 만들기 ────────────────────────────────────────────────────
def esc(s):
    return s.replace("|", "\\|").replace("\n", " ")


def table_markdown(table):
    grid = to_grid(table)
    for r, k in (table.get("bars") or {}).get("cells", []):
        grid[r][k] = "■"
    if not grid or not grid[0]:
        return ""
    lines = ["| " + " | ".join(esc(v) for v in grid[0]) + " |", "|" + "---|" * len(grid[0])]
    lines += ["| " + " | ".join(esc(v) for v in row) + " |" for row in grid[1:]]
    return "\n".join(lines)


def save_diagram(table, path):
    """[도식] 표로 그린 그림을 칸 위치·합침·색·테두리까지 그대로 JSON 파일로 저장한다.
    글자만 이어 붙이면 칸의 배치(어느 상자가 어느 상자 아래인지)가 사라지므로, 원본 구조를 파일로 남겨
    나중에 LLM에 구조째 넘기거나 다시 그릴 수 있게 한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    keep = {k: table[k] for k in ("id", "parent", "rows", "cols", "caption", "cells", "kind_info") if k in table}
    path.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")


def render_markdown(blocks, diagram_dir=None, doc_id=""):
    """블록 목록을 마크다운 글 하나로 만든다. 목차(toc)는 빼고, 표 종류마다 모양을 다르게 한다.
    - 일반 표: 마크다운 표 (표 안의 표가 있으면 칸에 [표 12-1] 표시, 안쪽 표는 바로 뒤에 따로)
    - 일정표: 마크다운 표 + 막대 칸 ■ + "일정 막대 요약" 줄
    - 도식: [도식 n] 표시 + 구조 파일 경로 + 줄마다 글자 (검색용)
    - 꾸미기 표: 글로"""
    parts = []
    for b in blocks:
        if b.get("part") == "toc":
            continue
        if b["type"] == "text":
            lv = b.get("heading_level")
            parts.append(("#" * lv + " " + b["text"].strip()) if lv and b.get("part") == "body" else b["text"])
        elif b["type"] == "image":
            parts.append(f"[그림: {b['name']}]")
        elif b["type"] == "table":
            head = []
            if b.get("parent"):
                head.append(f"[표 {b['id']}] (표 {b['parent']} 안의 표)")
            elif b.get("has_children"):
                head.append(f"[표 {b['id']}]")
            if b.get("caption"):
                head.append(b["caption"])
            kind = b.get("kind")
            if kind == "layout":
                body = block_text(b)
            elif kind == "diagram":
                rel = None
                if diagram_dir is not None:
                    p = Path(diagram_dir) / f"{doc_id}_표{b['id']}.json"
                    save_diagram(b, p)
                    rel = p.name
                rows = [" | ".join(dict.fromkeys(t for t in row if t)) for row in to_grid(b, repeat=False)]
                body = f"[도식 {b['id']}]" + (f" (구조 파일: {rel})" if rel else "") + "\n" + "\n".join(r for r in rows if r)
            else:
                body = table_markdown(b)
                if kind == "schedule":
                    body += "\n\n일정 막대 요약:\n" + "\n".join("- " + s for s in b["bars"]["summary"])
            parts.append("\n".join(head + [body]))
    return "\n\n".join(p for p in parts if p and p.strip())


# ─── ⑤-1 중복 그림 지우기 ─────────────────────────────────────────────────
def dedup_images(blocks, image_dir):
    """한 문서 안에서 내용(바이트)이 똑같은 그림 파일을 하나만 남긴다.

    hwp에는 서로 다른 그림으로 등록됐지만 내용은 같은 그림이 있다 (94개 중 5개 문서, 같은 그림 2~4번).
    - 읽는 순서로 처음 나온 파일을 남기고, 뒤의 같은 파일은 지운다.
    - 그림 블록과 표 칸·글 속의 [그림: 파일명] 표시는 남긴 파일 이름으로 바꾼다.
      같은 그림이 문서 여러 곳에 나오면 블록은 그대로 두어 위치 정보는 지킨다 (파일만 하나).
    - image_dir에는 다른 문서의 그림도 있을 수 있어(olefile), 이 문서 블록이 가리키는 파일만 본다.
    참고: 등록되지 않은 채 hwp 안에 남은 그림 사본(예: KOICA 문서의 같은 그림 19번)은 여기까지 오지 않는다.
    olefile은 DocInfo에 등록된 그림만 저장하고(olefile_extract.save_images), kordoc도 등록된 그림만 꺼낸다.
    돌려주는 값: {"duplicate_images": 지운 파일 수, "duplicate_image_map": {지운 이름: 남긴 이름}}"""
    import hashlib
    if image_dir is None:
        return {"duplicate_images": 0, "duplicate_image_map": {}}
    image_dir = Path(image_dir)

    def mark_name(mark):                           # "[그림: a.png]" → "a.png"
        return mark[len("[그림:"):-1].strip()

    def texts_of(b):                               # 그림 표시가 들어갈 수 있는 글자들
        if b["type"] == "text":
            return [b.get("text")]
        if b["type"] == "table":
            return [c.get("text") for c in b.get("cells", [])] + [b.get("caption")]
        return []

    order = []                                     # 읽는 순서대로, 이 문서가 가리키는 그림 파일 이름
    def note(name):
        if name and name not in order and (image_dir / name).is_file():
            order.append(name)
    for b in blocks:
        if b["type"] == "image":
            note(b.get("file"))
        for t in texts_of(b):
            for m in IMG_MARK.findall(t or ""):
                note(mark_name(m))

    first, remap = {}, {}
    for name in order:
        h = hashlib.md5((image_dir / name).read_bytes()).hexdigest()
        if h in first:
            remap[name] = first[h]
        else:
            first[h] = name
    if not remap:
        return {"duplicate_images": 0, "duplicate_image_map": {}}

    def fix(t):
        if not t:
            return t
        return IMG_MARK.sub(lambda m: f"[그림: {remap.get(mark_name(m.group(0)), mark_name(m.group(0)))}]", t)
    for b in blocks:
        if b["type"] == "image" and b.get("file") in remap:
            old = b["file"]
            b["file"] = remap[old]
            if b.get("name") == old:
                b["name"] = remap[old]
            b["duplicate_of"] = old                 # 원래 가리키던 파일 (지워짐)
        elif b["type"] == "text":
            b["text"] = fix(b["text"])
        elif b["type"] == "table":
            for c in b.get("cells", []):
                c["text"] = fix(c.get("text"))
            b["caption"] = fix(b.get("caption"))
    for name in remap:
        (image_dir / name).unlink()
    return {"duplicate_images": len(remap), "duplicate_image_map": remap}


def finalize(blocks, doc_id, out_dir=None, tool="", heading_fn=None, image_dir=None):
    """두 도구가 만든 블록 목록에 공통 정리를 순서대로 적용하고 결과를 저장한다.
    쓸모없는 행·열 지우기 → 표 종류 구분 → 꾸미기용 표는 글로 → 표지·목차 분리 → (도구별) 제목 판단 → 제목 경로
    → 중복 그림 지우기 → 마크다운.
    heading_fn: 블록 목록을 받아 제목에 "heading_level"을 붙이는 함수 (olefile만 씀. kordoc은 자체 제목을 이미 붙여 옴).
    image_dir: 이 문서의 그림 파일이 저장된 폴더 (olefile: out/images, kordoc: out/raw/images/{doc_id}).
               주면 내용이 같은 그림 파일을 하나만 남긴다 (dedup_images)."""
    kinds, dropped = {}, 0
    for i, b in enumerate(blocks):
        if b["type"] == "table":
            if b["cells"]:
                dropped += drop_empty_grid_lines(b)
            b["kind"], b["kind_info"] = classify_table(b)
            kinds[b["kind"]] = kinds.get(b["kind"], 0) + 1
            if b["kind"] == "layout":             # 제목 상자 등: 글 블록으로 바꿔 제목 판단 대상에 넣는다
                blocks[i] = {"type": "text", "text": block_text(b).strip(), "from_table": b["id"],
                             **({"page": b["page"]} if "page" in b else {})}
    blocks[:] = [b for b in blocks if b["type"] != "text" or b["text"].strip()]
    parts = split_cover_toc(blocks)
    if heading_fn:
        parts.update(heading_fn(blocks) or {})
    add_heading_path(blocks)
    dup = dedup_images(blocks, image_dir)
    diagram_dir = Path(out_dir) / "diagrams" if out_dir else None
    md = render_markdown(blocks, diagram_dir, doc_id)
    summary = {"table_kinds": kinds, "dropped_grid_lines": dropped, **parts, **dup,
               "headings": sum(1 for b in blocks if b["type"] == "text" and b.get("heading_level") and b["part"] == "body"),
               "images": md.count("[그림:"),                   # 본문·표 칸 안의 그림 자리 모두
               "nested_tables": sum(1 for b in blocks if b["type"] == "table" and b.get("parent"))}
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{doc_id}.md").write_text(md, encoding="utf-8")
        (out / f"{doc_id}.json").write_text(json.dumps({"tool": tool, "doc_id": doc_id, "summary": summary,
                                                        "blocks": blocks}, ensure_ascii=False), encoding="utf-8")
    return md, summary
