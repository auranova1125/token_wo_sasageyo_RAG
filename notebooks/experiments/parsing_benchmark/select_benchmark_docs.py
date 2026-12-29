"""파싱 도구 비교 실험용 문서 10개 선별.

고유 hwp(94개)의 표 복잡도를 계산해 상위 3 · 중간 3 · 하위 2 · 특이 케이스 2(일정 막대, 긴 표)를 고른다.
복잡도 = 합친 셀 수 · 합친 셀 비율 · 표 안의 표 수 · 최대 표 크기의 순위 평균 (1등이 가장 복잡).
원본 파일이 같은 중복 문서는 공고 번호가 있는 쪽만 남긴다.
현재 서식 보존 추출기를 사용하므로 과거 단순 추출기의 지표와 직접 같지는 않다.

실행 (프로젝트 루트에서):
    uv run python notebooks/experiments/parsing_benchmark/select_benchmark_docs.py

결과 (RFP 내용이 들어 있으므로 data/ 아래에만 저장, .gitignore 대상):
    data/processed/benchmark/doc_table_stats.csv  고유 hwp 전체 지표
    data/processed/benchmark/doc_selection.csv    선별 10개 (doc_id D01~D10)

주의: '일정 막대 후보'는 일정이라는 말 + 월 머리글 + 빈칸 비율로 추정한 값이다.
      실제 막대(칸 배경색)인지는 한컴오피스로 확인해야 한다.
"""
import hashlib
import re
import struct
import sys
import time
import unicodedata
import zlib
from pathlib import Path

import olefile
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]                # 프로젝트 루트
sys.path.insert(0, str(ROOT))
from src.parsing.block_text_conversion import blocks_to_text
from src.parsing.extractors.olefile.extractor import extract_olefile
from src.parsing.extractors.olefile.records import TAG_CTRL_HEADER, read_records
from src.parsing.postprocessing.table_processing import is_layout, to_grid

DATA = ROOT / "data"
OUT = DATA / "processed" / "benchmark"
OUT.mkdir(parents=True, exist_ok=True)

SCHEDULE_WORDS = re.compile(r"일\s*정|추진\s*계획")
MONTH_LIKE = re.compile(r"^(\d{1,2}\s*월|M\s*\+\s*\d+|\d{1,2})$")


def count_nested(path):
    """HWP 레코드 깊이를 기준으로 중첩 표 개수를 센다."""
    f = olefile.OleFileIO(str(path))
    props = struct.unpack_from("<I", f.openstream("FileHeader").read(), 36)[0]
    nested = 0
    for sec in (d for d in f.listdir() if d[0] == "BodyText"):
        data = f.openstream(sec).read()
        if props & 1:
            data = zlib.decompress(data, -15)
        open_tables = []                                  # 열려 있는 표의 깊이
        for tag, level, payload in read_records(data):
            while open_tables and level <= open_tables[-1]:
                open_tables.pop()
            if tag == TAG_CTRL_HEADER and payload[:4][::-1] == b"tbl ":
                if open_tables:
                    nested += 1
                open_tables.append(level)
    f.close()
    return nested


def table_stats(block):
    grid = to_grid(block, repeat=False)
    flat = [v for row in grid for v in row]
    empty_ratio = sum(1 for v in flat if not v.strip()) / max(len(flat), 1)
    merged = sum(1 for c in block["cells"] if c["rowspan"] > 1 or c["colspan"] > 1)
    texts = " ".join(c["text"] for c in block["cells"]) + " " + block.get("caption", "")
    month_cells = sum(1 for v in flat if MONTH_LIKE.match(v.strip()))
    is_bar = bool(SCHEDULE_WORDS.search(texts)) and block["cols"] >= 8 and empty_ratio >= 0.3 and month_cells >= 4
    return {"merged": merged, "cells": len(block["cells"]), "size": block["rows"] * block["cols"],
            "rows": block["rows"], "is_bar": is_bar}


# ─── 고유 hwp 목록 (원본 파일이 같은 중복은 공고 번호가 있는 쪽만 남김) ───
meta = pd.read_csv(DATA / "raw" / "data_list.csv", encoding="utf-8-sig")
meta["파일명"] = meta["파일명"].map(lambda s: unicodedata.normalize("NFC", s))
raw = {unicodedata.normalize("NFC", p.name): p for p in (DATA / "raw" / "documents").iterdir() if p.is_file()}
meta["경로"] = meta["파일명"].map(raw)
meta = meta[meta["파일형식"] == "hwp"].copy()
meta["해시"] = meta["경로"].map(lambda p: hashlib.md5(p.read_bytes()).hexdigest())
meta = (meta.assign(_has_no=meta["공고 번호"].notna())
            .sort_values("_has_no", ascending=False)
            .drop_duplicates("해시")
            .sort_index())
print("고유 hwp:", len(meta))

rows = []
for idx, r in meta.iterrows():
    start = time.time()
    try:
        blocks = extract_olefile(r["경로"])
    except Exception as e:  # noqa: BLE001 - 비교 실험은 문서별 읽기 실패를 지표로 남기고 계속한다.
        rows.append({"행": idx, "파일명": r["파일명"], "오류": str(e)})
        continue
    tables = [b for b in blocks if b["type"] == "table" and not is_layout(b["rows"], b["cols"], [c["text"] for c in b["cells"]])]
    st = [table_stats(b) for b in tables]
    merged = sum(s["merged"] for s in st)
    cells = sum(s["cells"] for s in st)
    rows.append({
        "행": idx, "파일명": r["파일명"], "발주 기관": r["발주 기관"],
        "글자 수": len(blocks_to_text(blocks, table_as="text")),
        "데이터 표": len(tables),
        "합친 셀": merged,
        "합친 셀 비율": round(merged / cells, 3) if cells else 0.0,
        "표 안의 표": count_nested(r["경로"]),
        "최대 표 크기": max((s["size"] for s in st), default=0),
        "최대 표 행 수": max((s["rows"] for s in st), default=0),
        "30행 이상 표": sum(1 for s in st if s["rows"] >= 30),
        "일정 막대 후보 표": sum(1 for s in st if s["is_bar"]),
        "추출 시간(초)": round(time.time() - start, 2),
    })

stats = pd.DataFrame(rows)
ok = stats[stats.get("오류").isna()] if "오류" in stats else stats
keys = ["합친 셀", "합친 셀 비율", "표 안의 표", "최대 표 크기"]
ok = ok.assign(복잡도_순위=ok[keys].rank(ascending=False).mean(axis=1)).sort_values("복잡도_순위")
ok["복잡도_등수"] = range(1, len(ok) + 1)

# ─── 선별 ───
chosen = []
def take(df, group, n):
    picked = df[~df["행"].isin([c["행"] for c in chosen])].head(n)
    for _, p in picked.iterrows():
        chosen.append({**p.to_dict(), "그룹": group})

take(ok, "표 복잡도 상위", 3)
mid = ok.iloc[(ok["복잡도_등수"] - len(ok) / 2).abs().argsort()]
take(mid, "표 복잡도 중간", 3)
take(ok.iloc[::-1], "표 복잡도 하위", 2)
take(ok.sort_values(["일정 막대 후보 표", "복잡도_등수"], ascending=[False, True]), "특이: 일정 막대", 1)
take(ok.sort_values(["최대 표 행 수"], ascending=False), "특이: 쪽 넘어가는 긴 표", 1)

sel = pd.DataFrame(chosen)
sel.insert(0, "doc_id", [f"D{i:02d}" for i in range(1, len(sel) + 1)])
stats.merge(ok[["행", "복잡도_등수"]], on="행", how="left").to_csv(OUT / "doc_table_stats.csv", index=False, encoding="utf-8-sig")
sel.to_csv(OUT / "doc_selection.csv", index=False, encoding="utf-8-sig")

pd.set_option("display.width", 250, "display.max_columns", 30, "display.max_colwidth", 38)
print("읽기 실패:", stats["오류"].notna().sum() if "오류" in stats else 0)
print("\n[전체 분포]")
print(ok[["글자 수", "데이터 표", "합친 셀", "합친 셀 비율", "표 안의 표", "최대 표 크기", "최대 표 행 수"]].describe().loc[["min", "25%", "50%", "75%", "max"]].round(2).to_string())
print("\n일정 막대 후보가 있는 문서:", (ok["일정 막대 후보 표"] > 0).sum(), "/ 30행 이상 표가 있는 문서:", (ok["30행 이상 표"] > 0).sum())
print("\n[선별 10개]")
print(sel[["doc_id", "그룹", "복잡도_등수", "파일명", "글자 수", "데이터 표", "합친 셀", "합친 셀 비율", "표 안의 표", "최대 표 행 수", "일정 막대 후보 표"]].to_string(index=False))
q = ok["글자 수"].quantile([0.25, 0.5, 0.75]).values
print("\n글자 수 사분위 (25/50/75%):", [int(x) for x in q])
print("선별 문서의 글자 수 구간:", pd.cut(sel["글자 수"], [0, *q, float("inf")], labels=["짧음", "중간-", "중간+", "김"]).value_counts().to_dict())
