"""PDF를 공통 블록 목록(글·표·그림)으로 읽는다 (블록 형식: common_rules.py 참고).

PDF에는 표·문단 정보가 없고 글자와 선의 위치만 있어서, 다음을 직접 한다.
  머리말·꼬리말 빼기 → 선으로 표 찾기 → 줄을 문단으로 잇기 → 쪽을 넘는 표·문단 잇기
쪽 번호(page, page_end)는 인쇄된 번호가 아니라 PDF 파일의 실제 쪽(1부터)이다.
표지·목차 분리와 표 종류 구분은 HWP와 같이 common_rules.finalize()가 맡는다.
"""
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pymupdf

from .common_rules import attachment_match, title_key, toc_core, toc_headings, toc_shape
from .olefile_extract import detect_headings
from .pdf_image_exclusions import load_exclusions, exclusion_reason
from .pdf_image_masks import combine_pdf_image_mask, composite_png_on_white


def pdf_lines(page):
    """한 쪽의 글자를 줄 단위로 읽는다: [{"box": Rect, "text": 글자}] (가로로 떨어진 조각은 따로 둔다)."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            text = "".join(s["text"] for s in l["spans"])
            if text.strip():
                out.append({"box": pymupdf.Rect(l["bbox"]), "text": text})
    return out


def find_repeated(pages, tables=None, min_pages=3, band=0.12):
    """머리말·꼬리말 찾기: 쪽 위·아래 12% 안에서 같은 글이 같은 높이에 3쪽 이상 나오면 장식으로 본다.
    - 숫자·기호뿐인 글(5/19)은 숫자가 달라도 같은 글로 본다. "- 18 -" 모양의 쪽 번호는 한 번만 나와도 뺀다.
    - "[붙임 1]"과 "[붙임 2]"는 다른 글이므로 빼지 않는다.
    - 본문까지 이어지는 표 안의 글(쪽 맨 위에 온 "요구사항번호" 등)은 여러 번 나와도 빼지 않는다.
    pages: [(줄 목록, 쪽 높이)], tables: 쪽마다 [(표 영역, 표)]. 돌려주는 값: 쪽마다 줄마다 True(장식)/False."""
    def key(line, height, boxes):
        y0, y1 = line["box"].y0, line["box"].y1
        if y1 > height * band and y0 < height * (1 - band):
            return None
        if any(center(line["box"]) in b and b.y1 > height * band and b.y0 < height * (1 - band) for b in boxes):
            return None
        text = line["text"].strip()
        if not re.search(r"[^\W\d_]", text):
            text = re.sub(r"\d+", "#", text)
        return ("쪽 번호", 0) if re.fullmatch(r"-\s*#\s*-", text) else (text, round(y0 / 3))
    boxes = [[b for b, _ in t] for t in tables] if tables else [[] for _ in pages]
    keys = [[key(l, height, bs) for l in lines] for (lines, height), bs in zip(pages, boxes)]
    count = Counter(k for ks in keys for k in set(ks) if k)
    return [[k is not None and (count[k] >= min_pages or k[0] == "쪽 번호") for k in ks] for ks in keys]


def join_rows(lines):
    """같은 높이에 있는 글 조각을 왼쪽부터 이어 한 줄로 만든다."""
    rows = []
    for l in sorted(lines, key=lambda l: (l["box"].y0 + l["box"].y1) / 2):
        mid = (l["box"].y0 + l["box"].y1) / 2
        if rows and abs(mid - rows[-1]["mid"]) < 0.4 * l["box"].height:
            rows[-1]["parts"].append(l)
        else:
            rows.append({"mid": mid, "parts": [l]})
    out = []
    for r in rows:
        parts = sorted(r["parts"], key=lambda l: l["box"].x0)
        box, text = pymupdf.Rect(parts[0]["box"]), parts[0]["text"]
        for p in parts[1:]:
            text += (" " if p["box"].x0 - box.x1 > 2 and not text.endswith(" ") else "") + p["text"]
            box |= p["box"]
        out.append({"box": box, "text": text.replace("□√", "☑")})        # 네모와 체크가 따로 찍힌 것을 한 글자로
    return out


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
    for rect, c in fills:                                   # 나중에 칠한 색이 위에 보인다
        if center(box) in rect:
            color = c
    return color


def center(box):
    return (box.tl + box.br) / 2


def cell_text(box, text, lines):
    """칸의 글자. 칸 너비 때문에 줄이 바뀐 곳은 이어 붙이고(업/무 → 업무), 나머지 줄바꿈은 남긴다.
    줄 단위로 모은 글자가 PyMuPDF가 읽은 칸 글자와 다르면 PyMuPDF 것을 그대로 쓴다."""
    out, full = "", False
    for row in join_rows([l for l in lines if center(l["box"]) in box]):
        cut = full and re.search(r"[가-힣]$", out) and re.match(r"[가-힣]", row["text"])   # 한글 낱말 중간에서 끊긴 줄
        out += ("" if cut or not out else "\n") + row["text"]
        full = row["box"].x1 >= box.x1 - 14 and len(row["text"].strip()) >= 4            # 오른쪽 끝까지 찬 줄
    same = sorted(re.sub(r"\s", "", out)) == sorted(re.sub(r"\s", "", text or ""))
    return re.sub(r" *\n *", "\n", out if same else text or "").strip()


SPACER_ROW = 8      # pt. 이보다 낮고 모든 칸이 빈 줄은 간격을 띄우는 장식이다 (글자가 들어갈 수 없는 높이)


def drop_spacer_rows(cells, ys):
    """장식용 빈 줄을 칸 목록에서 뺀다. 돌려주는 값: 남은 줄 수.
    남겨 두면 빈 줄이 표마다 끼고, 첫 줄이 비어 같은 양식의 표가 다시 시작하는 곳도 알아볼 수 없다 (F007: 약 300줄)."""
    drop = set()
    for r in range(len(ys) - 1):
        row = [c for c in cells if c["row"] == r]
        if row and ys[r + 1] - ys[r] < SPACER_ROW and all(not c["text"] and c["rowspan"] == 1 for c in row):
            drop.add(r)
    cells[:] = [c for c in cells if c["row"] not in drop]
    for c in cells:
        c["rowspan"] -= sum(c["row"] <= r < c["row"] + c["rowspan"] for r in drop)
        c["row"] -= sum(r < c["row"] for r in drop)
    return len(ys) - 1 - len(drop)


def convert_table(table, fills, lines, *, include_cell_bboxes=False):
    """PyMuPDF가 찾은 표를 공통 블록 형식으로 바꾼다. 합친 칸은 칸 테두리가 덮는 줄·열 수로 계산한다."""
    boxes = [(pymupdf.Rect(box), text) for row, texts in zip(table.rows, table.extract())
             for box, text in zip(row.cells, texts) if box]
    xs = merge_edges(v for b, _ in boxes for v in (b.x0, b.x1))
    ys = merge_edges(v for b, _ in boxes for v in (b.y0, b.y1))
    cells = []
    for b, text in boxes:
        r, c = grid_index(ys, b.y0), grid_index(xs, b.x0)
        cell = {"row": r, "col": c, "rowspan": max(1, grid_index(ys, b.y1) - r),
                "colspan": max(1, grid_index(xs, b.x1) - c), "text": cell_text(b, text, lines),
                "bg": fill_color(fills, b), "borders": None}
        if include_cell_bboxes:
            cell["_bbox"] = tuple(b)
        cells.append(cell)
    rows = drop_spacer_rows(cells, ys)
    return {"type": "table", "id": None, "parent": None, "rows": rows, "cols": len(xs) - 1,
            "caption": "", "cells": cells, "has_children": False, "xs": xs, "boxes": [b for b, _ in boxes]}


def group_cells(cells):
    """모서리가 맞닿은 칸끼리 묶는다 (한 묶음 = 표 하나)."""
    groups = []
    for cell in cells:
        corners = {(round(x), round(y)) for x in (cell[0], cell[2]) for y in (cell[1], cell[3])}
        touching = [g for g in groups if g["corners"] & corners]
        groups = [g for g in groups if g not in touching]
        groups.append({"cells": [cell] + [c for g in touching for c in g["cells"]],
                       "corners": corners.union(*(g["corners"] for g in touching))})
    return [g["cells"] for g in groups]


def page_tables(page, lines, *, include_cell_bboxes=False):
    """한 쪽의 표를 찾는다: [(표 영역, 표)]
    - 쪽을 거의 다 덮는 칸(너비 85%, 높이 70% 초과)이 있는 것은 쪽 테두리로 보고 뺀다. 그 테두리와 함께 묶여 빠진 작은 칸은 다시 묶는다."""
    drawings = page.get_drawings()
    if len(drawings) < 4:                                       # 선이 거의 없는 쪽은 표가 없다 (표 찾기가 느려서 건너뜀)
        return []
    fills = [(d["rect"], "#%02X%02X%02X" % tuple(round(v * 255) for v in d["fill"])) for d in drawings if d.get("fill")]
    finder = page.find_tables(use_layout=False)    # 선만 보고 찾는다. 기본값은 AI 모델이 표를 걸러 내 느리고 진짜 표도 놓친다

    def is_frame(cell):
        box = pymupdf.Rect(cell)
        return box.width > 0.85 * page.rect.width and box.height > 0.7 * page.rect.height

    found = [t for t in finder.tables if not any(is_frame(c) for c in t.cells)]
    small = [c for c in finder.cells if not is_frame(c)
             and not any(center(pymupdf.Rect(c)) in pymupdf.Rect(t.bbox) for t in found)]
    found += [pymupdf.table.Table(page, group) for group in group_cells(small) if len(group) > 1]
    out = []
    for t in found:
        box = pymupdf.Rect(t.bbox)
        if any(center(l["box"]) in box for l in lines):
            out.append((box, convert_table(t, fills, lines, include_cell_bboxes=include_cell_bboxes)))
    return out


# 새 문단의 시작으로 볼 글머리: 기호, 1. / 1.1 / 1) / (1), 가. / 가), 제1장, <적용범위>, ①
NEW_ITEM = re.compile(r"^\s*([-–•●○◦▪■□☐☑☒▶※*ㅇ]|\d{1,2}(\.\d{1,2})+\.?\s|\(?\d{1,2}[.)]\s*\D|\(?[가-하][.)]\s"
                      r"|제\s*\d+\s*[장절조]|[<【(]|주\d\)|[①-⑳])")
CAPTION = re.compile(r"^\s*[<\[]?\s*표\s*\d+[.\]>:]?\s*\S")     # "표 3. 운전 대상 장치 목록"


def split_columns(page, lines, tables):
    """가로 쪽 중앙을 가로지르는 본문·표·이미지·벡터가 없으면 좌우로 나눈다.

    한쪽이 비어 있어도 분리한다. 이미지와 벡터는 원본 배치를 검사하며,
    벡터는 실제 선이 아니라 경로 전체의 bbox를 사용하므로 보수적인 판정이다.
    """
    rect = page.rect
    if rect.width <= rect.height:
        return [rect]
    middle = (rect.x0 + rect.x1) / 2
    boxes = [line["box"] for line in lines] + [box for box, _ in tables]
    boxes += [pymupdf.Rect(info["bbox"]) for info in page.get_image_info(xrefs=True)]
    boxes += [pymupdf.Rect(drawing["rect"]) for drawing in page.get_drawings()]
    if any(box.x0 < middle < box.x1 for box in boxes):
        return [rect]
    return [pymupdf.Rect(rect.x0, rect.y0, middle, rect.y1),
            pymupdf.Rect(middle, rect.y0, rect.x1, rect.y1)]


def continues(prev, row, right):
    """row가 앞 줄에서 이어지는 줄인가: 앞 줄이 오른쪽 끝까지 찼고, 새 문단 모양(들여쓰기·글머리)이 아니어야 한다."""
    word_cut = prev["open"] and re.match(r"다\.\s", row["text"])      # "한" / "다. 계약자는": 가나다 번호가 아니라 잘린 낱말
    return (prev["x1"] >= right - 20 and (word_cut or not NEW_ITEM.match(row["text"]))
            and not attachment_match(row["text"])
            and not row["text"].startswith(" ") and row["box"].x0 <= prev["x0"] + 25)


def same_table(a, b):
    """쪽 끝의 표 a와 다음 쪽 첫머리의 표 b가 한 표인가: 양 끝이 같고, 한쪽의 세로선이 모두 다른 쪽에도 있으면 이어진 표로 본다.
    쪽마다 보이는 줄이 달라 열 개수는 다를 수 있다 (앞쪽에는 2칸짜리 줄만, 뒤쪽에는 3칸짜리 줄이 있는 표)."""
    few, many = sorted((a["xs"], b["xs"]), key=len)
    if len(few) < 3 and len(few) != len(many):                   # 한 칸짜리 상자는 어느 표에나 들어맞으므로 뺀다
        return False
    many = [x - many[0] for x in many]
    few = [x - few[0] for x in few]
    return abs(few[-1] - many[-1]) <= 5 and len({grid_index(many, x) for x in few}) == len(few) \
        and all(abs(many[grid_index(many, x)] - x) <= 5 for x in few)


def fit_columns(table, xs):
    """표의 열 번호를 세로선이 더 많은 xs 기준으로 다시 매긴다."""
    move = [grid_index([x - xs[0] for x in xs], x - table["xs"][0]) for x in table["xs"]]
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
    starts = [r for r in range(1, table["rows"]) if labels and (first.get(r), first.get(r + 1)) == labels
              and not any(c["row"] < r < c["row"] + c["rowspan"] for c in table["cells"])]
    out = []
    for top, bottom in zip([0, *starts], [*starts, table["rows"]]):
        cells = [{**c, "row": c["row"] - top} for c in table["cells"] if top <= c["row"] < bottom]
        out.append({**table, "rows": bottom - top, "cells": cells})
    return out


def repeated_header(a, b):
    """b의 첫머리가 a의 머리글을 다시 적은 것이면 그 줄 수를, 아니면 0을 돌려준다 (두 줄짜리 머리글도 본다)."""
    n = max((c["rowspan"] for c in b["cells"] if c["row"] == 0), default=0)

    def top(t):
        return [squeeze(c["text"]) for c in sorted(t["cells"], key=lambda c: (c["row"], c["col"])) if c["row"] < n]
    whole = all(c["row"] + c["rowspan"] <= n for c in b["cells"] if c["row"] < n)
    return n if whole and any(top(b)) and top(a) == top(b) else 0


def new_form(a, b):
    """b가 a와 같은 양식의 "다음 표"인가: 첫 칸 이름이 a와 같은데, 둘째 줄 이름까지 같거나(처음부터 다시 시작) 첫 줄 내용이 다르다.
    예: a가 "요구사항번호 | SFR-001", b가 "요구사항번호 | SFR-002" → 다른 요구사항이므로 잇지 않는다."""
    def first(t):
        return next((squeeze(c["text"]) for c in t["cells"] if c["row"] == c["col"] == 0), "")
    if not first(b) or first(a) != first(b):
        return False
    return (form_labels(a) is not None and form_labels(a) == form_labels(b)) or not repeated_header(a, b)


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
        above = next((x for x in a["cells"] if x["col"] == c["col"] and x["colspan"] == c["colspan"]
                      and x["row"] + x["rowspan"] == a["rows"]), None)
        if above and not c["text"] and (leading or c["rowspan"] > 1):
            grown.append((above, c))
    for above, c in grown:
        above["rowspan"] += c["rowspan"]
        if "_sources" in c:
            above.setdefault("_sources", []).extend(c["_sources"])
    shift = a["rows"] - skip
    cut = [c for _, c in grown]
    a["cells"] += [{**c, "row": c["row"] + shift} for c in b["cells"] if c["row"] >= skip and not any(c is x for x in cut)]
    a["rows"] += b["rows"] - skip
    a["page_end"] = page


def _previous_table_through_cell_images(blocks, all_images):
    """직전 표의 셀 이미지들만 표 뒤에 있으면 그 표를 이어붙이기 후보로 돌려준다.

    이미지 xref가 같은 페이지에 여러 번 등장하거나 셀 위치가 모호하면 연결하지 않는다.
    실제 이미지 블록은 유지하며 기본 파싱 경로의 동작은 바꾸지 않는다.
    """
    if not blocks or blocks[-1].get("type") != "image":
        return blocks[-1] if blocks else None
    i = len(blocks) - 1
    while i >= 0 and blocks[i].get("type") == "image":
        i -= 1
    if i < 0 or blocks[i].get("type") != "table":
        return blocks[-1]
    table = blocks[i]
    for image in blocks[i + 1:]:
        page_no = image.get("page")
        match = re.search(r"_([0-9]+)\.[A-Za-z0-9]+$", image.get("file") or "")
        if not match or not isinstance(page_no, int) or not 1 <= page_no <= len(all_images):
            return blocks[-1]
        placements = [x for x in all_images[page_no - 1] if x["xref"] == int(match.group(1))]
        if len(placements) != 1:
            return blocks[-1]
        image_box = pymupdf.Rect(placements[0]["bbox"])
        belongs = False
        for cell in table.get("cells", []):
            for source in cell.get("_sources", []):
                if source.get("page") != page_no or source.get("side") != image.get("side_start"):
                    continue
                overlap = image_box & pymupdf.Rect(source["bbox"])
                if not overlap.is_empty and overlap.get_area() > 0:
                    belongs = True
                    break
            if belongs:
                break
        if not belongs:
            return blocks[-1]
    return table


def extract_pdf(path, image_dir, doc_id, *, trace=None, capture_cell_sources=False):
    """PDF를 읽는 순서대로 공통 블록 목록(글·표·그림)으로 바꾼다.

    page / page_end는 1부터 시작하는 물리 페이지이며, side_start / side_end는
    해당 페이지의 읽기 면(전체·왼쪽·오른쪽)이다. 인쇄 쪽번호는 여기서 추정하지 않는다.
    capture_cell_sources=True는 표 셀에 페이지·면별 원본 bbox를 추가한다.
    """
    image_dir = Path(image_dir)
    image_dir.mkdir(parents=True, exist_ok=True)
    blocks, last = [], None                                  # last: 이어 붙일 수 있는 바로 앞 글 블록의 줄 정보
    with pymupdf.open(path) as pdf:
        pages = [(pdf_lines(p), p.rect.height) for p in pdf]
        all_tables = [page_tables(p, lines, include_cell_bboxes=True) if capture_cell_sources
                      else page_tables(p, lines) for p, (lines, _) in zip(pdf, pages)]
        repeated = find_repeated(pages, all_tables)
        exclusions = load_exclusions(path, doc_id, pdf)
        # 원래 get_image_info의 배치 번호를 보존해야 제외 목록과 정확히 맞는다.
        images = [[{**item, "_placement": index} for index, item in enumerate(p.get_image_info(xrefs=True), 1)
                   if item["xref"]] for p in pdf]
        def image_key(i):
            return i["xref"], tuple(round(v / 3) for v in i["bbox"])
        image_count = Counter(image_key(i) for infos in images for i in infos)

        for page, (lines, _), rep, tables, infos in zip(pdf, pages, repeated, all_tables, images):
            no = page.number + 1
            listed = {i["_placement"]: exclusion_reason(exclusions, no, i["_placement"], i) for i in infos}
            # 머리말로만 된 표는 버리고, 표의 칸에 들어가지 않은 줄은 글로 남긴다
            tables = [(box, t) for box, t in tables
                      if not all(r for l, r in zip(lines, rep) if center(l["box"]) in box)]
            body = [l for l, r in zip(lines, rep)
                    if not r and not any(center(l["box"]) in c for _, t in tables for c in t["boxes"])]
            items = []                                            # (종류, 내용, 단의 첫 항목인가, 단의 오른쪽 끝, 읽기 면)
            columns = split_columns(page, body, tables)
            if trace is not None:
                trace[no] = {
                    "areas": [tuple(rect) for rect in columns],
                    "lines": [{"bbox": tuple(line["box"]), "excluded": bool(flag)}
                              for line, flag in zip(lines, rep)],
                    "images": [{"xref": info["xref"], "bbox": tuple(info["bbox"]), "placement": info["_placement"],
                                "excluded": image_count[image_key(info)] >= 3 or bool(listed[info["_placement"]]),
                                "excluded_repeated": image_count[image_key(info)] >= 3,
                                "excluded_by_rule": bool(listed[info["_placement"]]),
                                "exclusion_reason": listed[info["_placement"]]} for info in infos],
                }
            for column_index, column in enumerate(columns):
                side = "전체" if len(columns) == 1 else ("왼쪽" if column_index == 0 else "오른쪽")
                rows = join_rows([l for l in body if center(l["box"]) in column])
                right = max((r["box"].x1 for r in rows), default=0)
                part = [(r["box"].y0, "text", r, tuple(r["box"])) for r in rows]
                part += [(box.y0, "table", t, tuple(box)) for box, t in tables if center(box) in column]
                part += [(i["bbox"][1], "image", i, tuple(i["bbox"])) for i in infos
                         if image_count[image_key(i)] < 3 and center(pymupdf.Rect(i["bbox"])) in column]   # 반복 로고는 뺀다
                if capture_cell_sources:
                    for _, kind, table, _ in part:
                        if kind != "table":
                            continue
                        for cell in table["cells"]:
                            cell["_sources"] = [{"page": no, "side": side, "bbox": cell.pop("_bbox")}]
                items += [(kind, item, k == 0, right, side, bbox)
                          for k, (_, kind, item, bbox) in enumerate(sorted(part, key=lambda x: x[0]))]
            for kind, item, first, right, side, bbox in items:
                location = {"page": no, "side": side, "bbox": bbox, "source": kind}
                if kind == "text":
                    if last and continues(last, item, last["right"]):
                        blocks[-1]["text"] += item["text"]        # 줄 끝에 빈칸이 있으면 띄고, 없으면 낱말 중간이라 붙인다
                        blocks[-1]["page_end"] = no
                        blocks[-1]["side_end"] = side
                        blocks[-1]["_locations"].append(location)
                    else:
                        blocks.append({"type": "text", "text": item["text"], "page": no, "page_end": no,
                                       "side_start": side, "side_end": side, "_locations": [location]})
                    last = {"x0": item["box"].x0, "x1": item["box"].x1, "right": right,
                            "open": bool(re.search(r"[가-힣]$", item["text"]))}
                    continue
                last = None
                if kind == "image":
                    if listed[item["_placement"]]:
                        # 원래 이미지 블록이 문단·표 사이 경계였던 효과는 유지한다.
                        blocks.append({"type": "_excluded_image"})
                        continue
                    xref = item["xref"]
                    try:
                        mask_kind, mask_value = pdf.xref_get_key(xref, "SMask")
                        explicit_kind, explicit_value = pdf.xref_get_key(xref, "Mask")
                        if mask_kind == "xref" or explicit_kind == "xref":
                            data = composite_png_on_white(combine_pdf_image_mask(pdf, xref)["png"])
                            ext = "png"
                        elif ((mask_kind == "null" or (mask_kind == "name" and mask_value == "/None"))
                              and (explicit_kind == "null" or (explicit_kind == "name" and explicit_value == "/None"))):
                            raw = pdf.extract_image(xref)
                            data, ext = raw["image"], raw["ext"]
                        else:
                            raise ValueError(f"지원하지 않는 마스크 값: SMask={mask_kind} {mask_value}, Mask={explicit_kind} {explicit_value}")
                    except Exception as error:
                        raise RuntimeError(
                            f"PDF 이미지 추출 실패: 문서 {doc_id}, 물리 페이지 {no}, "
                            f"배치 {item['_placement']}, xref {xref}: {error}"
                        ) from error
                    name = f"{doc_id}_p{no:03d}_{xref}.{ext}"
                    (image_dir / name).write_bytes(data)
                    blocks.append({"type": "image", "name": name, "file": name, "page": no, "page_end": no,
                                   "side_start": side, "side_end": side, "_locations": [location]})
                    continue
                prev = blocks[-1] if blocks else None
                if capture_cell_sources:
                    prev = _previous_table_through_cell_images(blocks, images)
                joined = first and prev and prev["type"] == "table" and prev["page_end"] >= no - 1 and same_table(prev, item)
                if joined:
                    xs = max(prev["xs"], item["xs"], key=len)
                    fit_columns(prev, xs)
                    fit_columns(item, xs)
                item, *rest = split_forms(item, (form_labels(prev) if joined else None) or form_labels(item))
                rest = [{**t, "page": no, "page_end": no, "side_start": side, "side_end": side, "_locations": [dict(location)]} for t in rest]
                if joined and not new_form(prev, item):
                    append_table(prev, item, no)
                    prev["_locations"].append(location)
                    prev["side_end"] = side
                    blocks += rest
                    continue
                caption_locations = []
                if prev and prev["type"] == "text" and CAPTION.match(prev["text"]) and len(prev["text"]) <= 60:
                    caption_block = blocks.pop()
                    item["caption"] = caption_block["text"].strip()
                    caption_locations = caption_block["_locations"]
                blocks += [{**item, "page": no, "page_end": no, "side_start": side, "side_end": side, "_locations": caption_locations + [location]}, *rest]
    # 처리 순서용 임시 경계는 사용자에게 전달하지 않는다.
    blocks = [b for b in blocks if b["type"] != "_excluded_image"]
    n = 0
    for b in blocks:
        if b["type"] == "text":
            b["text"] = re.sub(r"[ \t]{2,}", lambda m: "\t" if "\t" in m.group() else "  ", b["text"]).strip()
        elif b["type"] == "table":
            n += 1
            b["id"] = str(n)
            b.pop("xs")
            b.pop("boxes")
    return blocks


def attachment_levels(blocks, starts):
    """붙임 문서 안의 제목 단계를 붙임 제목 아래로 맞춘다: 붙임 제목 > 제1장·[붙임 1] > 그 밖의 번호 제목.
    붙임 문서는 자기만의 번호(1.1, 2.1 …)를 새로 시작하므로, 본문의 3.1과 같은 단계로 두면 안 된다."""
    level = blocks[starts[0]]["heading_level"]
    for b in blocks[starts[0] + 1:]:
        if b in [blocks[s] for s in starts] or b["type"] != "text" or b["part"] != "body":
            continue
        if b.get("heading_from") == "attachment":
            b["heading_level"] = level + 1
        elif b.get("heading_level"):
            b["heading_level"] = level + 1 if re.match(r"제\s*\d+\s*장", b["text"]) else level + 2


def pdf_headings(blocks):
    """목차 + 번호 규칙으로 제목을 정한 뒤, 붙임 제목의 위치를 바로잡는다.
    "8.1 품질보증요구조건 / 8.2 사업관리요구조건"처럼 제목만 나란히 적고 실제 내용은 뒤에 따로 붙인 경우,
    뒤에서 같은 제목이 다시 나오는 곳을 진짜 제목으로 삼는다."""
    info = toc_headings(blocks, detect_headings, match_notes_and_attachments=False)
    i = 0
    while i < len(blocks):
        run = [i]
        while run[-1] + 1 < len(blocks) and blocks[i].get("heading_level") \
                and blocks[run[-1] + 1].get("heading_level") == blocks[i]["heading_level"]:
            run.append(run[-1] + 1)
        again, pos = [], run[-1] + 1
        for k in run if len(run) > 1 else []:
            hit = next((j for j in range(pos, len(blocks)) if blocks[j]["type"] == "text"
                        and title_key(blocks[j]["text"]) == toc_core(blocks[k]["text"])), None)
            if hit is None:
                break
            again.append(hit)
            pos = hit + 1
        if len(run) > 1 and len(again) == len(run):
            for k, j in zip(run, again):
                blocks[j].update(heading_level=blocks[k].pop("heading_level"), heading_from=blocks[k].pop("heading_from"),
                                 heading_text=blocks[k]["text"])
            attachment_levels(blocks, again)
        i = run[-1] + 1
    return info


def pdf_headings_with_bookmarks(blocks, bookmarks):
    """기존 목차·번호 결과에 PDF 책갈피를 연결하고 본문 제목의 계층을 조정한다.

    책갈피 제목과 본문 제목의 비교 결과가 대상 페이지에서 하나로 확정되는 경우에만
    책갈피를 적용한다. 나머지는 기존 목차·번호 판별을 유지하고 검토 목록에 남긴다.
    """
    info = pdf_headings(blocks)
    matches = []
    review = []
    used = set()

    def comparison_key(text):
        # 문자 표현과 번호 모양은 비교에서만 정리하고 원본 제목은 그대로 둔다.
        text = unicodedata.normalize("NFKC", text or "").strip()
        text = re.sub(r"^[IVXLCDM]{1,7}(?:\s*[.)]\s*|\s+)(?=[가-힣])", "", text)
        return toc_core(text) or title_key(text)

    for entry in bookmarks or []:
        if len(entry) < 3:
            review.append({"title": "", "page": None, "reason": "책갈피 정보 부족"})
            continue
        level, title, page = entry[:3]
        if not isinstance(title, str) or not title.strip():
            review.append({"title": title or "", "page": page, "reason": "책갈피 제목 없음"})
            continue
        if not isinstance(level, int) or level < 1 or not isinstance(page, int) or page < 1:
            review.append({"title": title, "page": page, "reason": "단계 또는 페이지 확인 불가"})
            continue

        key = comparison_key(title)
        if not key:
            review.append({"title": title, "page": page, "reason": "비교할 제목 없음"})
            continue
        candidates = []
        for index, block in enumerate(blocks):
            if block.get("type") != "text" or block.get("part") != "body":
                continue
            start = block.get("page")
            end = block.get("page_end") or start
            text = block.get("text", "").strip()
            if start is None or not start <= page <= end or not text or len(text) > 80:
                continue
            if comparison_key(text) == key:
                candidates.append(index)

        if len(candidates) != 1 or candidates[0] in used:
            review.append({"title": title, "page": page, "reason": f"본문 후보 {len(candidates)}개 또는 중복"})
            continue

        index = candidates[0]
        used.add(index)
        matches.append((index, level, title, page))

    if not matches:
        info.update(bookmark_total=len(bookmarks or []), bookmark_matched=0, bookmark_review=review)
        return info

    matches.sort(key=lambda item: item[0])
    # PDF의 책갈피에는 파일명·표지 같은 상위 컨테이너가 있을 수 있다.
    base_level = min(level for _, level, _, _ in matches)
    anchors = {index: (level - base_level + 1, title, page) for index, level, title, page in matches}
    active_level = None
    child_shapes = []

    for index, block in enumerate(blocks):
        if index in anchors:
            active_level, _, _ = anchors[index]
            block["heading_level"] = active_level
            block["heading_text"] = block["text"].strip()
            block["heading_from"] = "bookmark"
            child_shapes = []
            continue

        if active_level is None or block.get("type") != "text" or block.get("part") != "body":
            continue
        if not block.get("heading_level"):
            continue

        # 책갈피로 찾은 상위 제목 아래에서 기존 목차·번호 제목을 보완한다.
        shape = toc_shape(block.get("text", "").strip())[0]
        if shape == "없음":
            continue
        if shape not in child_shapes:
            child_shapes.append(shape)
        block["heading_level"] = active_level + child_shapes.index(shape) + 1
        # 최종 경로의 제목은 실제 본문에서 추출한 표현을 사용한다.
        block["heading_text"] = block["text"].strip()

    info.update(bookmark_total=len(bookmarks or []), bookmark_matched=len(matches), bookmark_review=review)
    return info
