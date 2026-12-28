"""olefile 표의 중첩 구조와 꾸미기용 표를 읽기 순서의 블록으로 바꾼다."""

from ..postprocessing.table_processing import is_layout


class RichTable:
    """표 하나 (서식 보존판). 칸마다 위치·합침·글자에 더해 배경색과 테두리를 보관하고,
    표 안의 표는 칸에 섞지 않고 children으로 따로 둔다."""

    def __init__(self, level):
        self.level = level
        self.rows = self.cols = 0
        self.cells = []
        self.caption = []
        self.in_caption = False
        self.children = []

    def add_text(self, text):
        if self.in_caption:
            self.caption.append(text)
        elif self.cells:
            self.cells[-1]["parts"].append(text)


def number_tables(table, tid, parent, out):
    """[표 안의 표 분리] 바깥 표를 먼저, 그 안의 표를 바로 뒤에 따로 블록으로 꺼낸다.
    바깥 칸에는 안쪽 표 자리에 [표 12-1] 표시만 남긴다 (예전: 안쪽 표 글자를 " / "로 칸에 이어 붙였음).
    번호: 본문의 n번째 표 = "n", 그 안의 k번째 표 = "n-k", 더 안쪽 = "n-k-j" (원본에서의 자리, name_tables가 붙임)."""
    cells = []
    for c in table.cells:
        parts = [
            f"[표 {table.children[p[1]].tid}]" if isinstance(p, tuple) else p
            for p in c["parts"]
        ]
        cells.append(
            {k: v for k, v in c.items() if k != "parts"}
            | {"text": " ".join(p for p in parts if p)}
        )
    out.append(
        {
            "type": "table",
            "id": tid,
            "parent": parent,
            "rows": table.rows,
            "cols": table.cols,
            "caption": " ".join(p for p in table.caption if p),
            "cells": cells,
            "has_children": bool(table.children),
        }
    )
    for child in table.children:
        number_tables(child, child.tid, tid, out)


def name_tables(table, tid):
    """원본 자리대로 표 번호를 붙인다 (꾸미기용 표를 걷어 내도 남은 표의 번호가 바뀌지 않게, 걷기 전에 붙인다)."""
    table.tid = tid
    for k, child in enumerate(table.children, 1):
        name_tables(child, f"{tid}-{k}")


def rich_is_layout(table):
    """꾸미기용 표인가 (공통 규칙 is_layout과 같은 기준). 안쪽 표 자리는 "[표 k]"라는 글 하나로 센다
    (number_tables가 칸에 남기는 자리 표시와 같게 센다)."""
    texts = [
        " ".join(f"[표 {p[1]}]" if isinstance(p, tuple) else p for p in c["parts"] if p)
        for c in table.cells
    ]
    return is_layout(table.rows, table.cols, texts)


def layout_parts(table):
    """[꾸미기용 표 → 글] 예전 2단계(finalize)가 꾸미기용 표를 글로 바꾸던 방식(block_text) 그대로 글을 잇는다:"""
    out, lines, line, row = [], [], [], None

    def flush():
        text = "\n".join(lines + [" ".join(line)]).strip()
        if text:
            out.append(text)
        lines.clear()
        line.clear()

    caption = " ".join(p for p in table.caption if p).strip()
    if caption:
        lines.append(caption)
    for c in sorted(table.cells, key=lambda c: (c["row"], c["col"])):
        if row is not None and c["row"] != row and line:
            lines.append(" ".join(line))
            line.clear()
        row = c["row"]
        for p in c["parts"]:
            if isinstance(p, tuple):
                flush()
                out.append(p)
            elif p.strip():
                line.append(p.strip())
    flush()
    return out


def dissolve_layout(table):
    """[① 꾸미기용 표 먼저 걷기] 표 안의 표를 나누기 전에, 안쪽의 꾸미기용 표를 부모 칸의 글로 바꾼다 (안쪽부터).
    꾸미기용 표 안에 있던 진짜 표는 부모 표의 안쪽 표로 올라온다 (번호는 원본 자리 그대로)."""
    kids = []
    for c in table.cells:
        parts = []
        for p in c["parts"]:
            if not isinstance(p, tuple):
                parts.append(p)
                continue
            child = table.children[p[1]]
            dissolve_layout(child)
            if not rich_is_layout(child):
                kids.append(child)
                parts.append(("NESTED", len(kids) - 1))
                continue
            for q in layout_parts(child):
                if isinstance(q, tuple):
                    kids.append(child.children[q[1]])
                    q = ("NESTED", len(kids) - 1)
                parts.append(q)
        c["parts"] = parts
    table.children = kids


def number_top_table(table, tid, out):
    """본문 바로 아래의 표를 블록으로 꺼낸다. 순서: ① 꾸미기용 표 걷기 → ② 표 안의 표 나누기."""
    name_tables(table, tid)
    dissolve_layout(table)
    if not rich_is_layout(table):
        return number_tables(table, tid, None, out)
    for part in layout_parts(table):
        if isinstance(part, tuple):  # 안쪽 표 자리: 그 표를 바로 여기에 꺼낸다
            child = table.children[part[1]]
            number_tables(child, child.tid, None, out)
        else:
            out.append({"type": "text", "text": part, "from_table": tid})
