"""규격의 source(출처)가 '채워졌나'가 아니라 '맞나'를 잰다 (다음 단계 3).

다음 단계 1(check_pipeline_spec.py)은 source 칸이 비었는지만 셌다. 여기서는 채워진 값이 원본과 맞는지 본다.

정답 기준: 한컴오피스로 hwp를 PDF로 내보낸 파일 (data/processed/benchmark/hancom/pdf/Dxx.pdf)
  - PDF의 쪽 = 한컴 화면 쪽. 쪽 아래의 "- 12 -" 같은 글자 = 인쇄 번호
  - 한 장에 두 쪽이 찍힌 문서(D05)는 왼쪽·오른쪽 반으로 나눠 두 쪽으로 센다
  - 블록 글자 일부(앞쪽 16자, 뒤쪽 16자)를 PDF 전체 글자에서 찾아 그 블록이 실제로 있는 쪽을 정한다.
    문서 안에 한 번만 나오는 조각은 그대로(유일), 여러 번 나오면 바로 앞 블록 다음 위치의 것(순서)을 쓴다
  - 이 방법이 맞는지는 사람이 한컴에서 확인한 정답지(answer_key.csv)의 쪽과 먼저 대조한다

재는 것 (블록마다, 두 도구 모두)
  1. 쪽     : page_start·page_end가 정답 쪽과 같은가, 몇 쪽 차이인가, 문서 뒤로 갈수록 밀리는가, 인쇄 번호와는 맞는가
  2. 절 제목 : 경로의 제목이 원본에 있는가, 문장을 제목으로 잡지 않았나, 마지막 제목이 블록보다 앞에 있는가,
              절 하나가 몇 쪽을 덮는가(너무 넓으면 출처로 쓸모가 없음), 두 도구의 절이 같은가
  3. 그림   : source.image가 있는가, 그 파일이 실제로 있는가
  4. 쪽 빌리기 : olefile 블록을 kordoc 블록과 글자로 짝지으면, kordoc 쪽을 빌려 olefile 출처에 쓸 수 있는가 (10-2절 방법 ②)
  5. 정답 구절 : 정답지 50곳이 두 도구에서 어떤 출처로 나오는가 (절이 맞는지는 다음 단계 5에서 사람이 O·X)

입력: data/processed/benchmark/pipeline/{olefile,kordoc}/D01~D10.json (check_pipeline_spec.py 결과)
출력 (RFP 내용이 들어가므로 .gitignore 대상인 data/ 아래):
  data/processed/benchmark/source_check/blocks.csv    블록마다 정답 쪽·도구 쪽·절 검사
  data/processed/benchmark/source_check/summary.csv   문서·도구별 지표
  data/processed/benchmark/source_check/answers.csv   정답 구절 50곳의 출처 비교 (+ 사람이 적을 칸)

실행 (프로젝트 루트에서):
    uv run python experiments/check_source_accuracy.py
    uv run python experiments/check_source_accuracy.py --make-pdf   # 없는 PDF를 한컴으로 먼저 만든다 (Windows + 한컴 + pywin32)

다음 단계 4(제목 규칙 맞추기)로 결과물이 바뀌면 check_pipeline_spec.py → 이 스크립트 순서로 다시 돌려 전후를 비교한다.
"""
import json
import re
import sys
import unicodedata
from bisect import bisect_right
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from parsing.block_text_conversion import IMG_MARK

BENCH = ROOT / "data" / "processed" / "benchmark"
PIPE = BENCH / "pipeline"
PDF = BENCH / "hancom" / "pdf"
OUT = BENCH / "source_check"
TOOLS = ["olefile", "kordoc"]
SNIP = 16            # 블록 위치를 찾을 글자 조각 길이
MIN_SNIP = 6         # 이보다 짧은 블록은 위치를 찾지 않는다 (너무 흔함)
SLACK = 3000         # '순서'로 찾을 때 바로 앞 블록보다 이만큼 앞까지는 허용 (표·글 순서가 조금 다를 수 있음)
LONG_HEADING = 50    # 제목이 이보다 길면 문장을 제목으로 잡은 것으로 의심


# ─── 글자 맞추기 ─────────────────────────────────────────────
def norm(s):
    """비교용: 호환 문자 통일(①→1 등), 그림 표시·공백·마크다운 기호·사용자 정의 문자(글머리표 그림 글자) 제거."""
    s = unicodedata.normalize("NFKC", IMG_MARK.sub("", s or ""))
    return "".join(ch for ch in s if not ch.isspace() and ch not in "|#*`" and not 0xE000 <= ord(ch) <= 0xF8FF)


def block_plain(b):
    """블록의 글자. 표는 칸 글자를 순서대로 (합친 칸이 반복된 것은 한 번만)."""
    if b["type"] == "table" and b.get("attributes", {}).get("cells"):
        out = []
        for c in sorted(b["attributes"]["cells"], key=lambda c: (c["row"], c["col"])):
            t = c.get("text") or ""
            if not out or out[-1] != t:
                out.append(t)
        return " ".join(out)
    return b.get("text") or ""


# ─── 정답 기준: 한컴 PDF ──────────────────────────────────────
DASH_NUM = re.compile(r"^[-–—]\s*(\d{1,4})\s*[-–—]$")
OTHER_NUM = re.compile(r"^(\d{1,4})(?:\s*/\s*\d{1,4})?$")


def pdf_pages(path):
    """PDF를 한컴 화면 쪽 목록으로. [{"text": 비교용 글자, "printed": 인쇄 번호 또는 None}]

    한 장에 두 쪽이 찍혔는지는 문서 단위로 정한다: 쪽 번호가 있는 장 대부분이 왼쪽·오른쪽에 번호를 하나씩 가지면
    가로로 놓인 장은 모두 두 쪽으로 나눈다 (표지·목차처럼 번호가 없는 장도 두 쪽으로 세기 위해)."""
    sheets = []
    for sheet in pymupdf.open(path):
        W, H = sheet.rect.width, sheet.rect.height
        blocks = [b for b in sheet.get_text("blocks") if b[6] == 0]
        nums = []   # (우선순위, x 가운데, y, 번호): "- 12 -" 모양을 먼저, 아래쪽 것을 먼저
        for b in blocks:
            if b[1] < H * 0.85:
                continue
            for line in b[4].splitlines():
                m, m2 = DASH_NUM.match(line.strip()), OTHER_NUM.match(line.strip())
                if m or m2:
                    nums.append((0 if m else 1, (b[0] + b[2]) / 2, -b[1], int((m or m2).group(1))))
        dash_x = [x for p, x, _, _ in nums if p == 0]
        sheets.append({"W": W, "H": H, "blocks": blocks, "nums": nums, "has_dash": bool(dash_x),
                       "two": len(dash_x) >= 2 and min(dash_x) < W / 2 < max(dash_x)})
    numbered = [s for s in sheets if s["has_dash"]]
    doc_two_up = bool(numbered) and sum(s["two"] for s in numbered) > len(numbered) / 2
    pages = []
    for s in sheets:
        W = s["W"]
        split = s["two"] or (doc_two_up and W > s["H"])
        for x0, x1 in ([(0, W / 2), (W / 2, W)] if split else [(0, W)]):
            bs = [b for b in s["blocks"] if x0 <= (b[0] + b[2]) / 2 < x1]
            cand = sorted(n for n in s["nums"] if x0 <= n[1] < x1)
            pages.append({"text": norm("".join(b[4] for b in bs)), "printed": cand[0][3] if cand else None})
    return pages


class Locator:
    """PDF 전체 글자에서 조각을 찾아 쪽 번호로 바꾼다."""

    def __init__(self, pages):
        self.pages = pages
        self.text = "".join(p["text"] for p in pages)
        self.starts, n = [], 0
        for p in pages:
            self.starts.append(n)
            n += len(p["text"])
        self.cursor = 0

    def page(self, pos):
        return bisect_right(self.starts, pos)          # 1부터

    def printed(self, page):
        return self.pages[page - 1]["printed"] if page else None

    def occurrences(self, snip, cap=60):
        out, i = [], self.text.find(snip)
        while i >= 0 and len(out) < cap:
            out.append(i)
            i = self.text.find(snip, i + 1)
        return out

    def find(self, snip):
        occ = self.occurrences(snip)
        if len(occ) == 1:
            return occ[0], "유일"
        after = [o for o in occ if o >= self.cursor - SLACK]
        return (after[0], "순서") if after else (None, None)

    def locate(self, t):
        """블록 글자 t(비교용)의 시작·끝 위치. 돌려주는 값: (시작 위치, 끝 위치, 찾은 방법)"""
        if len(t) < MIN_SNIP:
            return None, None, "짧음"
        L = min(SNIP, len(t))
        start = how = None
        for off in range(0, max(1, len(t) - L + 1), 4)[:10]:         # 앞쪽 조각부터
            pos, h = self.find(t[off:off + L])
            if pos is not None:
                start, how = pos - off, h
                break
        if start is None:
            return None, None, "못 찾음"
        end = start + len(t)
        for off in range(len(t) - L, -1, -4)[:10]:                   # 뒤쪽 조각부터
            occ = [o for o in self.occurrences(t[off:off + L]) if o >= start]
            if occ:
                end = occ[0] + L
                break
        self.cursor = max(self.cursor, start)
        return start, end, how


# ─── 블록마다 검사 ───────────────────────────────────────────
def load(tool, did):
    return json.load(open(PIPE / tool / f"{did}.json", encoding="utf-8"))


def image_exists(tool, did, name):
    folder = (BENCH / "extract" / "olefile" / "images") if tool == "olefile" else \
             (BENCH / "extract" / "kordoc" / "raw" / "images" / did)
    return (folder / name).exists() or any(folder.glob(f"**/{name}"))


def check_doc(tool, did, pages):
    loc = Locator(pages)
    heading_occ = {}
    rows, prev_page = [], None
    for i, b in enumerate(load(tool, did)["blocks"]):
        s = b.get("source", {})
        t = norm(block_plain(b))
        start, end, how = loc.locate(t)
        gt_s = loc.page(start) if start is not None else None
        gt_e = loc.page(end - 1) if start is not None else None
        if b["type"] == "image" and gt_s is None:
            gt_s, gt_e, how = prev_page, prev_page, "앞 블록 기준"
        prev_page = gt_s or prev_page
        r = {"tool": tool, "doc_id": did, "block_id": b["block_id"], "order": i, "type": b["type"],
             "part": s.get("part"), "chars": len(t), "found_by": how,
             "gt_page_start": gt_s, "gt_page_end": gt_e, "gt_printed": loc.printed(gt_s),
             "page_start": s.get("page_start"), "page_end": s.get("page_end"),
             "section": s.get("section"), "image": s.get("image")}
        # 절 제목 검사
        heads = [h for h in (s.get("section") or "").split(" > ") if h]
        r["section_depth"] = len(heads)
        if heads:
            missing, long_ = 0, 0
            for h in heads:
                nh = norm(h)
                if nh not in heading_occ:
                    heading_occ[nh] = loc.occurrences(nh, cap=200) if nh else []
                missing += not heading_occ[nh]
                long_ += len(nh) > LONG_HEADING
            r["heading_missing"] = missing
            r["heading_long"] = long_
            last = heading_occ[norm(heads[-1])]
            if start is not None and last:
                before = [o for o in last if o <= start + 50]
                r["heading_before"] = bool(before)
                r["heading_page"] = loc.page(before[-1]) if before else loc.page(last[0])
        if b["type"] == "image":
            r["image_file_ok"] = bool(s.get("image")) and image_exists(tool, did, s["image"])
        rows.append(r)
    return rows


# ─── 두 도구 짝짓기 (절 비교, 쪽 빌리기) ─────────────────────────
def sec(section):
    return section if isinstance(section, str) else ""


def last_heading(section):
    """절 경로의 마지막 제목 (비교용). olefile은 자동 번호가 빠지므로 서로 포함되면 같은 제목으로 본다."""
    return norm(section.split(" > ")[-1]) if isinstance(section, str) and section else ""


def pair_tools(df):
    rows = []
    for did, g in df.groupby("doc_id"):
        o = g[g.tool == "olefile"].sort_values("order")
        k = g[g.tool == "kordoc"].sort_values("order")
        ok_ = [norm(x)[:80] for x in o["text_key"]]
        kk_ = [norm(x)[:80] for x in k["text_key"]]
        sm = SequenceMatcher(None, ok_, kk_, autojunk=False)
        for a, bb, n in sm.get_matching_blocks():
            for j in range(n):
                ro, rk = o.iloc[a + j], k.iloc[bb + j]
                lo, lk = last_heading(ro.section), last_heading(rk.section)
                rows.append({"doc_id": did, "olefile_block": ro.block_id, "kordoc_block": rk.block_id,
                             "same_section": sec(ro.section) == sec(rk.section),
                             "same_last_heading": bool(lo and lk and (lo in lk or lk in lo)),
                             "olefile_section": ro.section, "kordoc_section": rk.section,
                             "borrowed_page": rk.page_start, "gt_page_start": ro.gt_page_start})
    return pd.DataFrame(rows)


# ─── 정답 구절 50곳 ─────────────────────────────────────────
def answers(df):
    key = pd.read_csv(BENCH / "answer_key.csv", encoding="utf-8-sig")
    out = []
    for _, a in key.iterrows():
        targets = [norm(x) for x in str(a["answer_norm"]).split(";") if norm(x)] + [norm(str(a["search_word"]))]
        r = {"doc_id": a["doc_id"], "item": a["item"], "answer": a["answer"], "key_page": a["page"]}
        for tool in TOOLS:
            g = df[(df.tool == tool) & (df.doc_id == a["doc_id"])].sort_values("order")
            hit = None
            for tg in targets:
                m = g[g["norm_text"].str.contains(tg, regex=False)] if tg else g.iloc[0:0]
                if len(m):
                    hit = m.iloc[0]
                    break
            r[f"{tool}_section"] = hit.section if hit is not None else "(구절 못 찾음)"
            r[f"{tool}_page"] = hit.page_start if hit is not None else None
            if tool == "olefile":
                r["gt_page"] = hit.gt_page_start if hit is not None else None
                r["gt_printed"] = hit.gt_printed if hit is not None else None
        r["olefile_section_ok"] = ""     # 다음 단계 5에서 사람이 O·X
        r["kordoc_section_ok"] = ""
        out.append(r)
    return pd.DataFrame(out)


# ─── 집계 ──────────────────────────────────────────────────
def pct(x):
    return None if pd.isna(x) else round(100 * x, 1)


def summarize(df, pairs):
    rows = []
    for (tool, did), g in list(df.groupby(["tool", "doc_id"])) + [((t, "합계"), df[df.tool == t]) for t in TOOLS]:
        body = g[g.part == "body"]
        f = body[body.gt_page_start.notna()]
        has_p = f[f.page_start.notna()]
        err = (has_p.page_start - has_p.gt_page_start)
        err_e = (has_p.page_end - has_p.gt_page_end)
        third = pd.qcut(has_p["order"], 3, labels=["앞", "가운데", "뒤"]) if len(has_p) >= 3 else None
        hs = body[body.section_depth > 0]
        sec_span = f[f.section.notna()].groupby("section").gt_page_start.agg(lambda x: x.max() - x.min() + 1)
        img = g[g.type == "image"]
        r = {"tool": tool, "doc_id": did, "본문 블록": len(body),
             "정답 쪽 찾음 %": pct(len(f) / len(body)) if len(body) else None,
             "쪽 있음 %": pct(body.page_start.notna().mean()),
             "쪽 정확 %": pct((err == 0).mean()) if len(err) else None,
             "쪽 ±1 %": pct((err.abs() <= 1).mean()) if len(err) else None,
             "쪽 ±2 %": pct((err.abs() <= 2).mean()) if len(err) else None,
             "쪽 평균 차이": round(err.mean(), 2) if len(err) else None,
             "쪽 최대 차이": int(err.abs().max()) if len(err) else None,
             "끝쪽 정확 %": pct((err_e == 0).mean()) if len(err_e) else None,
             "인쇄 번호와 같음 %": pct((has_p.page_start == has_p.gt_printed).mean()) if len(has_p) else None,
             "절 있음 %": pct(len(hs) / len(body)) if len(body) else None,
             "절 깊이 평균": round(hs.section_depth.mean(), 2) if len(hs) else None,
             "원본에 없는 제목 포함 %": pct((hs.heading_missing > 0).mean()) if len(hs) else None,
             "문장 같은 제목 포함 %": pct((hs.heading_long > 0).mean()) if len(hs) else None,
             "마지막 제목이 블록 앞 %": pct(hs.heading_before.dropna().astype(bool).mean()) if len(hs) else None,
             "절 수": int(body.section.nunique()),
             "절당 쪽 (중앙값)": float(sec_span.median()) if len(sec_span) else None,
             "절당 쪽 (최대)": int(sec_span.max()) if len(sec_span) else None,
             "10쪽 넘는 절의 블록 %": pct(f.section.map(sec_span).gt(10).mean()) if len(sec_span) else None,
             "그림 블록": len(img),
             "그림 파일 있음 %": pct(img.image_file_ok.astype(bool).mean()) if len(img) else None}
        if third is not None:
            for lab in ["앞", "가운데", "뒤"]:
                e = err[third == lab]
                r[f"쪽 평균 차이 ({lab} 1/3)"] = round(e.mean(), 2) if len(e) else None
        if tool == "olefile":
            p = pairs if did == "합계" else pairs[pairs.doc_id == did]
            bp = p[p.gt_page_start.notna() & p.borrowed_page.notna()]
            r["kordoc과 짝지은 블록 %"] = pct(len(p) / len(g)) if len(g) else None
            r["빌린 쪽 정확 %"] = pct((bp.borrowed_page == bp.gt_page_start).mean()) if len(bp) else None
            r["빌린 쪽 ±1 %"] = pct(((bp.borrowed_page - bp.gt_page_start).abs() <= 1).mean()) if len(bp) else None
            r["두 도구 절 경로 같음 %"] = pct(p.same_section.mean()) if len(p) else None
            r["두 도구 마지막 제목 같음 %"] = pct(p.same_last_heading.mean()) if len(p) else None
        rows.append(r)
    return pd.DataFrame(rows)


# ─── PDF 만들기 (한컴, 선택) ──────────────────────────────────
def make_pdfs(dids):
    import win32com.client as win32
    docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig").set_index("doc_id")
    raw = {unicodedata.normalize("NFC", p.name): p for p in (ROOT / "data" / "raw" / "documents").iterdir() if p.is_file()}
    hwp = win32.Dispatch("HWPFrame.HwpObject")
    try:
        hwp.XHwpWindows.Item(0).Visible = False
        hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
        for did in dids:
            src = raw[unicodedata.normalize("NFC", docs.loc[did, "파일명"])].resolve()   # 한컴은 절대 경로만 연다
            out = (PDF / f"{did}.pdf").resolve()
            if not hwp.Open(str(src), "HWP", "forceopen:true"):
                print(did, "열기 실패")
                continue
            hwp.SaveAs(str(out), "PDF", "")
            hwp.Clear(1)
            print(did, "PDF 저장", len(pymupdf.open(out)), "쪽")
    finally:
        hwp.Quit()


def check_method(df):
    """정답 쪽 찾는 방법 검증: 사람이 한컴에서 확인한 정답지 쪽과 비교."""
    a = answers(df)
    v = a[a.key_page.notna() & a.gt_page.notna()]
    same = (v.key_page.astype(int) == v.gt_page.astype(int))
    print(f"[방법 검증] 정답지 쪽과 PDF로 찾은 쪽이 같음: {same.sum()}/{len(v)}")
    for _, r in v[~same].iterrows():
        print(f"   다름: {r.doc_id} {r['item']} 정답지 {int(r.key_page)}쪽, PDF {int(r.gt_page)}쪽")
    return a


def main():
    dids = [f"D{i:02d}" for i in range(1, 11)]
    PDF.mkdir(parents=True, exist_ok=True)
    missing = [d for d in dids if not (PDF / f"{d}.pdf").exists()]
    if missing and "--make-pdf" in sys.argv:
        make_pdfs(missing)
        missing = [d for d in dids if not (PDF / f"{d}.pdf").exists()]
    if missing:
        print("PDF 없음 (건너뜀, --make-pdf로 만들 수 있음):", missing)
    rows = []
    for did in [d for d in dids if d not in missing]:
        pages = pdf_pages(PDF / f"{did}.pdf")
        for tool in TOOLS:
            rows += check_doc(tool, did, pages)
        print(did, len(pages), "쪽", "(한 장에 두 쪽)" if len(pages) > len(pymupdf.open(PDF / f"{did}.pdf")) else "",
              "인쇄 번호 있는 쪽", sum(p["printed"] is not None for p in pages), flush=True)
    df = pd.DataFrame(rows)
    texts = {(t, d): {b["block_id"]: block_plain(b) for b in load(t, d)["blocks"]} for t, d in set(zip(df.tool, df.doc_id))}
    df["text_key"] = [texts[(t, d)][b] for t, d, b in zip(df.tool, df.doc_id, df.block_id)]
    df["norm_text"] = df.text_key.map(norm)
    pairs = pair_tools(df)
    a = check_method(df)
    summ = summarize(df, pairs)

    OUT.mkdir(parents=True, exist_ok=True)
    df.drop(columns=["text_key", "norm_text"]).to_csv(OUT / "blocks.csv", index=False, encoding="utf-8-sig")
    summ.to_csv(OUT / "summary.csv", index=False, encoding="utf-8-sig")
    a.to_csv(OUT / "answers.csv", index=False, encoding="utf-8-sig")
    pairs.to_csv(OUT / "pairs.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 50)
    print(summ[summ.doc_id == "합계"].set_index("tool").T.to_string())
    print("저장:", OUT)


if __name__ == "__main__":
    main()
