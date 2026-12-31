"""출처 탭에서 표와 일정표, 셀 기반 도식의 원래 구조를 표시한다."""

import re
from dataclasses import dataclass
from html import escape

from src.common.schemas import ParsedBlock


@dataclass
class SourceGrid:
    """파싱된 셀과 인용된 행 범위. 긴 표는 머리글과 인용 행만 표시한다."""

    block: ParsedBlock
    row_start: int = 0
    row_end: int | None = None
    include_header: bool = True


def _cell_color(color: str | None) -> str:
    """저장된 RGB 색상만 사용하고 짙은 배경에는 밝은 글자를 쓴다."""
    if not color or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        return ""
    red, green, blue = bytes.fromhex(color[1:])
    brightness = 0.299 * red + 0.587 * green + 0.114 * blue
    ink = "#fff" if brightness < 140 else "#17211b"
    return f"background-color:{color};color:{ink};"


def _bar(
    row: int,
    col: int,
    colspan: int,
    bars: set[tuple[int, int]],
    periods: dict[int, str],
) -> str:
    """붙어 있는 기간 칸을 하나의 막대처럼 이어 그린다."""
    left = "start" if (row, col - 1) not in bars else ""
    right = "end" if (row, col + colspan) not in bars else ""
    start = periods.get(col, "수행 기간")
    end = periods.get(col + colspan - 1, start)
    label = escape(start if start == end else f"{start} ~ {end}")
    return f'<span class="period {left} {right}" role="img" aria-label="{label}" title="{label}"></span>'


def render_grid(grid: SourceGrid) -> str:
    """병합은 원본 셀 좌표를 따르고 인용 범위에 걸치는 병합은 범위 안으로 자른다."""
    block = grid.block
    attrs = block["attributes"]
    cells = attrs["cells"]
    rows, cols = attrs["rows"], attrs["cols"]
    start = grid.row_start
    end = grid.row_end if grid.row_end is not None else rows - 1
    bars = {tuple(pair) for pair in attrs.get("bars", {}).get("cells", [])}
    header_rows = min((row for row, _ in bars), default=int(grid.include_header))
    first_period = min((col for _, col in bars), default=cols)
    periods = {}
    for cell in cells:
        if cell["row"] < header_rows and cell.get("text"):
            for col in range(cell["col"], cell["col"] + cell["colspan"]):
                periods[col] = cell["text"]

    # 병합 셀이 덮는 칸에는 별도 td를 만들지 않는다. PDF 도식의 빈 칸은 여백으로 둔다.
    occupied = set()
    by_row = {}
    for cell in cells:
        row, col = cell["row"], cell["col"]
        is_header = row < header_rows
        if not is_header and row + cell["rowspan"] <= start:
            continue
        if row > end:
            continue
        first = row if is_header else max(row, start)
        last = min(row + cell["rowspan"] - 1, end)
        if is_header and start:
            last = min(last, header_rows - 1)
        colspan = min(cell["colspan"], cols - col)
        if not (0 <= col < cols and 0 <= first <= last):
            continue
        for r in range(first, last + 1):
            for c in range(col, col + colspan):
                occupied.add((r, c))
        by_row[first, col] = (cell, last - first + 1, colspan)

    parts = [f'<table class="source-grid {block["type"]}">']
    caption = attrs.get("caption", "")
    if start or end < rows - 1:
        caption = f"{caption}\n인용 구간 · {start + 1}~{end + 1}행".strip()
    if caption:
        parts.append(f"<caption>{escape(caption)}</caption>")
    if bars:
        parts.append(
            f'<colgroup><col span="{first_period}" class="task-col">'
            f'<col span="{cols - first_period}" class="period-col"></colgroup>'
        )
    elif 2 <= cols <= 3:
        parts.append(
            f'<colgroup><col span="{cols - 1}"><col class="value-col"></colgroup>'
        )
    if header_rows:
        parts.append("<thead>")
    else:
        parts.append("<tbody>")
    for row in range(end + 1):
        if row < start and row >= header_rows:
            continue
        if header_rows and row == max(header_rows, start):
            parts.append("</thead><tbody>")
        parts.append("<tr>")
        for col in range(cols):
            if (row, col) not in by_row:
                if (row, col) not in occupied:
                    parts.append("<td></td>")
                continue
            cell, rowspan, colspan = by_row[row, col]
            text = escape(cell.get("text", ""))
            style = _cell_color(cell.get("bg"))
            tag = "th" if row < header_rows else "td"
            classes = []
            if bars and col >= first_period:
                classes.append("time-cell")
            if (row, col) in bars:
                classes.append("bar-cell")
                style = ""
                text = _bar(row, col, colspan, bars, periods)
            if block["type"] == "diagram" and not text:
                classes.append("gap")
            if cell.get("bg") and cell.get("text"):
                classes.append("label-cell")
            if col == 0 and bars:
                classes.append("task")
            parts.append(
                f'<{tag} class="{" ".join(classes)}" rowspan="{rowspan}" colspan="{colspan}" '
                f'style="{style}">{text}</{tag}>'
            )
        parts.append("</tr>")
    parts.append("</tbody></table>" if end >= header_rows else "</thead></table>")
    return "".join(parts)
