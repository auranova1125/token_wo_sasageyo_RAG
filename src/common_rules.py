"""olefile과 kordoc 결과에 똑같이 쓰는 공통 규칙.

두 도구가 표·글을 각자 읽어 오면, 그 뒤의 정리(합친 칸, 표 종류, 일정 막대, 표지·목차, 마크다운)는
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
TOC_MARK = re.compile(r"^(목차|차례|contents|tableofcontents)$", re.I)
TOC_LINE = re.compile(r"\S.*(\t|[.·…‥ㆍ]{3,}|\s{3,})\s*-?\s*\d{1,3}\s*-?\s*$")   # 제목 + (탭/점선/긴 공백) + 쪽 번호


def compact(s):
    return re.sub(r"\s+", "", s or "")


def block_text(b):
    if b["type"] == "text":
        return b["text"]
    if b["type"] == "table":
        return "\n".join(" ".join(t for t in row if t) for row in to_grid(b, repeat=False))
    return ""


def lines_of(b):
    return [l for l in block_text(b).split("\n") if compact(l)]


def title_key(s):
    """제목 비교용: 글자·숫자만 남긴다 (문장부호·띄어쓰기 무시)."""
    return "".join(ch for ch in s if ch.isalnum())


def entry_key(line):
    """목차 항목 한 줄에서 첫 제목만 떼어 비교용으로 (탭·점선·긴 공백 뒤는 쪽 번호라 버림)."""
    return title_key(re.split(r"\t|[.·…‥ㆍ]{3,}|\s{3,}", line.strip())[0])


def split_cover_toc(blocks):
    """앞부분을 표지(cover)·목차(toc)·본문(body)으로 나눠 블록마다 "part"를 붙인다.

    - 목차: 첫 줄이 "목차/차례/CONTENTS"인 블록(글·표 모두)부터, 목차의 첫 항목 제목이 본문에 다시 나오기 직전까지.
      첫 항목 제목은 탭·점선 앞부분만 쓰고(예: "Ⅰ. 사업 개요⇥1" → "Ⅰ. 사업 개요"), 비교할 때는 문장부호·띄어쓰기를
      무시한다 ("Ⅰ. 사업 개요" = "Ⅰ 사업개요"). 목차 항목이 "목차" 블록 안에 같이 들어 있어도(표·한 칸) 처리한다.
    - "목차" 글자가 없으면: 끝에 쪽 번호가 붙은 한 줄짜리 글이 3개 이상 이어지는 구간을 목차로 본다.
    - 표지: 목차 앞의 블록. 목차가 없으면 표지도 없는 것으로 둔다 (본문을 잘못 자르지 않도록).
    [결정] 표지는 본문 글에 남긴다 (사업명이 표지에 있음). 목차는 본문 글에서 빼고 따로 보관한다
    (제목을 한 번 더 적은 것이라 토큰만 늘어남).
    돌려주는 값: 기록용 정보 {"toc_found", "cover_blocks", "toc_blocks", "toc_end_found"}
    """
    for b in blocks:
        b["part"] = "body"
    start = next((i for i, b in enumerate(blocks[:300])
                  if (ls := lines_of(b)) and TOC_MARK.match(compact(ls[0]))), None)
    if start is None:
        # "목차" 글자가 없거나 그림인 문서: 끝에 쪽 번호가 붙은 한 줄짜리 글(예: "1. 사업 개요⇥1")이
        # 3개 이상 이어지는 첫 구간을 목차로 본다
        run = []
        for i, b in enumerate(blocks[:300]):
            t = block_text(b).strip()
            if b["type"] == "text" and "\n" not in t and TOC_LINE.search(t):
                run.append(i)
                continue
            if len(run) >= 3:
                break
            run = []
        if len(run) < 3:
            return {"toc_found": False, "cover_blocks": 0, "toc_blocks": 0}
        for b in blocks[:run[0]]:
            b["part"] = "cover"
        for b in blocks[run[0]:run[-1] + 1]:
            b["part"] = "toc"
        return {"toc_found": True, "toc_by": "쪽 번호 줄", "cover_blocks": run[0], "toc_blocks": len(run)}

    first_key = next((entry_key(l) for l in lines_of(blocks[start])[1:] if entry_key(l)), None)
    end = None
    for i in range(start + 1, min(len(blocks), start + 400)):
        lines = lines_of(blocks[i])
        if not lines:
            continue
        if first_key is None:
            first_key = entry_key(lines[0])
            continue
        if title_key(lines[0]) == first_key and not TOC_LINE.search(lines[0]):
            end = i                              # 첫 항목 제목이 쪽 번호 없이 다시 나오면 본문 시작
            break
    end_by = "첫 항목 재등장"
    if end is None:
        # 첫 항목이 본문에 같은 모양으로 다시 안 나오면(예: 본문 제목이 제목 상자에 두 줄로 들어 있음),
        # "목차" 블록 뒤로 쪽 번호가 붙은 줄만 이어지는 동안을 목차로 본다
        end = start + 1
        while end < len(blocks) and (ls := lines_of(blocks[end])) and all(TOC_LINE.search(l) for l in ls):
            end += 1
        end_by = "쪽 번호 줄"
    for b in blocks[:start]:
        b["part"] = "cover"
    for b in blocks[start:end]:
        b["part"] = "toc"
    return {"toc_found": True, "cover_blocks": start, "toc_blocks": end - start, "toc_end_by": end_by}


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


def finalize(blocks, doc_id, out_dir=None, tool="", heading_fn=None):
    """두 도구가 만든 블록 목록에 공통 정리를 순서대로 적용하고 결과를 저장한다.
    쓸모없는 행·열 지우기 → 표 종류 구분 → 꾸미기용 표는 글로 → 표지·목차 분리 → (도구별) 제목 판단 → 제목 경로 → 마크다운.
    heading_fn: 블록 목록을 받아 제목에 "heading_level"을 붙이는 함수 (olefile만 씀. kordoc은 자체 제목을 이미 붙여 옴)."""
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
    diagram_dir = Path(out_dir) / "diagrams" if out_dir else None
    md = render_markdown(blocks, diagram_dir, doc_id)
    summary = {"table_kinds": kinds, "dropped_grid_lines": dropped, **parts,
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
