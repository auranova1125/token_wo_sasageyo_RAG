"""형식별 추출 결과에 공통 후처리를 정해진 순서로 적용한다."""

import json
from pathlib import Path

from .images import dedup_images
from .rendering import render_markdown
from .sections import add_heading_path, block_text, split_cover_toc
from .tables import classify_table, drop_empty_grid_lines, merge_thin_rows


def finalize(blocks, doc_id, out_dir=None, tool="", heading_fn=None, image_dir=None):
    """두 도구가 만든 블록 목록에 공통 정리를 순서대로 적용하고 결과를 저장한다.
    보이지 않는 얇은 줄 합치기 → 쓸모없는 행·열 지우기 → 표 종류 구분 → 꾸미기용 표는 글로 → 표지·목차 분리 → (도구별) 제목 판단 → 제목 경로
    → 중복 그림 지우기 → 마크다운.
    heading_fn: 블록 목록을 받아 제목에 "heading_level"을 붙이는 함수. 지금은 두 도구 모두 toc_headings(목차 + 번호 모양 규칙)를 넘긴다
                (2026-12-18. 넘기지 않으면 도구가 붙여 온 제목을 그대로 씀).
    image_dir: 이 문서의 그림 파일이 저장된 폴더 (olefile: out/images, kordoc: out/raw/images/{doc_id}).
               주면 내용이 같은 그림 파일을 하나만 남긴다 (dedup_images)."""
    kinds, dropped, thin = {}, 0, 0
    for i, b in enumerate(blocks):
        if b["type"] == "table":
            if b["cells"]:
                thin += merge_thin_rows(b)
                dropped += drop_empty_grid_lines(b)
            b["kind"], b["kind_info"] = classify_table(b)
            kinds[b["kind"]] = kinds.get(b["kind"], 0) + 1
            if (
                b["kind"] == "layout"
            ):  # 제목 상자 등: 글 블록으로 바꿔 제목 판단 대상에 넣는다
                blocks[i] = {
                    "type": "text",
                    "text": block_text(b).strip(),
                    "from_table": b["id"],
                    **{k: b[k] for k in ("page", "page_end") if k in b},
                }
    blocks[:] = [b for b in blocks if b["type"] != "text" or b["text"].strip()]
    parts = split_cover_toc(blocks)
    if heading_fn:
        parts.update(heading_fn(blocks) or {})
    add_heading_path(blocks)
    dup = dedup_images(blocks, image_dir)
    diagram_dir = Path(out_dir) / "diagrams" if out_dir else None
    md = render_markdown(blocks, diagram_dir, doc_id)
    summary = {
        "table_kinds": kinds,
        "dropped_grid_lines": dropped,
        "merged_thin_rows": thin,
        **parts,
        **dup,
        "headings": sum(
            1
            for b in blocks
            if b["type"] == "text" and b.get("heading_level") and b["part"] == "body"
        ),
        "images": md.count("[그림:"),  # 본문·표 칸 안의 그림 자리 모두
        "nested_tables": sum(
            1 for b in blocks if b["type"] == "table" and b.get("parent")
        ),
    }
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{doc_id}.md").write_text(md, encoding="utf-8")
        (out / f"{doc_id}.json").write_text(
            json.dumps(
                {"tool": tool, "doc_id": doc_id, "summary": summary, "blocks": blocks},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return md, summary
