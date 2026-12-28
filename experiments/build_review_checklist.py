"""사람이 원본(한컴)과 맞춰 볼 곳을 골라 한컴 화면 쪽 순서로 정리한다 (실험 2 검토용).

자동 채점은 "정답 구절이 결과물에 들어 있는가"만 본다. 구조가 맞는지(막대가 맞는 달에 있는지,
도식 판단이 맞는지, 표 안의 표, 목차 경계, 제목 단계)는 사람이 원본을 봐야 알 수 있어서, 그 위치를 뽑는다.

  1. 일정 막대 표       : 막대 요약 문장이 원본 막대와 같은 달인지
  2. 도식으로 본 표      : 정말 그림(조직도·흐름도)인지, 구조 파일로 따로 저장할 만한지
  3. 두 도구 판단이 다른 표 : 어느 쪽이 맞는지
  4. 표 안의 표          : 안쪽 표가 바깥 표 뒤에 빠짐없이 나왔는지
  5. 본문 시작 (목차 끝)   : 목차가 여기서 끝나고, 첫 제목들의 단계(#, ##, ###)가 원본 번호와 맞는지
  6. 긴 표·합친 칸 어긋남  : 쪽을 넘어가는 표에서 항목과 ID 짝이 맞는지 (알려진 한계 확인용)

쪽: 한컴으로 문서를 열어 구절이 처음 나오는 곳의 화면 쪽(CurrentPage + 1)을 읽는다.
출력 (RFP 내용이 들어가므로 .gitignore 대상인 data/ 아래):
  data/processed/benchmark/review/review_checklist.md   문서별·쪽 순서 확인 목록
  data/processed/benchmark/review/review_checklist.csv  같은 내용 + 결과 적는 칸

실행 (Windows + 한컴오피스 + pywin32, 프로젝트 루트에서):
    uv run python experiments/build_review_checklist.py
"""
import json
import re
import sys
import unicodedata
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from parsing.block_text_conversion import IMG_MARK, block_text
from parsing.postprocessing.table_processing import cell_text

BENCH = ROOT / "data" / "processed" / "benchmark"
EXTRACT = BENCH / "extract"
OUT = BENCH / "review"


def norm(s):
    return re.sub(r"\s+", "", s or "")


def load(tool, did):
    return json.load(open(EXTRACT / tool / f"{did}.json", encoding="utf-8"))["blocks"]


def md_line(tool, did, phrase):
    """결과물 마크다운에서 구절이 처음 나오는 줄 번호 (없으면 None)."""
    p = norm(phrase)
    for i, l in enumerate((EXTRACT / tool / f"{did}.md").read_text(encoding="utf-8").splitlines(), 1):
        if p and p in norm(l):
            return i
    return None


def pick_phrase(texts, hancom, min_len=6, max_len=40):
    """원본(한컴 텍스트)에 한 번만 나오는 구절을 고른다 → 쪽을 정확히 찾을 수 있다."""
    seen = []
    for t in texts:
        for line in IMG_MARK.sub("", t or "").split("\n"):
            line = line.strip()
            if min_len <= len(norm(line)) <= max_len and line not in seen:
                seen.append(line)
    for line in seen:
        if hancom.count(norm(line)) == 1:
            return line
    return seen[0] if seen else None


def table_texts(b):
    return [cell_text(c) for c in sorted(b["cells"], key=lambda c: (c["row"], c["col"]))]


def heading_lines(tool, did, start_line, n=4):
    """본문 시작 줄부터 처음 나오는 제목 n개 (마크다운 # 줄)."""
    lines = (EXTRACT / tool / f"{did}.md").read_text(encoding="utf-8").splitlines()
    out = [l for l in lines[(start_line or 1) - 1:] if l.startswith("#")][:n]
    return " / ".join(out)


def candidates(did, hancom):
    ole, kor = load("olefile", did), load("kordoc", did)
    rows = []

    kpage = {b["id"]: b.get("page") for b in kor if b["type"] == "table"}

    opart = {b["id"]: b.get("part") for b in ole if b["type"] == "table"}

    def add(kind, what, phrase, detail="", tid=None):
        if phrase:
            unique = hancom.count(norm(phrase)) == 1
            if opart.get(tid) in ("cover", "toc"):
                what += f" ※ {'표지' if opart[tid] == 'cover' else '목차'} 구간의 표 (목차 구간이면 결과물 마크다운에서 빠짐)"
            rows.append({"doc_id": did, "kind": kind, "what": what, "phrase": phrase, "detail": detail,
                         "kordoc_page": kpage.get(tid), "unique": unique})

    tables = [b for b in ole if b["type"] == "table"]
    # 1. 일정 막대
    for b in tables:
        if b.get("kind") == "schedule":
            labels = [s.split(":")[0] for s in b["bars"]["summary"]]
            add("1 일정 막대", f"[표 {b['id']}] 막대 {len(b['bars']['summary'])}줄이 원본 막대와 같은 기간인지",
                pick_phrase(labels + table_texts(b), hancom), "\n".join(b["bars"]["summary"]), b["id"])
    # 2. 도식 (두 도구 판단이 다른 표는 3번에서 따로 본다)
    kkind = {b["id"]: b.get("kind") for b in kor if b["type"] == "table"}
    for b in tables:
        if b.get("kind") == "diagram" and kkind.get(b["id"]) == "diagram":
            info = b.get("kind_info", {})
            add("2 도식", f"[표 {b['id']}] 정말 그림(조직도·흐름도 등)인지 "
                f"(화살표 칸 {info.get('arrow_cells')}, 테두리 없는 칸 {info.get('borderless_ratio')}, 빈칸 {info.get('empty_ratio')})",
                pick_phrase(table_texts(b), hancom), f"구조 파일: diagrams/{did}_표{b['id']}.json", b["id"])
    # 3. 두 도구 판단이 다른 표 (두 도구는 원본 표 순번으로 같은 번호를 붙인다)
    ktab = {b["id"]: b for b in kor if b["type"] == "table"}
    for b in tables:
        k = ktab.get(b["id"])
        if k and k.get("kind") != b.get("kind"):
            info = b.get("kind_info", {})
            add("3 두 도구 판단 다름", f"[표 {b['id']}] olefile은 '{b.get('kind')}', kordoc은 '{k.get('kind')}'로 봄. 어느 쪽이 맞는지 "
                f"(olefile 근거: 화살표 칸 {info.get('arrow_cells')}, 테두리 없는 칸 {info.get('borderless_ratio')}, 빈칸 {info.get('empty_ratio')})",
                pick_phrase(table_texts(b), hancom), tid=b["id"])
    # 4. 표 안의 표 (문서마다 처음 2개)
    picked = 0
    for b in [b for b in tables if b.get("parent") and b["rows"] >= 2]:
        ph = pick_phrase(table_texts(b), hancom)
        if picked < 2 and ph and hancom.count(norm(ph)) == 1:   # 쪽을 정확히 찾을 수 있는 표만
            add("4 표 안의 표", f"[표 {b['id']}] (표 {b['parent']} 안) {b['rows']}행 × {b['cols']}열이 빠짐없이 나왔는지",
                ph, tid=b["id"])
            picked += 1
    # 5. 본문 시작 (목차 끝) + 첫 제목 단계
    body = [b for b in ole if b.get("part") == "body" and b["type"] == "text" and len(norm(b["text"])) >= 6]
    later = [block_text(b) for b in body if not b.get("heading_level")][:30]
    ph = pick_phrase([block_text(b) for b in body[:1]] + later, hancom, max_len=60)
    add("5 본문 시작", "목차가 이 쪽 앞에서 끝나는지 + 첫 제목들의 단계(#·##·###)가 원본 번호와 맞는지", ph)
    # 6. 긴 표 (30행 이상, 문서마다 가장 긴 것 1개)
    long_ = sorted([b for b in tables if b.get("kind") == "data" and b["rows"] >= 30], key=lambda b: -b["rows"])[:1]
    for b in long_:
        add("6 긴 표", f"[표 {b['id']}] {b['rows']}행. 쪽을 넘어가는 곳에서 항목·ID 짝이 맞는지 (합친 칸 어긋남은 알려진 한계)",
            pick_phrase(table_texts(b)[len(table_texts(b)) // 2:], hancom), tid=b["id"])
    return rows


def open_hancom():
    import win32com.client as win32
    hwp = win32.Dispatch("HWPFrame.HwpObject")
    hwp.XHwpWindows.Item(0).Visible = False
    hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
    return hwp


def find_pages(hwp, path, phrases, limit=180):
    """한컴으로 열어 구절마다 처음 나오는 화면 쪽을 찾는다. limit초가 지나면 못 찾은 구절은 None으로 둔다."""
    import time
    hwp.Open(str(path), "HWP", "forceopen:true")
    todo = {norm(p): None for p in phrases}
    t0 = time.time()
    hwp.InitScan(0x07, 0x77, 0, 0, -1, -1)
    buf = ""
    try:
        while any(v is None for v in todo.values()) and time.time() - t0 < limit:
            state, text = hwp.GetText()
            if state in (0, 1):
                break
            buf += norm(text or "")
            hits = [k for k, v in todo.items() if v is None and k in buf]
            if hits:
                hwp.MovePos(201, 0, 0)
                page = hwp.XHwpDocuments.Item(0).XHwpDocumentInfo.CurrentPage + 1
                for k in hits:
                    todo[k] = page
            buf = buf[-300:]
    finally:
        hwp.ReleaseScan()
        hwp.Clear(1)
    return todo


def main():
    docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig")
    raw = {unicodedata.normalize("NFC", p.name): p for p in (ROOT / "data" / "raw" / "documents").iterdir() if p.is_file()}
    rows = []
    hwp = open_hancom()
    try:
        rows = collect(docs, raw, hwp)
    finally:
        hwp.Quit()
    write(rows)


def collect(docs, raw, hwp):
    import time
    rows = []
    for _, d in docs.iterrows():
        did = d["doc_id"]
        hancom = norm((BENCH / "hancom" / f"{did}.txt").read_text(encoding="utf-8"))
        cand = candidates(did, hancom)
        t = time.time()
        pages = find_pages(hwp, raw[unicodedata.normalize("NFC", d["파일명"])], [c["phrase"] for c in cand])
        for c in cand:
            c["page"] = pages.get(norm(c["phrase"]))
            if (c["page"] is None or not c["unique"]) and c.get("kordoc_page"):
                c["page"] = c["kordoc_page"]
                c["what"] += " ※ 찾을 구절이 원본에 없거나 여러 번 나와, 쪽은 kordoc 추정값(앞뒤 몇 쪽 차이 날 수 있음)"
            c["olefile_line"] = md_line("olefile", did, c["phrase"])
            c["kordoc_line"] = md_line("kordoc", did, c["phrase"])
            if c["kind"] == "5 본문 시작":
                c["detail"] = ("olefile 제목: " + heading_lines("olefile", did, c["olefile_line"]) +
                               "\nkordoc 제목: " + heading_lines("kordoc", did, c["kordoc_line"]))
            c["result"] = ""
            c["note"] = ""
        rows += cand
        miss = sum(1 for v in pages.values() if v is None)
        print(did, len(cand), "곳", f"{time.time() - t:.0f}초", f"(원본에서 못 찾은 구절 {miss}개)" if miss else "", flush=True)
    return rows


def line(v):
    return "–" if v is None or pd.isna(v) else str(int(v))


def write(rows):
    df = pd.DataFrame(rows).sort_values(["doc_id", "page", "kind"], na_position="last")
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "review_checklist.csv", index=False, encoding="utf-8-sig")

    md = ["# 원본과 맞춰 볼 곳 (실험 2)", "",
          "- 쪽 = 한컴 화면 쪽 (문서 맨 앞부터 몇 번째 쪽). 한컴에서 찾아가기(Alt+G)로 쪽을 옮기거나, 찾기(Ctrl+F)에 '찾을 구절'을 넣으면 바로 간다.",
          "- 결과물 = `data/processed/benchmark/extract/{도구}/{문서}.md`의 줄 번호. VS Code에서 Ctrl+G로 그 줄로 간다.",
          "- 확인한 결과는 `review_checklist.csv`의 result(O·X)·note 칸에 적는다.", ""]
    for did, g in df.groupby("doc_id"):
        md += [f"## {did} ({len(g)}곳)", "", "| 쪽 | 종류 | 확인할 것 | 찾을 구절 | olefile 줄 | kordoc 줄 |", "|---|---|---|---|---|---|"]
        for _, r in g.iterrows():
            pg = "?" if pd.isna(r["page"]) else int(r["page"])
            md.append(f"| {pg} | {r['kind']} | {r['what']} | `{r['phrase'][:40]}` | {line(r['olefile_line'])} | {line(r['kordoc_line'])} |")
        details = [r for _, r in g.iterrows() if r["detail"]]
        if details:
            md.append("")
            for r in details:
                pg = "?" if pd.isna(r["page"]) else int(r["page"])
                md += [f"<details><summary>{pg}쪽 · {r['kind']} 상세</summary>", "", "```", r["detail"], "```", "</details>", ""]
        md.append("")
    (OUT / "review_checklist.md").write_text("\n".join(md), encoding="utf-8")
    print("저장:", OUT / "review_checklist.md", f"(모두 {len(df)}곳)")


if __name__ == "__main__":
    main()
