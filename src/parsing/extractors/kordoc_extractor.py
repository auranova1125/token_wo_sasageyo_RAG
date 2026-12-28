"""kordoc 추출 (보완판). 계획서 3-1·3-3절의 kordoc 보완점을 그대로 구현한다.

- 글·표: `kordoc --format json --keep-layout-tables --keep-empty-cols` (표 구조를 최대한 그대로 받기)
- 칸 배경색·테두리: kordoc JSON에는 없으므로 `kordoc to-hwpx`로 HWPX를 한 번 더 만들어 XML에서 읽는다
- 두 결과의 짝짓기: kordoc 표의 sourceId("t12")가 원본 문서의 12번째 표라서, HWPX의 12번째 <hp:tbl>과 번호로 맞춘다.
  kordoc이 쓸모없는 행·열을 지워 표 크기가 다르면, HWPX에서 칸이 시작되는 행·열로 다시 맞춘다 (size_remapped).
  그래도 안 맞으면 색을 붙이지 않고 size_mismatch로 기록한다
- 표 안의 표: 칸 안 blocks에 들어 있는 표를 꺼내 따로 둔다 (칸 글자에는 [표 12-1] 표시만)
- 쪽: kordoc이 주는 pageNumber(조판 정보로 추정한 쪽)를 블록마다 남긴다. 한컴 화면 쪽과 다를 수 있다
- 보완 과정 기록(3-3절): 변환 횟수·시간, 짝짓기 실패 수를 log로 돌려준다

이후의 공통 정리(합친 칸 반복·표 종류·막대·표지/목차·마크다운)는 common_rules.finalize()가 맡는다.
"""

import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

NODE_DIR = r"C:\Program Files\nodejs"
NPM_DIR = os.path.expandvars(r"%APPDATA%\npm")
JSON_FLAGS = [
    "--format",
    "json",
    "--keep-layout-tables",  # 꾸미기용 표도 표로 받는다 (표 종류 판단은 공통 규칙이 함)
    "--keep-empty-cols",  # 오른쪽 끝 빈 열을 지우지 않는다 (막대만 있는 열 보존)
    "--image-refs",
]  # 그림은 파일로 저장하고 JSON에는 파일 이름만


def kordoc_env():
    """kordoc 실행 환경. 외부 연결을 모두 막고(비밀유지), 한컴오피스로 대신 읽는 기능도 끈다
    (kordoc 자체 실력만 비교하기 위해)."""
    exe = shutil.which("kordoc", path=NPM_DIR) or shutil.which("kordoc")
    if not exe:
        raise FileNotFoundError("kordoc를 찾을 수 없음: npm install -g kordoc")
    env = {
        **os.environ,
        "PATH": NODE_DIR
        + os.pathsep
        + NPM_DIR
        + os.pathsep
        + os.environ.get("PATH", ""),
        "KORDOC_OFFLINE": "1",
        "KORDOC_NO_HANCOM": "1",
    }
    return exe, env


def run_kordoc(src, raw_dir, doc_id):
    """[변환 1/2] kordoc JSON 만들기. 돌려주는 값: (JSON, 걸린 초)"""
    exe, env = kordoc_env()
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    out = raw_dir / f"{doc_id}.json"
    t = time.time()
    r = subprocess.run(
        [exe, str(src), "-o", str(out), *JSON_FLAGS, "--silent"],
        check=False,
        capture_output=True,
        env=env,
    )
    sec = time.time() - t
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(f"kordoc 실패: {r.stderr.decode('utf-8', 'ignore')[-300:]}")
    return json.loads(out.read_text(encoding="utf-8")), sec


def run_to_hwpx(src, raw_dir, doc_id):
    """[변환 2/2] kordoc to-hwpx로 HWPX 만들기 (칸 배경색을 얻으려고 한 번 더 변환). 돌려주는 값: (경로, 걸린 초)"""
    exe, env = kordoc_env()
    out = Path(raw_dir) / f"{doc_id}.hwpx"
    t = time.time()
    r = subprocess.run(
        [exe, "to-hwpx", str(src), "-o", str(out)],
        check=False,
        capture_output=True,
        env=env,
    )
    sec = time.time() - t
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(
            f"kordoc to-hwpx 실패: {r.stderr.decode('utf-8', 'ignore')[-300:]}"
        )
    return out, sec


def local(tag):
    return tag.rsplit("}", 1)[-1]


def read_hwpx_tables(hwpx):
    """[칸 색 읽기] HWPX에서 표마다 칸의 배경색·테두리를 읽는다.

    - Contents/header.xml: <borderFill id>마다 네 방향 테두리(type="NONE"이면 안 보임)와
      배경색(<winBrush faceColor="#0A83FE">, "none"이면 색 없음)
    - Contents/section*.xml: 문서 순서대로 <tbl>을 모으고, 칸(<tc>)마다 borderFillIDRef와 위치(cellAddr)를 읽는다
    돌려주는 값: [{"rows", "cols", "cells": {(행, 열): {"bg", "borders"}}}, ...]  (원본 표 순서)
    """
    z = zipfile.ZipFile(hwpx)
    fills = {}
    head = ET.fromstring(z.read("Contents/header.xml"))
    for bf in head.iter():
        if local(bf.tag) != "borderFill":
            continue
        borders, bg = [], None
        for side in ("leftBorder", "rightBorder", "topBorder", "bottomBorder"):
            el = next((e for e in bf if local(e.tag) == side), None)
            borders.append(el is not None and el.get("type", "NONE") != "NONE")
        brush = next((e for e in bf.iter() if local(e.tag) == "winBrush"), None)
        if brush is not None and brush.get("faceColor", "none").lower() != "none":
            bg = brush.get("faceColor").upper()
        fills[bf.get("id")] = {"bg": bg, "borders": borders}

    tables = []
    names = sorted(
        (n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)),
        key=lambda n: int(re.findall(r"\d+", n)[-1]),
    )
    for name in names:
        for tbl in ET.fromstring(z.read(name)).iter():
            if local(tbl.tag) != "tbl":
                continue
            cells = {}
            for tr in (e for e in tbl if local(e.tag) == "tr"):
                for tc in (e for e in tr if local(e.tag) == "tc"):
                    addr = next((e for e in tc if local(e.tag) == "cellAddr"), None)
                    if addr is None:
                        continue
                    cells[(int(addr.get("rowAddr")), int(addr.get("colAddr")))] = (
                        fills.get(
                            tc.get("borderFillIDRef"), {"bg": None, "borders": None}
                        )
                    )
            tables.append(
                {
                    "rows": int(tbl.get("rowCnt", 0)),
                    "cols": int(tbl.get("colCnt", 0)),
                    "cells": cells,
                }
            )
    return tables


def convert_table(tb, tid, parent, hwpx_tables, log, out):
    """[표 변환] kordoc 표 하나를 공통 형식으로 바꾸고, HWPX 칸 색을 붙이고, 표 안의 표를 따로 꺼낸다.

    kordoc 표는 칸 격자 전체를 주고, 합친 칸은 시작 칸에만 rowSpan/colSpan이 있으며 덮인 자리는 빈 칸으로 채워져 있다.
    → 덮인 자리를 건너뛰며 시작 칸만 모은다.
    """
    t = tb["table"]
    src, row_map, col_map = None, None, None
    m = re.fullmatch(r"t(\d+)", str(t.get("sourceId", "")))
    if m and int(m.group(1)) <= len(hwpx_tables):
        src = hwpx_tables[int(m.group(1)) - 1]
        row_map, col_map = list(range(t["rows"])), list(range(t["cols"]))
        if (src["rows"], src["cols"]) != (t["rows"], t["cols"]):
            # kordoc은 칸 경계가 하나도 시작되지 않는 행·열(모든 칸이 합쳐져 지나가는 줄)을 지워 표를 줄인다.
            # → HWPX에서 칸이 실제로 시작되는 행·열만 모아 순서대로 kordoc 번호에 맞춘다.
            rows = sorted({r for r, _ in src["cells"]})
            cols = sorted({k for _, k in src["cells"]})
            detail = f"{tid}: kordoc {t['rows']}x{t['cols']} / HWPX {src['rows']}x{src['cols']}"
            if len(rows) == t["rows"] and len(cols) == t["cols"]:
                row_map, col_map = rows, cols
                log["size_remapped"].append(detail)
            else:
                log["size_mismatch"].append(detail)
                src = None  # 맞출 수 없으면 색을 붙이지 않는다 (엉뚱한 칸에 붙는 것보다 낫다)
    else:
        log["no_source"].append(tid)

    cells, covered, children = [], set(), []
    for r, row in enumerate(t["cells"]):
        for k, c in enumerate(row):
            if (r, k) in covered or c is None:
                continue
            rs, cs = c.get("rowSpan", 1) or 1, c.get("colSpan", 1) or 1
            for rr in range(r, r + rs):
                for kk in range(k, k + cs):
                    covered.add((rr, kk))
            parts = []
            if c.get("blocks"):
                for b in c["blocks"]:
                    if b["type"] == "table":
                        children.append(b)
                        parts.append(f"[표 {tid}-{len(children)}]")
                    elif b["type"] == "image":
                        parts.append(f"[그림: {b.get('text', '')}]")
                    elif b.get("text"):
                        parts.append(b["text"])
            else:
                parts.append(c.get("text", ""))
            style = (
                src["cells"].get((row_map[r], col_map[k]))
                if src and r < len(row_map) and k < len(col_map)
                else None
            )
            if src is not None and style is None:
                log["cell_miss"] += 1
            cells.append(
                {
                    "row": r,
                    "col": k,
                    "rowspan": rs,
                    "colspan": cs,
                    "text": " ".join(p.strip() for p in parts if p and p.strip()),
                    "bg": (style or {}).get("bg"),
                    "borders": (style or {}).get("borders"),
                }
            )
    log["tables"] += 1
    out.append(
        {
            "type": "table",
            "id": tid,
            "parent": parent,
            "rows": t["rows"],
            "cols": t["cols"],
            "caption": "",
            "cells": cells,
            "has_children": bool(children),
            "page": tb.get("pageNumber"),
            "source_id": t.get("sourceId"),
        }
    )
    for j, child in enumerate(children, 1):
        convert_table(child, f"{tid}-{j}", tid, hwpx_tables, log, out)


def extract_with_kordoc(src, doc_id, raw_dir):
    """[kordoc 추출] JSON + HWPX 두 번 변환해 공통 블록 목록을 만든다. 돌려주는 값: (블록 목록, 보완 기록)"""
    js, t_json = run_kordoc(src, raw_dir, doc_id)
    hwpx, t_hwpx = run_to_hwpx(src, raw_dir, doc_id)
    hwpx_tables = read_hwpx_tables(hwpx)
    log = {
        "conversions": 2,
        "sec_json": round(t_json, 2),
        "sec_to_hwpx": round(t_hwpx, 2),
        "hwpx_tables": len(hwpx_tables),
        "tables": 0,
        "no_source": [],
        "size_remapped": [],
        "size_mismatch": [],
        "cell_miss": 0,
        "page_count": js.get("pageCount"),
    }
    blocks, n = [], 0
    for b in js["blocks"]:
        page = b.get("pageNumber")
        if b["type"] == "table":
            n += 1
            convert_table(b, str(n), None, hwpx_tables, log, blocks)
        elif b["type"] == "image":
            blocks.append(
                {
                    "type": "image",
                    "name": b.get("text", ""),
                    "file": b.get("text"),
                    "page": page,
                }
            )
        elif b["type"] == "heading":
            blocks.append(
                {
                    "type": "text",
                    "text": b.get("text", ""),
                    "heading_level": b.get("level"),
                    "page": page,
                }
            )
        elif b.get("text"):
            blocks.append({"type": "text", "text": b["text"], "page": page})
    return blocks, log
