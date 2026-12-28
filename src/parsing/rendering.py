"""추출 블록을 마크다운 또는 검수용 도식 파일로 표현한다."""

import json
from pathlib import Path

from .sections import block_text
from .tables import is_layout, to_grid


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


def save_diagram(table, path):
    """[도식] 표로 그린 그림을 칸 위치·합침·색·테두리까지 그대로 JSON 파일로 저장한다.
    글자만 이어 붙이면 칸의 배치(어느 상자가 어느 상자 아래인지)가 사라지므로, 원본 구조를 파일로 남겨
    나중에 LLM에 구조째 넘기거나 다시 그릴 수 있게 한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    keep = {
        k: table[k]
        for k in ("id", "parent", "rows", "cols", "caption", "cells", "kind_info")
        if k in table
    }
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
            parts.append(
                ("#" * lv + " " + b["text"].strip())
                if lv and b.get("part") == "body"
                else b["text"]
            )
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
                rows = [
                    " | ".join(dict.fromkeys(t for t in row if t))
                    for row in to_grid(b, repeat=False)
                ]
                body = (
                    f"[도식 {b['id']}]"
                    + (f" (구조 파일: {rel})" if rel else "")
                    + "\n"
                    + "\n".join(r for r in rows if r)
                )
            else:
                body = table_markdown(b)
                if kind == "schedule":
                    body += "\n\n일정 막대 요약:\n" + "\n".join(
                        "- " + s for s in b["bars"]["summary"]
                    )
            parts.append("\n".join(head + [body]))
    return "\n\n".join(p for p in parts if p and p.strip())
