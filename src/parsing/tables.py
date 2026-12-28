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


THIN_ROW = 500


def merge_thin_rows(table):
    """옆 칸끼리 가로선이 조금 어긋나서 생긴 가짜 줄을 없앤다. 돌려주는 값: 없앤 줄 수

    왜: 쪽을 넘는 표 등에서 옆 칸의 경계선이 0.004mm~1.7mm 어긋나 있으면, 한글 파일에는 그 틈이 별도의 줄로 저장된다.
        틈에는 위 항목 칸과 아래 항목 칸이 함께 걸치므로, 합친 칸을 줄마다 반복하면(to_grid) 두 항목이 섞인
        "8 | 품질 | … | COR-000(9번의 ID) | 11" 같은 줄이 생긴다 (F034 요구사항 총괄표).
    1. 줄의 위치: 칸 높이를 위에서부터 더한다. 같은 선에서 끝나는 칸들의 값이 다르면 가장 큰 값을 쓴다
       (줄 높이는 가장 높은 칸에 맞춰지고, 저장된 높이가 실제보다 작은 칸이 많다).
    2. 가짜 줄: 그 줄에만 있는 칸이 하나도 없고, 높이가 THIN_ROW보다 작은 줄. 위·아래 선을 하나로 합친다.
    3. 합치지 않는 경우: 높이를 알 수 없는 줄, 이어진 얇은 줄의 합이 THIN_ROW 이상(계단 모양 그림), 합치면 사라지는 칸이 있을 때.
    칸 높이("height")는 olefile만 준다. 없으면 아무것도 하지 않는다. 다 쓴 높이는 출력에 남지 않게 지운다."""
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
    """표를 네 종류로 나눈다. 어떤 근거로 나눴는지도 함께 돌려준다.

    - layout  (꾸미기용): 1칸짜리이거나 서로 다른 글이 2개 이하 (제목 상자 등) → 글로 바꾼다
    - schedule(일정표)  : find_bars()가 막대를 찾은 표 → 표 + ■ + 막대 요약 문장
    - diagram (도식)    : 표로 그린 그림 (조직도·흐름도·구성도) → 구조 파일로 따로 저장
        근거: 화살표가 든 칸 2개 이상, 또는 (칸 6개 이상 + 테두리가 안 보이는 칸 30% 이상 + 빈칸 40% 이상)
              (도식은 칸을 위치 잡기용으로 써서 테두리 없는 빈칸이 많다. 서식 표는 빈칸이 많아도 테두리가 있다)
        제외: 신청서 양식(is_form)은 절차 화살표가 있어도 일반 표
        한계: 글자 모양·테두리만 보는 추측 규칙이다. 테두리 없는 서명란·그림 모음 표를 도식으로,
              테두리를 다 그린 도식을 일반 표로 볼 수 있다 (10개 문서에서 확인됨).
    - data    (일반 표) : 나머지 → 마크다운 표
    """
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
