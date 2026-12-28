"""두 도구의 결과를 파서 입력 규격 v2(2026-12-18 목차 회의 이후 팀 규격)로 바꾸고 검사한다.

v1(check_pipeline_spec.py)과 달라진 점
  - type: text · table · diagram · image · cover · toc  (표지·목차도 blocks 안의 블록)
  - source → position  (안의 키는 그대로: section, page_start, page_end, image)
  - attributes.generated_image_caption: 나중에 LLM이 그림을 보고 채운다. 파서는 비워 두고,
    LLM이 그림을 찾아갈 수 있게 position.image(파일 이름)와 attributes.image_path(저장 위치)를 준다.

블록 순서 = 원본 읽기 순서: [cover] → [toc] → 본문 블록들
  - cover: 목차 앞 블록을 하나로 합친 것 (목차가 없는 문서는 표지도 없음, 지금 규칙과 같음)
  - toc:   목차 블록을 하나로 합친 것. attributes.entries에 목차 항목(제목·단계·인쇄 쪽 번호)을 넣는다.
           목차가 없는 문서는 넣지 않는다.
  - 본문:  제목은 목차 + 번호 모양 규칙(sections.toc_headings)으로 정하고, position.section에 절 제목 경로.
           attributes.heading_from = "toc"(목차로 찾은 제목) / "rule"(번호 규칙으로 찾은 작은 제목)
  - 쪽: olefile은 null, kordoc은 추정값 (v1과 같음)

기존 결과(pipeline/, pipeline_toc/, toc_headings/)는 읽지도 바꾸지도 않는다. extract/ 결과에서 새로 만든다.

실행 (프로젝트 루트에서):
    uv run python experiments/convert_to_spec_v2.py
출력 (RFP 내용이 들어가므로 .gitignore 대상인 data/ 아래):
    data/processed/benchmark/pipeline_v2/{olefile,kordoc}/D01.json
    data/processed/benchmark/pipeline_v2/spec_check_v2.csv
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "experiments"))
from check_pipeline_spec import META_COLS, attributes_of, block_markdown
from run_toc_headings import apply, load

from parsing.postprocessing.document_structure import parse_toc

BENCH = ROOT / "data" / "processed" / "benchmark"
OUT = BENCH / "pipeline_v2"
TOOLS = ["olefile", "kordoc"]
TYPES = {"text", "table", "diagram", "image", "cover", "toc"}
POSITION_KEYS = {"section", "page_start", "page_end", "image"}


def page_of(b):
    p = b.get("page")
    return int(p) if p not in (None, "") else None


def image_path(tool, did, name):
    """그림 파일의 저장 위치 (프로젝트 기준 상대 경로). 나중에 LLM 캡션 단계가 이 파일을 읽는다."""
    if not name:
        return None
    folder = BENCH / "extract" / "olefile" / "images" if tool == "olefile" else \
        BENCH / "extract" / "kordoc" / "raw" / "images" / did
    f = folder / name
    return f.relative_to(ROOT).as_posix() if f.exists() else None


def merged(did, kind, group, attributes):
    """표지·목차처럼 여러 블록을 한 블록으로 합친다. 그림은 [그림: 이름] 표시로 남긴다."""
    pages = [p for p in (page_of(b) for b in group) if p is not None]
    text = "\n".join(block_markdown(b) if b["type"] != "image" else f"[그림: {b.get('file') or b.get('name')}]"
                     for b in group).strip()
    return {"block_id": f"{did}-{kind}", "type": kind, "text": text,
            "position": {"section": None, "page_start": min(pages) if pages else None,
                         "page_end": max(pages) if pages else None},
            "attributes": {"merged_blocks": len(group), **attributes}}


def convert(tool, did, file_name, meta):
    blocks, info = apply(load(tool, did), "toc")          # 목차 + 번호 규칙으로 제목·절 제목을 정한다
    body = [b for b in blocks if b.get("part") == "body"]
    table_bid = {}
    for i, b in enumerate(body, 1):
        if b["type"] == "table":
            table_bid[b["id"]] = f"{did}-b{i:04d}"
        elif b.get("from_table"):
            table_bid[str(b["from_table"])] = f"{did}-b{i:04d}"
    out = []
    cover = [b for b in blocks if b.get("part") == "cover"]
    if cover:
        out.append(merged(did, "cover", cover, {}))
    toc = [b for b in blocks if b.get("part") == "toc"]
    if toc:
        entries = [{"title": e["title"], "level": e["level"], "page": e["page"]} for e in parse_toc(blocks)]
        out.append(merged(did, "toc", toc, {"entries": entries,
                                            "entries_found_in_body": info.get("toc_found", 0)}))
    for i, b in enumerate(body, 1):
        t = b["type"] if b["type"] != "table" else ("diagram" if b["kind"] == "diagram" else "table")
        page = page_of(b)
        pos = {"section": " > ".join(b.get("heading_path") or []) or None, "page_start": page, "page_end": page}
        attrs = attributes_of(b, table_bid)
        if t == "image":
            name = b.get("file") or b.get("name")
            pos["image"] = name
            path = image_path(tool, did, name)
            if path:
                attrs["image_path"] = path
            # attributes["generated_image_caption"]은 LLM 캡션 단계에서 채운다
        out.append({"block_id": f"{did}-b{i:04d}", "type": t, "text": block_markdown(b),
                    "position": pos, "attributes": attrs})
    return {"document_id": did, "source_path": f"data/raw/documents/{file_name}", "metadata": meta, "blocks": out}


def check(doc):
    """규격 v2 검사: 필수 필드, type 6종, block_id 중복, position 키·쪽 번호, 블록 순서(cover → toc → 본문)."""
    errors = []
    for f, typ in [("document_id", str), ("source_path", str), ("metadata", dict), ("blocks", list)]:
        if not isinstance(doc.get(f), typ):
            errors.append(f"{f} 없음/형식")
    bl = doc["blocks"]
    if not bl:
        errors.append("blocks 비어 있음")
    if len({b["block_id"] for b in bl}) != len(bl):
        errors.append("block_id 중복")
    for b in bl:
        if b["type"] not in TYPES:
            errors.append(f"{b['block_id']} type '{b['type']}'")
        if not isinstance(b["text"], str):
            errors.append(f"{b['block_id']} text가 문자열 아님")
        if set(b["position"]) - POSITION_KEYS:
            errors.append(f"{b['block_id']} position에 다른 키")
        for k in ("page_start", "page_end"):
            if b["position"].get(k) is not None and b["position"][k] < 1:
                errors.append(f"{b['block_id']} 쪽 번호가 1보다 작음")
    kinds = [b["type"] for b in bl]
    head = [k for k in kinds if k in ("cover", "toc")]
    if kinds[:len(head)] != head or kinds.count("cover") > 1 or kinds.count("toc") > 1:
        errors.append("cover·toc가 맨 앞에 한 번씩이 아님")
    body = [b for b in bl if b["type"] not in ("cover", "toc")]
    imgs = [b for b in body if b["type"] == "image"]
    return {"위반": len(errors), "위반 예": "; ".join(errors[:3]),
            "블록": len(bl), "cover": kinds.count("cover"), "toc": kinds.count("toc"),
            "text": kinds.count("text"), "table": kinds.count("table"), "diagram": kinds.count("diagram"),
            "image": len(imgs), "image 파일 위치 있음": sum(1 for b in imgs if b["attributes"].get("image_path")),
            "목차 항목": len(next((b["attributes"]["entries"] for b in bl if b["type"] == "toc"), [])),
            "절 제목 있음 %": round(100 * sum(1 for b in body if b["position"]["section"]) / len(body), 1) if body else None,
            "쪽 번호 있음 %": round(100 * sum(1 for b in body if b["position"]["page_start"]) / len(body), 1) if body else None}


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
            with open(OUT / tool / f"{d['doc_id']}.json", "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1, default=str)
            rows.append({"doc_id": d["doc_id"], "tool": tool, **check(doc)})
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "spec_check_v2.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250, "display.max_columns", 30)
    num = df.drop(columns=["doc_id", "위반 예"]).groupby("tool")
    pct = [c for c in df.columns if c.endswith("%")]
    print("10개 문서 합계 (% 칸은 문서 평균)")
    print(pd.concat([num.sum(numeric_only=True).drop(columns=pct), num[pct].mean().round(1)], axis=1).T.to_string())
    bad = df[df["위반"] > 0]
    print("\n위반 문서:", "없음" if bad.empty else bad[["doc_id", "tool", "위반 예"]].to_string())
    print("저장:", OUT)


if __name__ == "__main__":
    main()
