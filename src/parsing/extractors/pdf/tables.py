"""PDF 표 영역과 셀을 추출하고 페이지 사이에 이어진 표를 연결한다."""

import re

import pymupdf

from .layout import center, join_rows


def grid_index(edges, value):
    return min(range(len(edges)), key=lambda i: abs(edges[i] - value))


def merge_edges(values, tol=3):
    """3pt 안쪽으로 붙은 선은 같은 선으로 본다."""
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def fill_color(fills, box):
    """칸 가운데를 덮는 색칠 사각형의 색 (#RRGGBB). 없으면 None."""
    color = None
    for rect, c in fills:  # 나중에 칠한 색이 위에 보인다
        if center(box) in rect:
            color = c
    return color


def cell_text(box, text, lines):
    """칸의 글자. 칸 너비 때문에 줄이 바뀐 곳은 이어 붙이고(업/무 → 업무), 나머지 줄바꿈은 남긴다.
    줄 단위로 모은 글자가 PyMuPDF가 읽은 칸 글자와 다르면 PyMuPDF 것을 그대로 쓴다."""
    out, full = "", False
    for row in join_rows([l for l in lines if center(l["box"]) in box]):
        cut = (
            full and re.search(r"[가-힣]$", out) and re.match(r"[가-힣]", row["text"])
        )  # 한글 낱말 중간에서 끊긴 줄
        out += ("" if cut or not out else "\n") + row["text"]
        full = (
            row["box"].x1 >= box.x1 - 14 and len(row["text"].strip()) >= 4
        )  # 오른쪽 끝까지 찬 줄
    same = sorted(re.sub(r"\s", "", out)) == sorted(re.sub(r"\s", "", text or ""))
    return re.sub(r" *\n *", "\n", out if same else text or "").strip()


SPACER_ROW = 8


def drop_spacer_rows(cells, ys):
    """장식용 빈 줄을 칸 목록에서 뺀다. 돌려주는 값: 남은 줄 수.
    남겨 두면 빈 줄이 표마다 끼고, 첫 줄이 비어 같은 양식의 표가 다시 시작하는 곳도 알아볼 수 없다 (F007: 약 300줄)."""
    drop = set()
    for r in range(len(ys) - 1):
        row = [c for c in cells if c["row"] == r]
        if (
            row
            and ys[r + 1] - ys[r] < SPACER_ROW
            and all(not c["text"] and c["rowspan"] == 1 for c in row)
        ):
            drop.add(r)
    cells[:] = [c for c in cells if c["row"] not in drop]
    for c in cells:
        c["rowspan"] -= sum(c["row"] <= r < c["row"] + c["rowspan"] for r in drop)
        c["row"] -= sum(r < c["row"] for r in drop)
    return len(ys) - 1 - len(drop)


def convert_table(table, fills, lines, *, include_cell_bboxes=False):
    """PyMuPDF가 찾은 표를 공통 블록 형식으로 바꾼다. 합친 칸은 칸 테두리가 덮는 줄·열 수로 계산한다."""
    boxes = [
        (pymupdf.Rect(box), text)
        for row, texts in zip(table.rows, table.extract())
        for box, text in zip(row.cells, texts)
        if box
    ]
    xs = merge_edges(v for b, _ in boxes for v in (b.x0, b.x1))
    ys = merge_edges(v for b, _ in boxes for v in (b.y0, b.y1))
    cells = []
    for b, text in boxes:
        r, c = grid_index(ys, b.y0), grid_index(xs, b.x0)
        cell = {
            "row": r,
            "col": c,
            "rowspan": max(1, grid_index(ys, b.y1) - r),
            "colspan": max(1, grid_index(xs, b.x1) - c),
            "text": cell_text(b, text, lines),
            "bg": fill_color(fills, b),
            "borders": None,
        }
        if include_cell_bboxes:
            cell["_bbox"] = tuple(b)
        cells.append(cell)
    rows = drop_spacer_rows(cells, ys)
    return {
        "type": "table",
        "id": None,
        "parent": None,
        "rows": rows,
        "cols": len(xs) - 1,
        "caption": "",
        "cells": cells,
        "has_children": False,
        "xs": xs,
        "boxes": [b for b, _ in boxes],
    }


def group_cells(cells):
    """모서리가 맞닿은 칸끼리 묶는다 (한 묶음 = 표 하나)."""
    groups = []
    for cell in cells:
        corners = {
            (round(x), round(y)) for x in (cell[0], cell[2]) for y in (cell[1], cell[3])
        }
        touching = [g for g in groups if g["corners"] & corners]
        groups = [g for g in groups if g not in touching]
        groups.append(
            {
                "cells": [cell] + [c for g in touching for c in g["cells"]],
                "corners": corners.union(*(g["corners"] for g in touching)),
            }
        )
    return [g["cells"] for g in groups]


def page_tables(page, lines, *, include_cell_bboxes=False):
    """한 쪽의 표를 찾는다: [(표 영역, 표)]
    - 쪽을 거의 다 덮는 칸(너비 85%, 높이 70% 초과)이 있는 것은 쪽 테두리로 보고 뺀다. 그 테두리와 함께 묶여 빠진 작은 칸은 다시 묶는다."""
    drawings = page.get_drawings()
    if len(drawings) < 4:  # 선이 거의 없는 쪽은 표가 없다 (표 찾기가 느려서 건너뜀)
        return []
    fills = [
        (d["rect"], "#" + "".join(f"{round(v * 255):02X}" for v in d["fill"]))
        for d in drawings
        if d.get("fill")
    ]
    finder = page.find_tables(
        use_layout=False
    )  # 선만 보고 찾는다. 기본값은 AI 모델이 표를 걸러 내 느리고 진짜 표도 놓친다

    def is_frame(cell):
        box = pymupdf.Rect(cell)
        return (
            box.width > 0.85 * page.rect.width and box.height > 0.7 * page.rect.height
        )

    found = [t for t in finder.tables if not any(is_frame(c) for c in t.cells)]
    small = [
        c
        for c in finder.cells
        if not is_frame(c)
        and not any(center(pymupdf.Rect(c)) in pymupdf.Rect(t.bbox) for t in found)
    ]
    found += [
        pymupdf.table.Table(page, group)
        for group in group_cells(small)
        if len(group) > 1
    ]
    out = []
    for t in found:
        box = pymupdf.Rect(t.bbox)
        if any(center(l["box"]) in box for l in lines):
            out.append(
                (
                    box,
                    convert_table(
                        t, fills, lines, include_cell_bboxes=include_cell_bboxes
                    ),
                )
            )
    return out


def same_table(a, b):
    """쪽 끝의 표 a와 다음 쪽 첫머리의 표 b가 한 표인가: 양 끝이 같고, 한쪽의 세로선이 모두 다른 쪽에도 있으면 이어진 표로 본다.
    쪽마다 보이는 줄이 달라 열 개수는 다를 수 있다 (앞쪽에는 2칸짜리 줄만, 뒤쪽에는 3칸짜리 줄이 있는 표)."""
    few, many = sorted((a["xs"], b["xs"]), key=len)
    if len(few) < 3 and len(few) != len(
        many
    ):  # 한 칸짜리 상자는 어느 표에나 들어맞으므로 뺀다
        return False
    many = [x - many[0] for x in many]
    few = [x - few[0] for x in few]
    return (
        abs(few[-1] - many[-1]) <= 5
        and len({grid_index(many, x) for x in few}) == len(few)
        and all(abs(many[grid_index(many, x)] - x) <= 5 for x in few)
    )


def fit_columns(table, xs):
    """표의 열 번호를 세로선이 더 많은 xs 기준으로 다시 매긴다."""
    move = [
        grid_index([x - xs[0] for x in xs], x - table["xs"][0]) for x in table["xs"]
    ]
    for c in table["cells"]:
        start, end = move[c["col"]], move[c["col"] + c["colspan"]]
        c["col"], c["colspan"] = start, end - start
    table["xs"], table["cols"] = xs, len(xs) - 1


def squeeze(text):
    return re.sub(r"\s", "", text)


def form_labels(table):
    """첫 두 줄의 첫 칸 글자 (예: "요구사항번호", "요구사항명"). 둘 다 있고 서로 다를 때만 돌려주고, 아니면 None."""
    first = {c["row"]: squeeze(c["text"]) for c in table["cells"] if c["col"] == 0}
    labels = (first.get(0), first.get(1))
    return labels if all(labels) and labels[0] != labels[1] else None


def split_forms(table, labels):
    """같은 양식의 표가 틈 없이 이어져 하나로 읽힌 것을 나눈다: 첫 두 줄의 이름(labels)이 다시 나오는 줄부터 새 표다."""
    first = {c["row"]: squeeze(c["text"]) for c in table["cells"] if c["col"] == 0}
    starts = [
        r
        for r in range(1, table["rows"])
        if labels
        and (first.get(r), first.get(r + 1)) == labels
        and not any(c["row"] < r < c["row"] + c["rowspan"] for c in table["cells"])
    ]
    out = []
    for top, bottom in zip([0, *starts], [*starts, table["rows"]]):
        cells = [
            {**c, "row": c["row"] - top}
            for c in table["cells"]
            if top <= c["row"] < bottom
        ]
        out.append({**table, "rows": bottom - top, "cells": cells})
    return out


def repeated_header(a, b):
    """b의 첫머리가 a의 머리글을 다시 적은 것이면 그 줄 수를, 아니면 0을 돌려준다 (두 줄짜리 머리글도 본다)."""
    n = max((c["rowspan"] for c in b["cells"] if c["row"] == 0), default=0)

    def top(t):
        return [
            squeeze(c["text"])
            for c in sorted(t["cells"], key=lambda c: (c["row"], c["col"]))
            if c["row"] < n
        ]

    whole = all(c["row"] + c["rowspan"] <= n for c in b["cells"] if c["row"] < n)
    return n if whole and any(top(b)) and top(a) == top(b) else 0


def new_form(a, b):
    """b가 a와 같은 양식의 "다음 표"인가: 첫 칸 이름이 a와 같은데, 둘째 줄 이름까지 같거나(처음부터 다시 시작) 첫 줄 내용이 다르다.
    예: a가 "요구사항번호 | SFR-001", b가 "요구사항번호 | SFR-002" → 다른 요구사항이므로 잇지 않는다."""

    def first(t):
        return next(
            (squeeze(c["text"]) for c in t["cells"] if c["row"] == c["col"] == 0), ""
        )

    if not first(b) or first(a) != first(b):
        return False
    return (
        form_labels(a) is not None and form_labels(a) == form_labels(b)
    ) or not repeated_header(a, b)


def append_table(a, b, page):
    """표 b를 a 아래에 붙인다. 다시 나온 머리글 줄은 버리고, 쪽 때문에 잘린 칸은 위 칸을 늘려 이름이 비지 않게 한다.
    - 잘린 칸: 이어진 첫 줄에서 왼쪽부터 빈 칸("요구사항 상세설명 | 세부내용"이 앞쪽에만 적힘)과, 여러 줄을 합친 빈 칸.
      그 밖의 빈 칸은 원래 비어 있는 값일 수 있어 그대로 둔다.
    - 첫 줄이 모두 비었으면 앞 줄의 아래쪽 여백만 넘어온 것이므로 버린다."""
    skip = repeated_header(a, b)
    first = sorted((c for c in b["cells"] if c["row"] == skip), key=lambda c: c["col"])
    if skip < b["rows"] and all(not c["text"] and c["rowspan"] == 1 for c in first):
        skip, first = skip + 1, []
    grown, leading = [], True
    for c in first:
        leading = leading and not c["text"]
        above = next(
            (
                x
                for x in a["cells"]
                if x["col"] == c["col"]
                and x["colspan"] == c["colspan"]
                and x["row"] + x["rowspan"] == a["rows"]
            ),
            None,
        )
        if above and not c["text"] and (leading or c["rowspan"] > 1):
            grown.append((above, c))
    for above, c in grown:
        above["rowspan"] += c["rowspan"]
        if "_sources" in c:
            above.setdefault("_sources", []).extend(c["_sources"])
    shift = a["rows"] - skip
    cut = [c for _, c in grown]
    a["cells"] += [
        {**c, "row": c["row"] + shift}
        for c in b["cells"]
        if c["row"] >= skip and not any(c is x for x in cut)
    ]
    a["rows"] += b["rows"] - skip
    a["page_end"] = page
