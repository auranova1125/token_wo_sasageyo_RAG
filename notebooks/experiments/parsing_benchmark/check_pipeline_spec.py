"""두 도구의 추출 결과(D01~D10.json)를 파이프라인 임시 입력 규격(노트북 7-1)으로 바꿔 보고, 규격을 얼마나 채우는지 센다.

새로 추출하지 않는다. 이미 있는 필드를 규격 이름으로 옮기기만 해서 "그대로 됨 / 바꾸면 됨 / 못 함"을 가른다.
반영한 결정 (2026-12-18): 그림은 type "image"(팀에 요청 중), 표지 1블록 + 목차 1블록(목차는 blocks 밖에 따로),
표 안의 표는 따로 꺼낸 블록 + attributes.parent_block_id.

실행 (프로젝트 루트에서):
    uv run python notebooks/experiments/parsing_benchmark/check_pipeline_spec.py
출력 (RFP 내용이 들어가므로 .gitignore 대상인 data/ 아래):
    data/processed/benchmark/pipeline/{olefile,kordoc}/D01.json   규격으로 바꾼 결과
    data/processed/benchmark/pipeline/spec_check.csv              문서 × 도구별 채움 비율
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.parsing.block_text_conversion import table_markdown
from src.parsing.postprocessing.table_processing import to_grid

BENCH = ROOT / "data" / "processed" / "benchmark"
EXTRACT = BENCH / "extract"
OUT = BENCH / "pipeline"
TOOLS = ["olefile", "kordoc"]
TYPES = {"text", "table", "diagram", "image"}          # image는 팀에 추가 요청 중
META_COLS = ["공고 번호", "사업명", "사업 금액", "발주 기관", "공개 일자", "입찰 참여 시작일", "입찰 참여 마감일"]


def block_markdown(b):
    """블록 하나의 text 필드. 표·도식은 마크다운(render_markdown과 같은 모양), 그림은 빈 문자열."""
    if b["type"] == "text":
        return b["text"]
    if b["type"] == "image":
        return ""
    if b["kind"] == "diagram":
        rows = [" | ".join(dict.fromkeys(t for t in row if t)) for row in to_grid(b, repeat=False)]
        return "\n".join(r for r in rows if r)
    body = table_markdown(b)
    if b["kind"] == "schedule":
        body += "\n\n일정 막대 요약:\n" + "\n".join("- " + s for s in b["bars"]["summary"])
    return ((b.get("caption") or "") + "\n" + body).strip()


def source_of(b):
    page = b.get("page")
    page = int(page) if page not in (None, "") else None
    src = {"section": " > ".join(b.get("heading_path") or []) or None,
           "page_start": page, "page_end": page, "part": b.get("part")}
    if b["type"] == "image":
        src["image"] = b.get("file") or b.get("name")
    return src


def attributes_of(b, table_bid):
    if b["type"] == "text":
        a = {"heading_level": b.get("heading_level"), "heading_from": b.get("heading_from"),
             "from_layout_table": b.get("from_table")}
    elif b["type"] == "image":
        a = {}
    else:
        a = {"kind": b["kind"], "rows": b["rows"], "cols": b["cols"], "cells": b["cells"],
             "parent_block_id": table_bid.get(b.get("parent"), "못 찾음" if b.get("parent") else None),
             "has_children": b.get("has_children")}
        if b.get("bars"):
            a["bars"] = b["bars"]
    return {k: v for k, v in a.items() if v not in (None, "", [], {})}


def merged(did, name, group):
    """표지·목차처럼 여러 블록을 한 블록으로 합친다."""
    if not group:
        return None
    pages = [int(b["page"]) for b in group if b.get("page") not in (None, "")]
    return {"block_id": f"{did}-{name}", "type": "text",
            "text": "\n".join(block_markdown(b) if b["type"] != "image" else f"[그림: {b.get('name')}]" for b in group).strip(),
            "source": {"section": None, "page_start": min(pages) if pages else None,
                       "page_end": max(pages) if pages else None, "part": name},
            "attributes": {"merged_blocks": len(group)}}


def convert(tool, did, file_name, meta, blocks=None):
    """blocks를 주면 그 블록으로 바꾼다 (제목 규칙만 바꿔 본 실험용, 예: run_toc_headings.py)."""
    if blocks is None:
        with (EXTRACT / tool / f"{did}.json").open(encoding="utf-8") as file:
            blocks = json.load(file)["blocks"]
    body = [b for b in blocks if b.get("part") == "body"]
    # 표 번호 → block_id. 꾸미기용 표는 글 블록으로 바뀌었지만(from_table) 안쪽 표의 부모가 될 수 있어 함께 넣는다
    table_bid = {}
    for i, b in enumerate(body, 1):
        if b["type"] == "table":
            table_bid[b["id"]] = f"{did}-b{i:04d}"
        elif b.get("from_table"):
            table_bid[str(b["from_table"])] = f"{did}-b{i:04d}"
    out = []
    cover = merged(did, "cover", [b for b in blocks if b.get("part") == "cover"])
    if cover:
        out.append(cover)
    for i, b in enumerate(body, 1):
        t = b["type"] if b["type"] != "table" else ("diagram" if b["kind"] == "diagram" else "table")
        out.append({"block_id": f"{did}-b{i:04d}", "type": t, "text": block_markdown(b),
                    "source": source_of(b), "attributes": attributes_of(b, table_bid)})
    return {"document_id": did, "source_path": f"data/raw/documents/{file_name}", "metadata": meta, "blocks": out,
            "toc": merged(did, "toc", [b for b in blocks if b.get("part") == "toc"])}   # 규격 밖 필드 (따로 보관)


def check(doc):
    """규격 위반을 찾고, 선택 필드를 얼마나 채웠는지 센다."""
    errors = []
    for f, typ in [("document_id", str), ("source_path", str), ("metadata", dict), ("blocks", list)]:
        if not isinstance(doc.get(f), typ):
            errors.append(f"문서 필드 {f} 없음/형식 틀림")
    bl = doc["blocks"]
    if not bl:
        errors.append("blocks 비어 있음")
    ids = [b["block_id"] for b in bl]
    if len(ids) != len(set(ids)):
        errors.append("block_id 중복")
    for b in bl:
        if b["type"] not in TYPES:
            errors.append(f"{b['block_id']} type '{b['type']}' 허용 안 됨")
        if not isinstance(b["text"], str):
            errors.append(f"{b['block_id']} text가 문자열 아님")
        p = b["source"].get("page_start")
        if p is not None and p < 1:
            errors.append(f"{b['block_id']} 쪽 번호가 1보다 작음")
    idset = set(ids)
    bad_parent = sum(1 for b in bl if "parent_block_id" in b["attributes"] and b["attributes"]["parent_block_id"] not in idset)
    nested = sum(1 for b in bl if b["type"] in ("table", "diagram") and b["attributes"].get("parent_block_id"))
    parent_is_layout = sum(1 for b in bl if b["attributes"].get("parent_block_id") in
                           {x["block_id"] for x in bl if x["attributes"].get("from_layout_table")})
    body = [b for b in bl if b["source"]["part"] == "body"]
    rate = lambda xs: round(100 * sum(xs) / len(xs), 1) if xs else None
    return {
        "규격 위반": len(errors), "위반 예": "; ".join(errors[:3]),
        "블록 수": len(bl),
        **{f"{t} 블록": sum(1 for b in bl if b["type"] == t) for t in ["text", "table", "diagram", "image"]},
        "metadata 칸 수": len(doc["metadata"]),
        "빈 text 비율(그림 제외) %": rate([not b["text"].strip() for b in bl if b["type"] != "image"]),
        "절 제목 있음 %": rate([bool(b["source"]["section"]) for b in body]),
        "쪽 번호 있음 %": rate([b["source"]["page_start"] is not None for b in bl]),
        "표 안의 표": nested, "부모 못 찾음": bad_parent, "부모가 꾸미기 표": parent_is_layout,
        "꾸미기 표→글 블록": sum(1 for b in bl if b["attributes"].get("from_layout_table")),
        "그중 제목": sum(1 for b in bl if b["attributes"].get("from_layout_table") and b["attributes"].get("heading_level")),
        "표지 블록": int(any(b["source"]["part"] == "cover" for b in bl)), "목차 따로": int(doc["toc"] is not None),
    }


def main():
    docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig")
    dl = pd.read_csv(ROOT / "data" / "raw" / "data_list.csv").set_index("파일명")
    rows = []
    for _, d in docs.iterrows():
        fn = d["파일명"]
        meta = {k: (None if pd.isna(v) else v) for k, v in dl.loc[fn, META_COLS].items()} if fn in dl.index else {}
        for tool in TOOLS:
            doc = convert(tool, d["doc_id"], fn, meta)
            (OUT / tool).mkdir(parents=True, exist_ok=True)
            with (OUT / tool / f"{d['doc_id']}.json").open("w", encoding="utf-8") as file:
                json.dump(doc, file, ensure_ascii=False, indent=1)
            rows.append({"doc_id": d["doc_id"], "tool": tool, **check(doc)})
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "spec_check.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250, "display.max_columns", 30)
    g = df.drop(columns=["doc_id", "위반 예"]).groupby("tool")
    pct = [c for c in df.columns if c.endswith("%")]
    summary = pd.concat([g.sum(numeric_only=True).drop(columns=pct), g[pct].mean().round(1)], axis=1)
    print("10개 문서 합계 (% 칸은 문서 평균)")
    print(summary.T.to_string())
    print("\n문서별 절 제목·쪽 번호 채움 (%)")
    print(df.pivot(index="doc_id", columns="tool", values=["절 제목 있음 %", "쪽 번호 있음 %"]).to_string())
    print("\n저장:", OUT)


if __name__ == "__main__":
    main()
