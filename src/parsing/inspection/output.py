"""실험·노트북에서 사용할 마크다운과 처리 통계를 생성·저장한다."""

import json
from pathlib import Path

from ..block_text_conversion import block_text, table_body_text
from ..postprocessing.pipeline import process_blocks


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
    """블록 목록을 마크다운 글 하나로 만든다. 목차(toc)는 빼고, 표 종류마다 모양을 다르게 한다."""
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
                body = (
                    f"[도식 {b['id']}]"
                    + (f" (구조 파일: {rel})" if rel else "")
                    + "\n"
                    + table_body_text(b)
                )
            else:
                body = table_body_text(b)
            parts.append("\n".join(head + [body]))
    return "\n\n".join(p for p in parts if p and p.strip())


def inspect_blocks(
    blocks, doc_id, out_dir=None, tool="", heading_fn=None, image_dir=None
):
    """추출 블록을 후처리하고 검수용 (마크다운, 요약)을 반환한다.

    out_dir가 있으면 검수 파일도 저장한다. 운영 파싱은 process_blocks를 직접 사용한다.
    """
    summary = {}
    process_blocks(
        blocks,
        doc_id,
        headings="rule",
        heading_fn=heading_fn or (lambda _: {}),
        image_dir=image_dir,
        summary=summary,
    )
    diagram_dir = Path(out_dir) / "diagrams" if out_dir else None
    markdown = render_markdown(blocks, diagram_dir, doc_id)
    summary.update(
        headings=sum(
            1
            for b in blocks
            if b["type"] == "text" and b.get("heading_level") and b["part"] == "body"
        ),
        images=markdown.count("[그림:"),
        nested_tables=sum(
            1 for b in blocks if b["type"] == "table" and b.get("parent")
        ),
    )
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{doc_id}.md").write_text(markdown, encoding="utf-8")
        (out / f"{doc_id}.json").write_text(
            json.dumps(
                {"tool": tool, "doc_id": doc_id, "summary": summary, "blocks": blocks},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return markdown, summary
