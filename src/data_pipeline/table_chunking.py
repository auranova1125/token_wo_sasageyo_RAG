"""긴 일반 표의 헤더·병합 셀과 원본 행 위치를 보존한다."""

import re

from src.parsing.block_text_conversion import esc, table_markdown
from src.parsing.postprocessing.table_processing import to_grid

MAX_CHARS = 3000


def _table_rows(block):
    """파서의 셀 격자를 재사용하고 가로 병합 범위 안에서만 반복 문구를 제거한다."""
    attrs = block["attributes"]
    markdown = table_markdown(attrs)
    if not block["content"].endswith(markdown):
        raise ValueError(f"격자와 원문 불일치: {block['block_id']}")
    prefix = block["content"][: -len(markdown)].rstrip()
    grid = to_grid(attrs)
    for cell in attrs["cells"]:
        for row in range(cell["row"], min(cell["row"] + cell["rowspan"], len(grid))):
            for col in range(
                cell["col"] + 1, min(cell["col"] + cell["colspan"], attrs["cols"])
            ):
                grid[row][col] = ""
    rows = ["| " + " | ".join(map(esc, values)) + " |" for values in grid]
    divider = "|" + "---|" * attrs["cols"]
    return prefix, rows, divider


def _boundaries(attrs, rows):
    """분할 가능한 경계와 요구사항별 경계를 구한다. 행 번호는 0부터 시작한다."""
    blocked = set()
    for cell in attrs["cells"]:
        blocked.update(range(cell["row"] + 1, cell["row"] + cell["rowspan"]))
    safe = set(range(1, len(rows) + 1)) - blocked
    safe.add(len(rows))
    starts = [
        i
        for i, row in enumerate(rows)
        if re.search(r"요구사항\s*(?:고유\s*)?번호", row)
    ]
    if len(starts) < 2:
        return safe, set(), starts
    ends = set()
    for index in starts[1:]:
        if "요구사항 분류" in rows[index - 1]:
            index -= 1
        ends.add(index)
    return safe, ends | {len(rows)}, starts


def split_table(block, limit=MAX_CHARS):
    """최대 길이에 맞춰 헤더를 포함한 검색용 텍스트와 원본 행 범위를 반환한다."""
    prefix, rows, divider = _table_rows(block)
    safe, groups, starts = _boundaries(block["attributes"], rows)
    # 첫 행 자체가 요구사항의 데이터이면 후속 청크에 복사하지 않는다.
    first_is_data = bool(
        starts
        and starts[0] <= 2
        and re.search(r"요구사항\s*(?:분류|번호|고유번호|명칭)", rows[0])
    )
    has_header = (
        not first_is_data and bool(rows[0].strip("| ")) and len(rows[0]) <= limit // 3
    )
    header = [rows[0], divider] if has_header else []
    title = [prefix] if prefix else []
    # 하나의 요구사항이 여러 청크에 걸치면 후속 청크에도 번호와 명칭을 남긴다.
    identity = (
        [
            row
            for row in rows[:5]
            if re.search(r"요구사항\s*(?:고유\s*)?(?:번호|명칭|명)", row)
        ]
        if first_is_data and len(starts) == 1
        else []
    )
    if len("\n".join(title + header + identity)) >= limit - 1:
        raise ValueError(f"머리글이 너무 깁니다: {block['block_id']}")
    parts = []
    start = 1 if has_header else 0
    while start < len(rows):
        lead = title + header
        if identity and start > starts[0]:
            lead += identity
        room = limit - len("\n".join(lead)) - bool(lead)
        end = start
        size = 0
        while end < len(rows) and size + len(rows[end]) + (end > start) <= room:
            size += len(rows[end]) + (end > start)
            end += 1
        if end == start:
            # 원본 셀 하나가 한도를 넘을 때만 내용 중간을 자른다.
            row = rows[start]
            offset = 0
            while offset < len(row):
                stop = min(offset + room, len(row))
                if stop < len(row):
                    cut = row.rfind(" ", offset + room // 2, stop)
                    if cut > offset:
                        stop = cut + 1
                text = "\n".join([*lead, row[offset:stop]])
                parts.append((start, start + 1, offset, stop, text))
                offset = stop
            start += 1
            continue
        possible = set(range(start + 1, end + 1))
        stop = max(possible & groups & safe or possible & safe or possible)
        text = "\n".join([*lead, *rows[start:stop]])
        parts.append((start, stop, 0, None, text))
        start = stop
    if not parts or any(len(part[-1]) > limit for part in parts):
        raise ValueError(f"표 길이 검증 실패: {block['block_id']}")
    # 원본 행을 순서대로 한 번씩 복원해 누락과 중복을 검사한다.
    recovered = []
    for first, end, offset, stop, text in parts:
        count = len(title + header)
        if identity and first > starts[0]:
            count += len(identity)
        body = text.split("\n", count)[-1]
        if offset:
            recovered[-1] += body
        else:
            recovered.extend(body.split("\n"))
    if recovered != rows[int(has_header) :]:
        raise ValueError(f"행 누락 또는 중복: {block['block_id']}")
    return parts, has_header, safe, groups


def table_segments(block, limit):
    """긴 표의 검색용 텍스트와 해당 부분의 셀 범위를 반환한다."""
    parts, header, _, _ = split_table(block, limit)
    attrs = block["attributes"]
    for seq, (first, end, offset, stop, text) in enumerate(parts):
        # 검색 시에는 해당 구간의 셀 좌표만 제공한다. 원문은 원본 JSON에 남는다.
        selected = [
            {k: cell[k] for k in ("row", "col", "rowspan", "colspan")}
            for cell in attrs["cells"]
            if (header and cell["row"] == 0)
            or (cell["row"] < end and cell["row"] + cell["rowspan"] > first)
        ]
        info = {k: v for k, v in attrs.items() if k != "cells"}
        info.update(
            cells=selected,
            row_start=first,
            row_end=end - 1,
            header_repeated=bool(header and seq),
            row_offset=offset,
        )
        if stop is not None:
            info["row_end_offset"] = stop
        yield text, info
