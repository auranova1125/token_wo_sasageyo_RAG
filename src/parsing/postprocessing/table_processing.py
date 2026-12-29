"""추출된 셀 격자를 정리하고 일반 표·일정표·도식을 분류한다."""

import re


def compact(text):
    """비교에 사용할 문자열에서 공백을 제거한다."""
    return re.sub(r"\s+", "", text or "")


ARROWS = re.compile(r"[→←↑↓↔⇒⇐⇔▶◀▲▼►◄➡➔➜⇨⇦]")


MONTH_LIKE = re.compile(
    r"\d{1,2}\s*월|M\s*\+\s*\d|^\s*\d{1,2}\s*$|\d+\s*주|분기|\d{4}|상반기|하반기|전반|후반|^\s*\d{1,2}\s*/"
)


WHITE = {"#FFFFFF", None}


def cell_text(cell):
    return (cell.get("text") or "").strip()


def drop_empty_grid_lines(table):
    """셀이 시작되지 않는 격자 행·열을 제거하고 위치·병합 범위를 갱신한다."""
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


THIN_ROW = 500


def merge_thin_rows(table):
    """높이 정보로 얇은 가짜 행을 합치고 제거 수를 반환한다. 사용한 height 필드는 제거한다."""
    n, cells = table["rows"], table["cells"]
    heights = [c.pop("height", None) for c in cells]
    if not any(heights):
        return 0
    ends = {}
    for c, h in zip(cells, heights):
        if h and c["row"] + c["rowspan"] <= n:
            ends.setdefault(c["row"] + c["rowspan"], []).append((c["row"], h))
    y = [0] * (n + 1)
    for e in range(1, n + 1):
        y[e] = max([y[e - 1]] + [y[start] + h for start, h in ends.get(e, [])])
    known = {0, *ends}
    own = {c["row"] for c in cells if c["rowspan"] == 1}
    thin = [
        r
        for r in range(n)
        if r not in own and {r, r + 1} <= known and y[r + 1] - y[r] < THIN_ROW
    ]
    groups = []
    for r in thin:
        if groups and groups[-1][-1] == r - 1:
            groups[-1].append(r)
        else:
            groups.append([r])
    drop = set()
    for g in groups:
        top, bottom = g[0], g[-1] + 1
        if y[bottom] - y[top] < THIN_ROW and not any(
            top <= c["row"] and c["row"] + c["rowspan"] <= bottom for c in cells
        ):
            drop.update(g)
    if not drop:
        return 0
    line = [
        e - sum(r < e for r in drop) for e in range(n + 1)
    ]  # 예전 선 번호 → 새 선 번호
    for c in cells:
        start, end = line[c["row"]], line[min(c["row"] + c["rowspan"], n)]
        c["row"], c["rowspan"] = start, end - start
    table["rows"] = n - len(drop)
    return len(drop)


def to_grid(table, repeat=True):
    """표를 2차원 목록으로 펼친다."""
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


def find_bars(table):
    """칸 배경색으로 그린 일정 막대를 찾아 요약 문장을 만든다."""
    if table["rows"] < 2 or table["cols"] < 3:
        return None
    text = to_grid(table)
    color = color_grid(table)
    text_colors = {
        color[r][k]
        for r in range(table["rows"])
        for k in range(table["cols"])
        if text[r][k]
    }
    bar = [
        (r, k)
        for r in range(table["rows"])
        for k in range(table["cols"])
        if not text[r][k]
        and color[r][k] not in WHITE
        and color[r][k] not in text_colors
    ]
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
        label = (
            " ".join(
                dict.fromkeys(t for k, t in enumerate(text[r]) if t and k < cols[0])
            )
            or f"{r + 1}행"
        )
        segs, start = [], cols[0]
        for a, b in zip(cols, cols[1:] + [None]):
            if b != a + 1:
                s, e = header.get(start, "?"), header.get(a, "?")
                segs.append(
                    s if s == e else f"{s} ~ {e}"
                )  # 반달 단위 표처럼 시작·끝 머리글이 같으면 한 번만
                start = b
        summary.append(f"{label}: {', '.join(segs)}")
    return {
        "cells": bar,
        "colors": sorted({color[r][k] for r, k in bar}),
        "summary": summary,
    }


def is_layout(rows, cols, texts):
    """[꾸미기용 표] 1칸짜리이거나 서로 다른 글이 2개 이하인 표. texts: 칸마다 글.
    classify_table과 olefile 추출(표 안의 표를 나누기 전에 꾸미기용 표부터 걷어 냄)이 함께 쓴다."""
    return rows * cols <= 1 or len({t.strip() for t in texts} - {""}) <= 2


FORM_LABELS = ("접수번호", "처리기간")


def is_form(texts):
    """[신청서 양식] FORM_LABELS로 시작하는 칸이 모두 있는 표. texts: 칸마다 글. 띄어쓰기는 무시한다.
    양식 아래쪽에 처리 절차 화살표(신청서 작성 → 접수 → …)가 붙어 있어도 도식이 아니라 일반 표로 둔다."""
    texts = [compact(t) for t in texts]
    return all(any(t.startswith(label) for t in texts) for label in FORM_LABELS)


def classify_table(table):
    """표를 layout·schedule·diagram·data로 분류해 (종류, 판단 정보)를 반환한다."""
    texts = [cell_text(c) for c in table["cells"]]
    distinct = set(texts) - {""}
    n = len(table["cells"])
    if is_layout(table["rows"], table["cols"], texts):
        return "layout", {"distinct_texts": len(distinct)}
    bars = find_bars(table)
    if bars:
        table["bars"] = bars
        return "schedule", {
            "bar_cells": len(bars["cells"]),
            "bar_colors": bars["colors"],
        }
    arrow_cells = sum(1 for t in texts if ARROWS.search(t))
    borderless = sum(
        1
        for c in table["cells"]
        if c.get("borders") is not None and not any(c["borders"])
    )
    empty = sum(1 for t in texts if not t)
    info = {
        "cells": n,
        "arrow_cells": arrow_cells,
        "borderless_ratio": round(borderless / n, 2),
        "empty_ratio": round(empty / n, 2),
    }
    if (
        n >= 4
        and not is_form(texts)
        and (
            arrow_cells >= 2 or (n >= 6 and borderless / n >= 0.3 and empty / n >= 0.4)
        )
    ):
        return "diagram", info
    return "data", info


def normalize_tables(blocks):
    """표의 얇은 행·빈 격자를 정리하고 분류한다. 꾸미기용 표는 글로 바꾼다.

    블록 목록을 제자리 변경하고 검수에 사용할 표 처리 건수를 반환한다.
    """
    kinds, dropped, thin = {}, 0, 0
    for i, block in enumerate(blocks):
        if block["type"] != "table":
            continue
        if block["cells"]:
            thin += merge_thin_rows(block)
            dropped += drop_empty_grid_lines(block)
        if block.get("_pdf_diagram_markdown"):
            block["kind"], block["kind_info"] = (
                "diagram",
                {"source": "pdf_line_detection"},
            )
        else:
            block["kind"], block["kind_info"] = classify_table(block)
        kinds[block["kind"]] = kinds.get(block["kind"], 0) + 1
        if block["kind"] == "layout":
            blocks[i] = {
                "type": "text",
                "text": table_plain_text(block).strip(),
                "from_table": block["id"],
                **{
                    k: block[k]
                    for k in ("page", "page_end", "side_start", "side_end")
                    if k in block
                },
            }
    return {
        "table_kinds": kinds,
        "dropped_grid_lines": dropped,
        "merged_thin_rows": thin,
    }


def table_plain_text(table):
    """병합셀 글자를 반복하지 않고 표를 행별 일반 텍스트로 반환한다."""
    return "\n".join(
        " ".join(text for text in row if text) for row in to_grid(table, repeat=False)
    )
