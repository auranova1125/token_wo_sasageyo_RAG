"""도식 표의 연결을 코드로 옮긴다 (기계적 변환, mech). API를 부르지 않는다.

HWP 도식은 표를 모눈종이처럼 쓴다: 상자 = 네 변 테두리가 있는 글자 칸, 연결선 = 빈 칸의 테두리 조각.
테두리 조각을 이어 곧은 선을 만들고, 상자·선·화살표 칸을 해석 없이 그래프로 옮긴 뒤 Mermaid로 쓴다.
선이 갈라지거나 만나는 곳은 점 노드 J1((" "))로 둔다.

mix(llm_diagrams.diagram_answer)는 mech_ok가 참일 때만 이 결과를 쓴다 (상자가 모두 이어지고 상자 밖 글자가 없을 때).
결과 확인: notebooks/diagram_check.ipynb / 버린 방식의 기록: notebooks/ai_diagram.ipynb (실행하지 않음).
"""

import re
from collections import defaultdict

from .tables import ARROWS

ARROW_CELL = re.compile(rf"(?:{ARROWS.pattern}|\s)+")  # 화살표 글자만 든 칸 (예: "→ ←")
RIGHT, LEFT, UP, DOWN, BOTH = (
    set("→▶►➡➔➜⇒⇨"),
    set("←◀◄⇐⇦"),
    set("↑▲"),
    set("↓▼"),
    set("↔⇔"),
)


def cell_rect(c):
    """칸의 격자 사각형. x = 열 경계(0..cols), y = 행 경계(0..rows). 출력: (x0, y0, x1, y1)"""
    return (
        c["col"],
        c["row"],
        c["col"] + c.get("colspan", 1),
        c["row"] + c.get("rowspan", 1),
    )


def find_boxes(cells):
    """네 변 테두리가 모두 있는 글자 칸 = 상자. 테두리 없는 글자(라벨·안내문·(YES) 등)는 상자가 아니다.
    위아래로 맞붙고 열이 겹치는 상자 칸은 한 상자 (이름 칸 + 설명 칸).
    출력: (상자 list [{id, text, parts, rect}], 화살표만 든 칸 list)"""
    filled = [c for c in cells if (c.get("text") or "").strip()]
    text = [
        c
        for c in filled
        if not ARROW_CELL.fullmatch(c["text"])
        and c.get("borders")
        and all(c["borders"])
    ]
    arrows = [c for c in filled if ARROW_CELL.fullmatch(c["text"])]
    parent = list(range(len(text)))
    find = lambda i: i if parent[i] == i else find(parent[i])
    for i, a in enumerate(text):
        for j, b in enumerate(text):
            ax0, _, ax1, ay1 = cell_rect(a)
            bx0, by0, bx1, _ = cell_rect(b)
            if ay1 == by0 and min(ax1, bx1) > max(
                ax0, bx0
            ):  # b가 a 바로 아래에 붙고 열이 겹침
                parent[find(j)] = find(i)
    groups = defaultdict(list)
    for i, c in enumerate(text):
        groups[find(i)].append(c)
    boxes = []
    for g in groups.values():
        g.sort(key=lambda c: (c["row"], c["col"]))
        rs = [cell_rect(c) for c in g]
        parts = [re.sub(r"\s+", " ", c["text"]).strip() for c in g]
        boxes.append(
            {
                "text": " / ".join(parts),
                "parts": parts,
                "rect": (
                    min(r[0] for r in rs),
                    min(r[1] for r in rs),
                    max(r[2] for r in rs),
                    max(r[3] for r in rs),
                ),
            }
        )
    boxes.sort(key=lambda b: (b["rect"][1], b["rect"][0]))
    for k, b in enumerate(boxes, 1):
        b["id"] = f"B{k}"
    return boxes, arrows


def border_segments(cells):
    """켜진 테두리 조각 (한 칸 길이). 경계 양쪽 칸 중 하나라도 켜져 있으면 선 있음 (한쪽에만 기록된 선 대응).
    출력: (가로 조각 {(y, x)}, 세로 조각 {(x, y)})"""
    H, V = set(), set()
    for c in cells:
        if not c.get("borders"):
            continue
        x0, y0, x1, y1 = cell_rect(c)
        left, right, top, bottom = c["borders"]
        if top:
            H.update((y0, x) for x in range(x0, x1))
        if bottom:
            H.update((y1, x) for x in range(x0, x1))
        if left:
            V.update((x0, y) for y in range(y0, y1))
        if right:
            V.update((x1, y) for y in range(y0, y1))
    return H, V


def drop_outlines(H, V, boxes):
    """상자 외곽선과 상자 안쪽 선은 연결선이 아니므로 뺀다. 출력: (가로 조각, 세로 조각)"""
    rects = [b["rect"] for b in boxes]
    on_h = lambda y, x: any(x0 <= x < x1 and y0 <= y <= y1 for x0, y0, x1, y1 in rects)
    on_v = lambda x, y: any(y0 <= y < y1 and x0 <= x <= x1 for x0, y0, x1, y1 in rects)
    return {s for s in H if not on_h(*s)}, {s for s in V if not on_v(*s)}


def straight_lines(H, V):
    """조각을 곧은 선 하나하나로 잇는다. 출력: [("가로", y, x 시작, x 끝) 또는 ("세로", x, y 시작, y 끝)]"""
    out = []
    for kind, segs in (("가로", H), ("세로", V)):
        for k in sorted({a for a, _ in segs}):
            run = sorted(b for a, b in segs if a == k)
            start = run[0]
            for prev, cur in zip(run, run[1:] + [None]):
                if cur != prev + 1:
                    out.append((kind, k, start, prev + 1))
                    start = cur
    return out


def line_ends(line):
    kind, k, a, b = line
    return [(a, k), (b, k)] if kind == "가로" else [(k, a), (k, b)]  # (x, y)


def touches(point, rect):
    """점이 상자 테두리 위에 있는가"""
    x, y = point
    x0, y0, x1, y1 = rect
    return (x0 <= x <= x1 and y in (y0, y1)) or (y0 <= y <= y1 and x in (x0, x1))


def lines_meet(l1, l2):
    """가로선과 세로선이 만나면 모양(교차 / T자 / 꺾임), 아니면 None"""
    if l1[0] == l2[0]:
        return None
    (_, y, hx0, hx1), (_, x, vy0, vy1) = (l1, l2) if l1[0] == "가로" else (l2, l1)
    if not (hx0 <= x <= hx1 and vy0 <= y <= vy1):
        return None
    h_end, v_end = x in (hx0, hx1), y in (vy0, vy1)
    return "꺾임" if h_end and v_end else "교차" if not (h_end or v_end) else "T자"


def trace_lines(cells):
    """칸 → 상자, 연결선(이름 L1…), 화살표 칸. 상자에 닿는지는 선의 양 끝으로만 본다.
    어디에도 안 닿는 선(장식선)은 버린다. 출력: dict {boxes, arrows, lines}"""
    boxes, arrows = find_boxes(cells)
    H, V = drop_outlines(*border_segments(cells), boxes)
    found = [
        {
            "line": l,
            "boxes": sorted(
                {b["id"] for p in line_ends(l) for b in boxes if touches(p, b["rect"])}
            ),
            "meets": [],
        }
        for l in straight_lines(H, V)
    ]
    for i, a in enumerate(found):
        for j, b in enumerate(found):
            if i < j and (shape := lines_meet(a["line"], b["line"])):
                a["meets"].append((j, shape))
                b["meets"].append((i, shape))
    keep = [
        i
        for i, f in enumerate(found)
        if f["boxes"] or any(found[j]["boxes"] for j, _ in f["meets"])
    ]
    names = {i: f"L{n}" for n, i in enumerate(keep, 1)}
    for i, f in enumerate(found):
        f["name"] = names.get(i)
        f["meets"] = [(names[j], s) for j, s in f["meets"] if j in names]
    return {"boxes": boxes, "arrows": arrows, "lines": [found[i] for i in keep]}


def arrow_neighbors(c, boxes):
    """화살표 칸의 왼·오(같은 높이), 위·아래(같은 폭)에서 가장 가까운 상자 id"""
    x0, y0, x1, y1 = cell_rect(c)
    rows_overlap = lambda r: min(r[3], y1) > max(r[1], y0)
    cols_overlap = lambda r: min(r[2], x1) > max(r[0], x0)
    pick_one = {
        "왼": (
            [b for b in boxes if b["rect"][2] <= x0 and rows_overlap(b["rect"])],
            lambda b: -b["rect"][2],
        ),
        "오": (
            [b for b in boxes if b["rect"][0] >= x1 and rows_overlap(b["rect"])],
            lambda b: b["rect"][0],
        ),
        "위": (
            [b for b in boxes if b["rect"][3] <= y0 and cols_overlap(b["rect"])],
            lambda b: -b["rect"][3],
        ),
        "아래": (
            [b for b in boxes if b["rect"][1] >= y1 and cols_overlap(b["rect"])],
            lambda b: b["rect"][1],
        ),
    }
    return {
        side: min(cands, key=key)["id"]
        for side, (cands, key) in pick_one.items()
        if cands
    }


def mech_graph(cells):
    """코드가 찾은 상자·선·화살표 칸을 해석 없이 그래프로 옮긴다.
    1) 선 하나 = 점 노드 하나. 상자에 닿으면 상자—점, 다른 선과 만나면 점—점으로 잇는다.
    2) 이웃이 둘뿐인 선은 그냥 전선이므로 빼고 두 이웃을 바로 잇는다. 이웃이 하나뿐인 선(끊긴 선)은 뺀다.
    3) 선은 방향을 모르므로 "---". 화살표 칸(→ ← ↓ 등)만 양옆(또는 위아래) 상자를 방향 있게 잇는다.
    출력: dict {nodes: {id: (글자 list, x, y, 점 여부)}, edges: [(앞, 뒤, "---"/"-->"/"<-->")]}"""
    t = trace_lines(cells)
    nodes = {
        b["id"]: (
            b["parts"],
            (b["rect"][0] + b["rect"][2]) / 2,
            (b["rect"][1] + b["rect"][3]) / 2,
            False,
        )
        for b in t["boxes"]
    }
    adj = defaultdict(set)
    for f in t["lines"]:
        kind, k, s, e = f["line"]
        nodes[f["name"]] = (
            [],
            (s + e) / 2 if kind == "가로" else k,
            k if kind == "가로" else (s + e) / 2,
            True,
        )
        for other in f["boxes"] + [m for m, _ in f["meets"]]:
            adj[f["name"]].add(other)
            adj[other].add(f["name"])
    changed = True
    while changed:  # 이웃이 둘 이하인 선 노드를 없앤다 (전선·끊긴 선)
        changed = False
        for n in [k for k in adj if nodes.get(k, (0, 0, 0, False))[3]]:
            if len(adj[n]) <= 2:
                nb = adj.pop(n)
                for x in nb:
                    adj[x].discard(n)
                if len(nb) == 2:
                    a, b = sorted(nb)
                    adj[a].add(b)
                    adj[b].add(a)
                del nodes[n]
                changed = True
                break
    order = list(nodes)
    edges = sorted(
        {tuple(sorted((a, b), key=order.index)) for a in adj for b in adj[a]},
        key=lambda e: (order.index(e[0]), order.index(e[1])),
    )
    edges = [(a, b, "---") for a, b in edges]
    for c in t["arrows"]:
        ch, nb = set(c["text"]), arrow_neighbors(c, t["boxes"])
        r, l, u, d = bool(ch & RIGHT), bool(ch & LEFT), bool(ch & UP), bool(ch & DOWN)
        a, b, fwd, back = (
            (nb.get("왼"), nb.get("오"), r, l)
            if (r or l or ch & BOTH)
            else (nb.get("위"), nb.get("아래"), d, u)
        )
        if a and b:
            edges.append(
                (a, b, "<-->")
                if (fwd and back) or ch & BOTH
                else (a, b, "-->")
                if fwd
                else (b, a, "-->")
            )
    used = {n for e in edges for n in e[:2]}
    dots = {n for n, v in nodes.items() if v[3]}
    names = {n: f"J{k}" for k, n in enumerate(sorted(dots, key=order.index), 1)}
    nodes = {names.get(n, n): v for n, v in nodes.items() if not v[3] or n in used}
    edges = [(names.get(a, a), names.get(b, b), s) for a, b, s in edges]
    return {"nodes": nodes, "edges": edges}


def mech_mermaid(g):
    """mech_graph → Mermaid 글. 상자 글자는 칸마다 <br>로 잇고, 점 노드는 J1((" "))처럼 글자 없는 동그라미.
    출력: str ("" = 이을 것 없음)"""
    if not g["edges"]:
        return ""
    out = ["flowchart TD"]
    for n, (parts, _, _, dot) in g["nodes"].items():
        out.append(
            f'  {n}((" "))'
            if dot
            else f'  {n}["' + "<br>".join(p.replace('"', "'") for p in parts) + '"]'
        )
    out += [f"  {a} {s} {b}" for a, b, s in g["edges"]]
    return "\n".join(out)


def mech_ok(cells, g=None):
    """기계적 변환을 믿을 만한가: 이을 것이 있고, 상자가 모두 한 덩어리로 이어지고, 상자 밖 글자가 없다.
    끊긴 상자 = 연결이 칸 테두리가 아닌 도형으로 그려짐. 상자 밖 글자 = (YES)·(NO) 같은 라벨이라 mech로 옮기면 빠진다.
    입력: cells, g mech_graph 결과(없으면 새로 만듦) / 출력: (bool, 이유 str)"""
    g = g or mech_graph(cells)
    if not g["edges"]:
        return False, "이을 선·화살표 칸이 없음"
    boxes = [n for n, v in g["nodes"].items() if not v[3]]
    parent = {n: n for n in g["nodes"]}
    find = lambda n: n if parent[n] == n else find(parent[n])
    for a, b, _ in g["edges"]:
        parent[find(a)] = find(b)
    groups = {find(n) for n in boxes}
    if len(groups) > 1:
        return False, f"상자가 {len(groups)}덩어리로 끊김"
    rects = [b["rect"] for b in find_boxes(cells)[0]]
    inside = lambda r: any(
        x0 <= r[0] and r[2] <= x1 and y0 <= r[1] and r[3] <= y1
        for x0, y0, x1, y1 in rects
    )
    left = [
        " ".join(c["text"].split())
        for c in cells
        if (c.get("text") or "").strip()
        and not ARROW_CELL.fullmatch(c["text"])
        and not inside(cell_rect(c))
    ]
    if left:
        return False, f"상자 밖 글자 {len(left)}개 (예: {left[0][:15]})"
    return True, f"상자 {len(boxes)}개가 모두 이어짐, 상자 밖 글자 없음"
