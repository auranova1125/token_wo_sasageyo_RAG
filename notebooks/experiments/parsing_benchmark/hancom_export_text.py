"""실험 문서 10개(D01~D10)를 한컴오피스 자동화로 열어 본문 텍스트를 저장한다.

정답지(answer_key.csv) 후보를 찾고, 나중에 본문 일치도를 잴 때 기준 텍스트로 쓴다.
한컴오피스는 비교 대상 도구가 아니므로, 이 텍스트로 정답지를 만들어도 olefile·kordoc 어느 쪽에도 유리하지 않다.

필요한 것 (팀 공통 환경에는 없음, 개인 컴퓨터에만):
    - Windows + 한컴오피스
    - pywin32: uv pip install pywin32   (pyproject.toml·uv.lock은 바꾸지 않음)

실행 (프로젝트 루트에서):
    uv run python notebooks/experiments/parsing_benchmark/hancom_export_text.py

결과 (RFP 내용이므로 data/ 아래에만 저장, .gitignore 대상):
    data/processed/benchmark/hancom/D01.txt ~ D10.txt   본문 텍스트 (UTF-8, 표 안 글자 포함)
    data/processed/benchmark/hancom/times.csv           문서별 처리 시간
"""
import time
import unicodedata
from pathlib import Path

import pandas as pd
import win32com.client as win32

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
BENCH = DATA / "processed" / "benchmark"
OUT = BENCH / "hancom"
OUT.mkdir(parents=True, exist_ok=True)

docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig")
raw = {unicodedata.normalize("NFC", p.name): p for p in (DATA / "raw" / "documents").iterdir() if p.is_file()}

times = []
start_all = time.time()
hwp = win32.Dispatch("HWPFrame.HwpObject")                       # 한컴은 한 번만 띄워서 10개를 차례로 처리
try:
    hwp.XHwpWindows.Item(0).Visible = False                      # 창을 띄우지 않음
    hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")   # 파일 접근 확인 창 생략
    for _, d in docs.iterrows():
        src = raw[unicodedata.normalize("NFC", d["파일명"])]
        tmp = OUT / f"{d['doc_id']}.utf16.txt"
        start = time.time()
        hwp.Open(str(src), "HWP", "forceopen:true")
        hwp.SaveAs(str(tmp), "UNICODE", "")                      # 한컴의 텍스트 저장은 UTF-16
        hwp.Clear(1)                                             # 문서를 저장하지 않고 닫기
        text = tmp.read_text(encoding="utf-16")
        (OUT / f"{d['doc_id']}.txt").write_text(text, encoding="utf-8")   # 다른 결과들과 맞춰 UTF-8로
        tmp.unlink()
        sec = round(time.time() - start, 1)
        times.append({"doc_id": d["doc_id"], "처리 시간(초)": sec, "글자 수": len(text)})
        print(f"{d['doc_id']}: {sec}초, {len(text):,}자")
finally:
    hwp.Quit()                                                   # 오류가 나도 한컴은 꼭 종료

pd.DataFrame(times).to_csv(OUT / "times.csv", index=False, encoding="utf-8-sig")
print(f"전체: {time.time() - start_all:.1f}초 (한컴 실행 포함)")
