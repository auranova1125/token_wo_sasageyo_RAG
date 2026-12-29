"""정답지(answer_key.csv) 후보를 자동으로 채운다. 사람이 한컴오피스로 원본과 대조해 확정해야 한다.

입력: data/processed/benchmark/hancom/D01.txt ~ D10.txt (notebooks/experiments/parsing_benchmark/hancom_export_text.py 결과)
출력: data/processed/benchmark/answer_key.csv  (10문서 × 5항목 = 50줄, RFP 내용이므로 .gitignore 대상)

- 항목마다 '이름 : 값' 형태의 줄을 우선순위 순서로 찾아 첫 번째 것을 후보로 쓴다.
  표 안에 있어 '이름' 다음 줄에 값이 오는 경우도 찾는다.
- note 열에 [자동 후보·미확인] 표시와 앞뒤 문맥을 남긴다. 사람이 확인한 줄은 이 표시를 지운다.
- 이미 answer_key.csv가 있으면 덮어쓰지 않는다 (사람이 채운 내용 보호). 다시 만들려면 --force.

실행 (프로젝트 루트에서):
    uv run python notebooks/experiments/parsing_benchmark/build_answer_key_candidates.py
"""
import re
import sys
import unicodedata
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BENCH = ROOT / "data" / "processed" / "benchmark"
OUT = BENCH / "answer_key.csv"

if OUT.exists() and "--force" not in sys.argv:
    sys.exit(f"{OUT} 가 이미 있어 멈춤 (사람이 채운 내용 보호). 다시 만들려면 --force")

SEP = r"\s*[:：]\s*"
# 줄 앞 기호·번호: 〇 ❍ ◦ □ - · ㅇ, '가.' '1)' 등 (공백 포함 최대 10자)
PREFIX = r"^[\s\W_ㅇ〇]{0,10}(?:[가-하]|\d{1,2})?[.)]?\s*"
# 항목별 찾을 이름. 여러 이름이 맞으면 문서에서 가장 앞에 나온 줄(대개 사업 개요)을 쓴다
LABELS = {
    "사업명": [r"사\s*업\s*명", r"용\s*역\s*명", r"과\s*업\s*명", r"건\s*명"],
    "사업 예산": [r"사\s*업\s*예\s*산", r"용\s*역\s*예\s*산", r"소\s*요\s*예\s*산", r"배\s*정\s*예\s*산",
                r"사\s*업\s*비", r"사\s*업\s*금\s*액", r"추\s*정\s*가\s*격", r"예\s*정\s*가\s*격"],
    "사업 기간": [r"사\s*업\s*기\s*간", r"용\s*역\s*기\s*간", r"과\s*업\s*(?:수\s*행\s*)?기\s*간",
                r"계\s*약\s*기\s*간", r"수\s*행\s*기\s*간"],
}
SUBMIT_HEAD = re.compile(r"제\s*출\s*(방\s*법|방\s*식|요\s*령|장\s*소)")
SUBMIT_HOW = re.compile(r"전자\s*(입찰|제출|조달)|나라장터|e-?발주|직접\s*방문|방문\s*제출|직접\s*제출|우편|온라인\s*제출|이메일|e-?mail", re.IGNORECASE)


def looks_empty(val):
    """'20  년  월  일 ~' 같은 빈 서식이나 기호뿐인 값은 후보에서 뺀다."""
    return re.sub(r"[\s\W_]|20|년|월|일", "", val) == ""
SCORE_BOTH = re.compile(r"기술[^\n]{0,20}?(\d{2})\s*(?:%|점|％)[^\n]{0,40}?가격[^\n]{0,20}?(\d{1,2})\s*(?:%|점|％)")
SCORE_PRICE = re.compile(r"(?:입찰\s*)?가격\s*평가[^\n\d]{0,12}(\d{1,2})\s*(?:%|점|％)")


def context(lines, i, before=1, after=2):
    return " ⏎ ".join(l.strip() for l in lines[max(0, i - before): i + after + 1] if l.strip())[:300]


def find_label(lines, patterns):
    """'이름 : 값' 또는 '(이름) 값' 줄 중 문서에서 가장 앞의 것을 찾는다.
    없으면 '이름' 혼자 있는 줄의 다음 줄(표 칸)을 값으로 본다."""
    hits = []
    for pat in patterns:
        word = re.sub(r"\\s\*|\(\?:|\)\?|\(|\)", "", pat)
        forms = [re.compile(rf"{PREFIX}{pat}{SEP}(?P<val>.+)$"),
                 re.compile(rf"{PREFIX}\(\s*{pat}\s*\)\s*(?P<val>.+)$")]
        for rx in forms:
            for i, l in enumerate(lines):
                m = rx.match(l)
                if m and not looks_empty(m.group("val")):
                    hits.append((i, m.group("val").strip(), word))
                    break
    if hits:
        i, val, word = min(hits)
        return val, i, word
    for pat in patterns:
        rx = re.compile(rf"^\s*{pat}\s*$")
        for i, l in enumerate(lines):
            if rx.match(l):
                nxt = next((j for j in range(i + 1, min(i + 4, len(lines))) if lines[j].strip()), None)
                if nxt is not None:
                    return lines[nxt].strip(), i, re.sub(r"\\s\*|\(|\)|\?", "", pat) + " (표)"
    return "", None, ""


def won(text):
    """금액 글자를 원 단위 숫자로. 확실하지 않으면 빈칸."""
    t = text.replace(" ", "")
    m = re.search(r"([\d,]{4,})원", t)
    if m:
        return m.group(1).replace(",", "")
    m = re.search(r"([\d,.]+)천원", t)
    if m:
        return str(int(float(m.group(1).replace(",", "")) * 1_000))
    m = re.search(r"([\d,.]+)백만원", t)
    if m:
        return str(int(float(m.group(1).replace(",", "")) * 1_000_000))
    m = re.search(r"([\d,.]+)천만원", t)
    if m:
        return str(int(float(m.group(1).replace(",", "")) * 10_000_000))
    m = re.search(r"([\d,.]+)억원", t)
    if m:
        return str(int(float(m.group(1).replace(",", "")) * 100_000_000))
    return ""


meta = pd.read_csv(ROOT / "data" / "raw" / "data_list.csv", encoding="utf-8-sig")
meta["파일명"] = meta["파일명"].map(lambda s: unicodedata.normalize("NFC", s))
docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig")

rows = []
for _, d in docs.iterrows():
    lines = (BENCH / "hancom" / f"{d['doc_id']}.txt").read_text(encoding="utf-8").splitlines()
    m_row = meta[meta["파일명"] == unicodedata.normalize("NFC", d["파일명"])].iloc[0]
    base = {"doc_id": d["doc_id"], "file_name": d["파일명"]}

    for item in ("사업명", "사업 예산", "사업 기간"):
        ans, i, word = find_label(lines, LABELS[item])
        note = "[자동 후보·미확인] " + (f"문맥: {context(lines, i)}" if i is not None else "후보 못 찾음")
        norm = won(ans) if item == "사업 예산" else re.sub(r"\s+", "", ans)
        if item == "사업 예산" and pd.notna(m_row["사업 금액"]):
            note += f" | 참고(data_list 사업 금액): {int(m_row['사업 금액']):,}원"
        rows.append({**base, "item": item, "answer": ans, "answer_norm": norm, "search_word": word, "note": note})

    # 제출 방식: '제출 방법' 제목 아래 몇 줄에서 전자입찰·방문 등 표현을 찾는다
    ans, hit, word = "", None, ""
    for i, l in enumerate(lines):
        if SUBMIT_HEAD.search(l):
            for j in range(i, min(i + 15, len(lines))):
                if SUBMIT_HOW.search(lines[j]):
                    ans, hit, word = lines[j].strip(), j, SUBMIT_HEAD.search(l).group(0)
                    break
        if hit is not None:
            break
    rows.append({**base, "item": "제출 방식", "answer": ans,
                 "answer_norm": ", ".join(sorted({m.group(0).replace(" ", "") for m in SUBMIT_HOW.finditer(ans)})),
                 "search_word": word,
                 "note": "[자동 후보·미확인] " + (f"문맥: {context(lines, hit, 2, 2)}" if hit is not None else "후보 못 찾음")})

    # 평가 배점: 기술 : 가격 비율
    ans, hit, norm, word = "", None, "", ""
    for i, l in enumerate(lines):
        m = SCORE_BOTH.search(l)
        if m and int(m.group(1)) + int(m.group(2)) == 100:
            ans, hit, norm, word = l.strip(), i, f"{m.group(1)}:{m.group(2)}", "기술·가격 평가"
            break
    if hit is None:
        for i, l in enumerate(lines):
            m = SCORE_PRICE.search(l)
            if m:
                p = int(m.group(1))
                ans, hit, norm, word = l.strip(), i, f"{100 - p}:{p}", "가격평가 (기술은 100에서 뺀 값)"
                break
    rows.append({**base, "item": "평가 배점", "answer": ans, "answer_norm": norm, "search_word": word,
                 "note": "[자동 후보·미확인] 기술:가격 비율 " + (f"문맥: {context(lines, hit)}" if hit is not None else "후보 못 찾음")})

cols = ["doc_id", "file_name", "item", "answer", "answer_norm", "location", "page", "search_word",
        "olefile", "kordoc", "note"]
key = pd.DataFrame(rows).reindex(columns=cols)
key.to_csv(OUT, index=False, encoding="utf-8-sig")
print(f"저장: {OUT} ({len(key)}줄)")
print("후보 못 찾은 칸:", (key["answer"].fillna("") == "").sum(), "/", len(key))
