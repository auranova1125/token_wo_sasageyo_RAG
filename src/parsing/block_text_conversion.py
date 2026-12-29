"""추출 블록의 글자·표·일정표를 문자열로 변환한다."""

import re

from .postprocessing.table_processing import is_layout, table_plain_text, to_grid

IMG_MARK = re.compile(r"\[그림:[^\]]*\]")


def block_text(b):
    """텍스트·표 블록의 일반 글자를 반환한다. 이미지 블록은 빈 문자열이다."""
    if b["type"] == "text":
        return b["text"]
    if b["type"] == "table":
        return table_plain_text(b)
    return ""


def blocks_to_text(blocks, table_as="markdown"):
    """추출 블록을 일반 텍스트 또는 마크다운 표를 포함한 문자열로 반환한다."""
    parts = []
    for block in blocks:
        if block["type"] == "table" and table_as == "markdown":
            texts = [cell.get("text", "") for cell in block["cells"]]
            if not is_layout(block["rows"], block["cols"], texts):
                parts.append(table_markdown(block))
                continue
        parts.append(block_text(block))
    return "\n\n".join(part for part in parts if part.strip())


def esc(s):
    return s.replace("|", "\\|").replace("\n", " ")


def table_markdown(table):
    grid = to_grid(table)
    for r, k in (table.get("bars") or {}).get("cells", []):
        grid[r][k] = "■"
    if not grid or not grid[0]:
        return ""
    lines = [
        "| " + " | ".join(esc(v) for v in grid[0]) + " |",
        "|" + "---|" * len(grid[0]),
    ]
    lines += ["| " + " | ".join(esc(v) for v in row) + " |" for row in grid[1:]]
    return "\n".join(lines)


def table_body_text(b):
    """표 본문을 마크다운·일정 막대·도식 글자로 변환한다. 캡션은 제외한다."""
    if b["kind"] == "diagram":
        rows = [
            " | ".join(dict.fromkeys(t for t in row if t))
            for row in to_grid(b, repeat=False)
        ]
        body = "\n".join(r for r in rows if r)
    else:
        body = table_markdown(b)
        if b["kind"] == "schedule":
            body += "\n\n일정 막대 요약:\n" + "\n".join(
                "- " + s for s in b["bars"]["summary"]
            )
    return body


def convert_block_text(b):
    """블록의 content. 표는 마크다운, 도식은 줄마다 글자, 그림은 빈 문자열."""
    if b["type"] == "text":
        return b["text"]
    if b["type"] == "image":
        return ""
    if b.get("_pdf_diagram_markdown"):
        return b["_pdf_diagram_markdown"]
    body = table_body_text(b)
    return ((b.get("caption") or "") + "\n" + body).strip()
