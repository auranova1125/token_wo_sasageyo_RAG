"""목차를 참고해 제목(절)을 찾으면 출처(source.section)가 얼마나 좋아지는지 두 도구에서 비교한다 (2026-12-18 회의 아이디어).

새로 추출하지 않는다. 지금 결과물(extract/{도구}/D01~D10.json)의 제목만 세 가지 방식으로 다시 정해 본다.
  A. 지금          : olefile = 번호 모양 규칙, kordoc = kordoc 자체 판단 (지금 결과물 그대로)
  B. 번호 규칙      : 두 도구 모두 번호 모양 규칙 (sections.detect_headings)
  C. 목차 + 번호 규칙 : 두 도구 모두 sections.toc_headings
                     (목차 항목을 본문에서 찾아 제목으로, 목차에 없는 작은 제목은 번호 규칙으로 그 아래 단계에)

채점 기준은 문서의 목차다. 목차에 있는 제목은 그 문서가 스스로 밝힌 "정답 제목"이므로,
  - 목차 제목 찾음 % : 목차 항목 중 본문에서 제목으로 잡힌 비율 (차례대로 맞춤)
  - 단계 맞음 %     : 찾은 제목 중 목차와 같은 단계(1·2·3)로 잡힌 비율
  - 절 있음 %       : 본문 블록 중 절 제목(source.section)이 있는 비율
목차보다 작은 제목(목차에 없는 것)은 목차로 채점할 수 없다 → 사람이 review.csv로 확인한다.

출력 (RFP 내용이 들어가므로 .gitignore 대상인 data/ 아래):
  data/processed/benchmark/toc_headings/summary.csv          문서 × 도구 × 방식 지표
  data/processed/benchmark/toc_headings/review.csv           목차 항목마다 두 도구가 본문 어느 글을 제목으로 잡았나 (사람 확인용)
  data/processed/benchmark/toc_headings/examples.md          D08 【별지】 등 대표 사례의 세 방식 비교
  data/processed/benchmark/pipeline_toc/{도구}/D01.json     C 방식으로 만든 규격 JSON

실행 (프로젝트 루트에서):
    uv run python experiments/run_toc_headings.py
"""
import copy
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import check_pipeline_spec as cps

from src.parsing.postprocessing.document_structure import (
    assign_section_paths,
    parse_toc,
)
from src.parsing.postprocessing.heading_rules import (
    detect_headings,
    toc_headings,
    toc_same,
)

BENCH = ROOT / "data" / "processed" / "benchmark"
OUT = BENCH / "toc_headings"
PIPE_OUT = BENCH / "pipeline_toc"
TOOLS = ["olefile", "kordoc"]
WAYS = {"A 지금": None, "B 번호 규칙": "rule", "C 목차+번호 규칙": "toc"}
EXAMPLES = {"D08": ["제안서 표지 규격양식", "최근 3년간 사업 실적", "신용평가등급", "기타사항"],
            "D03": ["상세 요구사항", "기능 요구사항"], "D05": ["사업개요", "사업추진계획"]}


def load(tool, did):
    with open(BENCH / "extract" / tool / f"{did}.json", encoding="utf-8") as f:
        return json.load(f)["blocks"]


def apply(blocks, way):
    bl = copy.deepcopy(blocks)
    info = {}
    if way == "rule":
        for b in bl:
            b.pop("heading_level", None)
        detect_headings(bl)
    elif way == "toc":
        info = toc_headings(bl, detect_headings)
    assign_section_paths(bl)
    return bl, info


def against_toc(bl, entries):
    """목차 항목을 제목 블록과 차례대로 맞춘다. 돌려주는 값: 항목마다 (맞은 블록 번호 또는 None)"""
    heads = [(i, b["text"].replace("\n", " ")) for i, b in enumerate(bl)
             if b["type"] == "text" and b.get("part") == "body" and b.get("heading_level")]
    pos, out = 0, []
    for e in entries:
        k = next((k for k in range(pos, len(heads)) if toc_same(e["title"], heads[k][1])), None)
        out.append(heads[k][0] if k is not None else None)
        if k is not None:
            pos = k + 1
    return out


def metrics(bl, entries):
    body = [b for b in bl if b.get("part") == "body"]
    hit = against_toc(bl, entries)
    found = [(e, i) for e, i in zip(entries, hit) if i is not None]
    return {"목차 항목": len(entries),
            "목차 제목 찾음 %": round(100 * len(found) / len(entries), 1) if entries else None,
            "단계 맞음 %": round(100 * sum(bl[i]["heading_level"] == e["level"] for e, i in found) / len(found), 1) if found else None,
            "제목 수": sum(1 for b in body if b["type"] == "text" and b.get("heading_level")),
            "절 있음 %": round(100 * sum(1 for b in body if b.get("heading_path")) / len(body), 1),
            "절 깊이 평균": round(sum(len(b.get("heading_path") or []) for b in body) / len(body), 2)}, hit


def section_of(bl, key):
    """본문에서 key 글자가 처음 나오는 짧은 글 블록과 바로 다음 블록의 절 제목."""
    for i, b in enumerate(bl):
        if b.get("part") == "body" and b["type"] == "text" and key.replace(" ", "") in b["text"].replace(" ", "") \
                and len(b["text"]) <= 80:
            nxt = bl[i + 1] if i + 1 < len(bl) else None
            return b["text"].strip(), b.get("heading_level"), " > ".join(b.get("heading_path") or []), \
                (" > ".join(nxt.get("heading_path") or []) if nxt else "")
    return None


def main():
    docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig")
    dl = pd.read_csv(ROOT / "data" / "raw" / "data_list.csv").set_index("파일명")
    rows, review, ex = [], [], ["# 목차 참고 전후 대표 사례", ""]
    for _, d in docs.iterrows():
        did, fn = d["doc_id"], d["파일명"]
        meta = {k: (None if pd.isna(v) else v) for k, v in dl.loc[fn, cps.META_COLS].items()} if fn in dl.index else {}
        per_tool = {}
        for tool in TOOLS:
            blocks = load(tool, did)
            entries = parse_toc(blocks)
            per_tool[tool] = {"entries": entries}
            for name, way in WAYS.items():
                bl, _ = apply(blocks, way)
                m, hit = metrics(bl, entries)
                rows.append({"doc_id": did, "tool": tool, "way": name, **m,
                             "목차로 정한 제목": sum(1 for b in bl if b.get("heading_from") == "toc"),
                             "규칙으로 정한 제목": sum(1 for b in bl if b.get("heading_from") == "rule")})
                per_tool[tool][name] = (bl, hit)
                if way == "toc":
                    doc = cps.convert(tool, did, fn, meta, blocks=bl)
                    (PIPE_OUT / tool).mkdir(parents=True, exist_ok=True)
                    with open(PIPE_OUT / tool / f"{did}.json", "w", encoding="utf-8") as f:
                        json.dump(doc, f, ensure_ascii=False, indent=1)
        # 사람 확인용: 목차 항목마다 목차 방식으로 각 도구가 찾은 본문 줄 (목차 제목과 알맹이 글자가 같은지 눈으로 본다)
        for j, e in enumerate(per_tool["olefile"]["entries"]):
            r = {"문서": did, "목차 순번": j + 1, "목차 단계": e["level"], "목차 제목": e["title"], "목차 쪽": e["page"]}
            for tool in TOOLS:
                ents = per_tool[tool]["entries"]
                bl, hit = per_tool[tool]["C 목차+번호 규칙"]
                i = hit[j] if j < len(ents) else None
                r[f"{tool}이 찾은 본문 줄"] = bl[i]["text"].strip()[:60] if i is not None else "(못 찾음)"
            review.append(r)
        for key in EXAMPLES.get(did, []):
            ex += [f"## {did}: `{key}`", "", "| 도구 | 방식 | 본문 글 | 단계 | 이 글의 절 | 다음 블록의 절 |", "|---|---|---|---|---|---|"]
            for tool in TOOLS:
                for name in WAYS:
                    s = section_of(per_tool[tool][name][0], key)
                    if s:
                        ex.append(f"| {tool} | {name} | {s[0][:30]} | {s[1] or '-'} | {s[2] or '(없음)'} | {s[3] or '(없음)'} |")
            ex.append("")
    OUT.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(review).to_csv(OUT / "review.csv", index=False, encoding="utf-8-sig")
    (OUT / "examples.md").write_text("\n".join(ex), encoding="utf-8")
    pd.set_option("display.width", 250, "display.max_columns", 30)
    cols = ["목차 제목 찾음 %", "단계 맞음 %", "절 있음 %", "절 깊이 평균", "제목 수"]
    tot = df.groupby(["tool", "way"])[cols].mean().round(1)
    tot["제목 수"] = df.groupby(["tool", "way"])["제목 수"].sum()
    print("10개 문서 (%는 문서 평균, 제목 수는 합계)")
    print(tot.to_string())
    print("\n문서별 목차 제목 찾음 %")
    print(df.pivot_table(index="doc_id", columns=["tool", "way"], values="목차 제목 찾음 %").to_string())
    print("\n문서별 절 있음 %")
    print(df.pivot_table(index="doc_id", columns=["tool", "way"], values="절 있음 %").to_string())
    print("\n저장:", OUT, PIPE_OUT)


if __name__ == "__main__":
    main()
