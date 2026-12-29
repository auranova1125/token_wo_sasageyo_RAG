"""실험 문서 10개(D01~D10)를 olefile(개선)과 kordoc(보완)으로 추출한다.

출력 (모두 RFP 내용이라 .gitignore 대상인 data/ 아래):
  data/processed/benchmark/extract/olefile/D01.md, D01.json, diagrams/, images/
  data/processed/benchmark/extract/kordoc/ D01.md, D01.json, diagrams/, raw/(kordoc JSON·HWPX·그림)
  data/processed/benchmark/extract/summary.csv   문서×도구별 시간·표 종류·목차·제목·막대 요약 등
  data/processed/benchmark/extract/kordoc_log.csv  kordoc 보완 기록 (계획서 3-3절)

실행 (프로젝트 루트에서):
    uv run python notebooks/experiments/parsing_benchmark/run_parser_benchmark.py            # 두 도구 모두
    uv run python notebooks/experiments/parsing_benchmark/run_parser_benchmark.py olefile    # 하나만
"""
import json
import sys
import time
import unicodedata
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.parsing.extractors.kordoc_extractor import extract_with_kordoc
from src.parsing.extractors.olefile.extractor import extract_olefile
from src.parsing.inspection.output import inspect_blocks
from src.parsing.postprocessing.heading_rules import detect_headings, toc_headings


def heading_fn(blocks):
    """제목: 두 도구 모두 목차 + 번호 모양 규칙 (2026-12-18 회의 결정. kordoc 자체 제목은 지우고 같은 규칙을 씀)."""
    return toc_headings(blocks, detect_headings)


BENCH = ROOT / "data" / "processed" / "benchmark"
OUT = BENCH / "extract"
tools = sys.argv[1:] or ["olefile", "kordoc"]

docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig")
raw = {unicodedata.normalize("NFC", p.name): p for p in (ROOT / "data" / "raw" / "documents").iterdir() if p.is_file()}

rows, klog = [], []
for _, d in docs.iterrows():
    did = d["doc_id"]
    src = raw[unicodedata.normalize("NFC", d["파일명"])]
    for tool in tools:
        out = OUT / tool
        t = time.time()
        if tool == "olefile":
            blocks = extract_olefile(src, out / "images", did)
            t_extract = time.time() - t
            md, s = inspect_blocks(blocks, did, out, tool, heading_fn=heading_fn, image_dir=out / "images")
        else:
            blocks, log = extract_with_kordoc(src, did, out / "raw")
            t_extract = time.time() - t
            md, s = inspect_blocks(blocks, did, out, tool, heading_fn=heading_fn, image_dir=out / "raw" / "images" / did)
            bars = [b for b in blocks if b["type"] == "table" and b.get("kind") == "schedule"]
            klog.append({"doc_id": did, **{k: (len(v) if isinstance(v, list) else v) for k, v in log.items()},
                         "size_mismatch_detail": "; ".join(log["size_mismatch"][:5]),
                         "schedule_tables": len(bars),
                         "bar_colors": "; ".join(",".join(b["bars"]["colors"]) for b in bars)})
        total = time.time() - t
        sched = [b for b in blocks if b["type"] == "table" and b.get("kind") == "schedule"]
        rows.append({"doc_id": did, "tool": tool, "sec_extract": round(t_extract, 2), "sec_total": round(total, 2),
                     "md_chars": len(md), **{f"tables_{k}": v for k, v in s["table_kinds"].items()},
                     "nested_tables": s["nested_tables"], "images": s["images"],
                     "toc_found": s["toc_found"], "cover_blocks": s["cover_blocks"], "toc_blocks": s["toc_blocks"],
                     "headings": s["headings"], "heading_order": " > ".join(s.get("heading_order", [])),
                     "bar_rows": sum(len(b["bars"]["summary"]) for b in sched)})
        print(f"{did} {tool:8s} {total:5.1f}초  {json.dumps(s, ensure_ascii=False)}", flush=True)

summary = pd.DataFrame(rows).fillna(0)
summary.to_csv(OUT / "summary.csv", index=False, encoding="utf-8-sig")
if klog:
    pd.DataFrame(klog).to_csv(OUT / "kordoc_log.csv", index=False, encoding="utf-8-sig")
print(f"저장: {OUT / 'summary.csv'}")
