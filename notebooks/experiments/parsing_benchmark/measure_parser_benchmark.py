"""파싱 도구 비교(실험 2)의 채점·측정. 계획서 5절 지표를 채운다.

  score  정답지(answer_key.csv)의 olefile·kordoc 칸 채우기
         answer_norm(공백 뺀 정답 구절, ';'로 여러 조각)이 추출 마크다운(공백 뺌)에 모두 있으면 O.
         없으면 빈칸으로 두고 화면에 알려 준다 → 사람이 원문을 보고 △/X를 적는다.
         answer_norm이 빈 줄(채점 제외)은 건드리지 않는다.
  speed  실험 문서 10개 × 도구 2개 × 3번. 한 번마다 새 프로세스로 돌려
         추출 시간(프로세스 안에서 잰 값), 전체 시간(파이썬 시작 포함), 최대 메모리를 잰다.
         메모리는 kordoc이 띄우는 Node.js 같은 자식 프로세스까지 더한 값이다.
  full   중복 뺀 hwp 94개 전체를 도구별로 한 번씩 돌린다. 실패·시간 초과 문서 수와 총 시간을 센다.
  tokens 추출 마크다운의 토큰 수(tiktoken cl100k_base). speed·full 뒤에 자동으로도 센다.

출력 (모두 RFP 내용이라 .gitignore 대상인 data/ 아래):
  data/processed/benchmark/answer_key.csv                 olefile·kordoc 칸
  data/processed/benchmark/measure/speed_runs.csv         한 번 돌릴 때마다 한 줄
  data/processed/benchmark/measure/speed_summary.csv      문서×도구 평균 + 토큰 수
  data/processed/benchmark/measure/full94_runs.csv        94개 × 도구
  data/processed/benchmark/measure/full94_summary.csv     도구별 합계

실행 (프로젝트 루트에서):
    uv run python notebooks/experiments/parsing_benchmark/measure_parser_benchmark.py score
    uv run python notebooks/experiments/parsing_benchmark/measure_parser_benchmark.py speed
    uv run python notebooks/experiments/parsing_benchmark/measure_parser_benchmark.py full [olefile|kordoc]
"""
import json
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BENCH = ROOT / "data" / "processed" / "benchmark"
MEASURE = BENCH / "measure"
TOOLS = ["olefile", "kordoc"]
TIMEOUT = 600  # 문서 하나에 이보다 오래 걸리면 시간 초과로 센다


def nfc(s):
    return unicodedata.normalize("NFC", s)


def raw_files():
    return {nfc(p.name): p for p in (ROOT / "data" / "raw" / "documents").iterdir() if p.is_file()}


# ---------------------------------------------------------------- worker
def worker(tool, src, doc_id, out_dir):
    """자식 프로세스에서 문서 하나를 추출하고 결과를 JSON 한 줄로 출력한다.
    run_parser_benchmark.py와 같은 순서(추출 → inspect_blocks)다."""
    sys.path.insert(0, str(ROOT))
    t0 = time.perf_counter()
    from src.parsing.inspection.output import inspect_blocks
    from src.parsing.postprocessing.heading_rules import detect_headings, toc_headings

    def heading_fn(blocks):   # 두 도구 모두 목차 + 번호 모양 규칙 (2026-12-18 회의 결정)
        return toc_headings(blocks, detect_headings)

    out = Path(out_dir) / tool
    if tool == "olefile":
        from src.parsing.extractors.olefile.extractor import extract_olefile
        blocks = extract_olefile(Path(src), out / "images", doc_id)
        md, s = inspect_blocks(blocks, doc_id, out, tool, heading_fn=heading_fn, image_dir=out / "images")
    else:
        from src.parsing.extractors.kordoc_extractor import extract_with_kordoc
        blocks, _ = extract_with_kordoc(Path(src), doc_id, out / "raw")
        md, s = inspect_blocks(blocks, doc_id, out, tool, heading_fn=heading_fn, image_dir=out / "raw" / "images" / doc_id)
    print(json.dumps({"sec_inside": round(time.perf_counter() - t0, 3), "md_chars": len(md),
                      "tables": sum(s["table_kinds"].values())}))


def run_once(tool, src, doc_id, out_dir):
    """새 프로세스로 worker를 돌리며 프로세스 묶음의 메모리(RSS 합)를 0.02초마다 재서 최댓값을 남긴다."""
    import psutil
    cmd = [sys.executable, str(Path(__file__).resolve()), "worker", tool, str(src), doc_id, str(out_dir)]
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc, peak, timed_out = psutil.Process(p.pid), 0, False
    while p.poll() is None:
        try:
            rss = proc.memory_info().rss
            for c in proc.children(recursive=True):
                try:
                    rss += c.memory_info().rss
                except psutil.Error:
                    pass
            peak = max(peak, rss)
        except psutil.Error:
            pass
        if time.perf_counter() - t0 > TIMEOUT:
            for c in proc.children(recursive=True):
                c.kill()
            p.kill()
            timed_out = True
            break
        time.sleep(0.02)
    out, err = p.communicate()
    wall = time.perf_counter() - t0
    row = {"doc_id": doc_id, "tool": tool, "ok": False, "timeout": timed_out, "sec_wall": round(wall, 3),
           "peak_mb": round(peak / 2**20, 1), "sec_inside": None, "md_chars": None, "tables": None, "error": ""}
    lines = out.decode("utf-8", "replace").strip().splitlines()
    if p.returncode == 0 and lines:
        try:
            row.update(json.loads(lines[-1]), ok=True)
        except json.JSONDecodeError:
            row["error"] = "worker 출력 해석 실패"
    if not row["ok"] and not row["error"]:
        tail = err.decode("utf-8", "replace").strip().splitlines()
        row["error"] = "시간 초과" if timed_out else (tail[-1][:200] if tail else f"exit {p.returncode}")
    return row


# ---------------------------------------------------------------- tokens
def count_tokens(md_path):
    import tiktoken
    enc = count_tokens.enc = getattr(count_tokens, "enc", None) or tiktoken.get_encoding("cl100k_base")
    return len(enc.encode(md_path.read_text(encoding="utf-8")))


# ---------------------------------------------------------------- score
def score():
    """정답 구절이 마크다운에 들어 있는지 자동으로 본다. 찾은 칸만 O, 못 찾은 칸은 사람 몫으로 남긴다."""
    import pandas as pd
    key = pd.read_csv(BENCH / "answer_key.csv", encoding="utf-8-sig", dtype=str).fillna("")
    misses = []
    for tool in TOOLS:
        mds = {}
        for i, r in key.iterrows():
            if not r["answer_norm"]:
                continue  # 채점 제외 줄
            if r["doc_id"] not in mds:
                p = BENCH / "extract" / tool / f"{r['doc_id']}.md"
                mds[r["doc_id"]] = re.sub(r"\s+", "", p.read_text(encoding="utf-8")) if p.exists() else None
            md = mds[r["doc_id"]]
            parts = [x for x in r["answer_norm"].split(";") if x]
            if md is not None and all(x in md for x in parts):
                key.at[i, tool] = "O"
            elif key.at[i, tool] == "O":  # 예전 O가 이제 안 맞으면 지워서 다시 보게 한다
                key.at[i, tool] = ""
            if key.at[i, tool] == "":
                misses.append((tool, r["doc_id"], r["item"]))
    key.to_csv(BENCH / "answer_key.csv", index=False, encoding="utf-8-sig")
    graded = key[key["answer_norm"] != ""]
    for tool in TOOLS:
        print(f"{tool:8s} O {(graded[tool] == 'O').sum()}/{len(graded)}")
    print(f"채점 제외 {len(key) - len(graded)}줄")
    for m in misses:
        print("  사람 확인 필요:", *m)


# ---------------------------------------------------------------- speed
def speed(repeat=3):
    import pandas as pd
    docs = pd.read_csv(BENCH / "doc_selection.csv", encoding="utf-8-sig")
    raw, rows = raw_files(), []
    tmp = MEASURE / "tmp"
    for _, d in docs.iterrows():
        src = raw[nfc(d["파일명"])]
        for tool in TOOLS:
            for k in range(1, repeat + 1):
                r = run_once(tool, src, d["doc_id"], tmp)
                r["run"] = k
                rows.append(r)
                print(f"{d['doc_id']} {tool:8s} #{k} 안 {r['sec_inside']}초 전체 {r['sec_wall']}초 "
                      f"{r['peak_mb']}MB {'' if r['ok'] else r['error']}", flush=True)
    runs = pd.DataFrame(rows)
    MEASURE.mkdir(parents=True, exist_ok=True)
    runs.to_csv(MEASURE / "speed_runs.csv", index=False, encoding="utf-8-sig")
    summ = (runs[runs["ok"]].groupby(["doc_id", "tool"])
            .agg(sec_inside=("sec_inside", "mean"), sec_inside_sd=("sec_inside", "std"),
                 sec_wall=("sec_wall", "mean"), peak_mb=("peak_mb", "max"), md_chars=("md_chars", "first"))
            .round(3).reset_index())
    summ["tokens"] = [count_tokens(BENCH / "extract" / t / f"{d}.md") for d, t in zip(summ["doc_id"], summ["tool"])]
    summ.to_csv(MEASURE / "speed_summary.csv", index=False, encoding="utf-8-sig")
    print(summ.groupby("tool")[["sec_inside", "sec_wall", "peak_mb", "tokens"]].agg(["mean", "max"]).round(2))


# ---------------------------------------------------------------- full
def full(tools):
    import pandas as pd
    stats = pd.read_csv(BENCH / "doc_table_stats.csv", encoding="utf-8-sig")
    raw = raw_files()
    out_dir = MEASURE / "full94"
    path = MEASURE / "full94_runs.csv"
    old = pd.read_csv(path, encoding="utf-8-sig") if path.exists() else pd.DataFrame()
    if len(old):
        old = old[~old["tool"].isin(tools)]  # 다시 돌리는 도구 줄만 새로 쓴다
    rows = []
    for tool in tools:
        t0 = time.perf_counter()
        for i, name in enumerate(stats["파일명"]):
            did = f"F{int(stats['행'].iloc[i]):03d}"
            r = run_once(tool, raw[nfc(name)], did, out_dir)
            r["file_name"] = name
            if r["ok"]:
                r["tokens"] = count_tokens(out_dir / tool / f"{did}.md")
            rows.append(r)
            print(f"{tool} {i + 1:2d}/{len(stats)} {did} {r['sec_wall']:6.1f}초 {r['peak_mb']}MB "
                  f"{'' if r['ok'] else '실패: ' + r['error']}", flush=True)
        print(f"{tool} 94개 총 {time.perf_counter() - t0:.0f}초", flush=True)
    runs = pd.concat([old, pd.DataFrame(rows)], ignore_index=True)
    runs.to_csv(path, index=False, encoding="utf-8-sig")
    summ = runs.groupby("tool").agg(
        docs=("doc_id", "count"), ok=("ok", "sum"), timeout=("timeout", "sum"),
        sec_wall_total=("sec_wall", "sum"), sec_wall_mean=("sec_wall", "mean"), sec_wall_max=("sec_wall", "max"),
        peak_mb_max=("peak_mb", "max"), tokens_total=("tokens", "sum"), tokens_mean=("tokens", "mean")).round(2)
    summ["failed"] = summ["docs"] - summ["ok"]
    summ.to_csv(MEASURE / "full94_summary.csv", encoding="utf-8-sig")
    print(summ.T)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "worker":
        worker(*sys.argv[2:6])
    elif cmd == "score":
        score()
    elif cmd == "speed":
        speed()
    elif cmd == "full":
        full(sys.argv[2:] or TOOLS)
    else:
        print(__doc__)
