import struct
import zlib

import olefile
import pymupdf

# ─── HWP 기록 번호 (HWP 5.0 공개 문서 기준) ───
TAG_PARA_TEXT = 67     # 문단 글자
TAG_CTRL_HEADER = 71   # 컨트롤(표·머리말 등) 시작
TAG_LIST_HEADER = 72   # 셀 시작 (셀 위치·합침 정보)
TAG_TABLE = 77         # 표 정보 (행·열 개수)
SKIP_CTRLS = {"head", "foot"}   # 머리말·꼬리말은 쪽마다 반복되는 장식이라 제외

# 한컴은 화살표로 보여 주지만 표준 문자가 아닌 글자(사용자 정의 영역) → 표준 문자.
# 그대로 두면 칸 그림에서 깨지고, 도식 판정(common_rules.ARROWS)이 화살표로 세지 못한다.
SPECIAL_CHARS = {0xF0E8: "➔"}   # Wingdings 0xE8 자리


def read_records(data):
    """압축 푼 섹션 데이터를 (기록 번호, 깊이, 내용)으로 하나씩 꺼낸다."""
    i = 0
    while i + 4 <= len(data):
        header = struct.unpack_from("<I", data, i)[0]
        i += 4
        tag, level, size = header & 0x3FF, (header >> 10) & 0x3FF, (header >> 20) & 0xFFF
        if size == 0xFFF:                       # 큰 기록은 크기가 뒤 4바이트에 따로 있음
            size = struct.unpack_from("<I", data, i)[0]
            i += 4
        yield tag, level, data[i:i + size]
        i += size


def decode_text(payload, equation_mark=""):
    """문단 글자 기록을 글자로 바꾼다. 표·그림 위치 표시 같은 제어 문자는 건너뛴다.
    equation_mark를 주면 수식이 있던 자리에 그 글자를 남긴다. 특수 코드 화살표는 표준 화살표로 바꾼다."""
    out = bytearray()
    i = 0
    while i + 2 <= len(payload):
        code = struct.unpack_from("<H", payload, i)[0]
        if code >= 32:                          # 일반 글자
            out += payload[i:i + 2]
            i += 2
        elif code in (0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31):   # 2바이트짜리 제어 문자
            if code == 10:
                out += "\n".encode("utf-16le")
            elif code in (24, 30):
                out += "-".encode("utf-16le")
            elif code == 31:
                out += " ".encode("utf-16le")
            i += 2
        else:                                   # 16바이트짜리 제어 문자 (탭, 표·그림 위치 등)
            if code == 9:
                out += "\t".encode("utf-16le")
            elif payload[i + 2:i + 6] == b"deqe":                    # 수식 "eqed" (거꾸로 저장됨)
                out += equation_mark.encode("utf-16le")
            i += 16
    return out.decode("utf-16le", errors="ignore").translate(SPECIAL_CHARS).strip()


class Table:
    """표 하나. 셀마다 위치(행·열)와 합침 정보, 글자를 보관한다."""
    def __init__(self, level):
        self.level = level
        self.rows = self.cols = 0
        self.cells = []
        self.caption = []       # 표 제목(캡션). 표 정보 기록보다 먼저 나온다
        self.in_caption = False

    def to_grid(self, fill_merged=True):
        """2차원 목록으로 바꾼다. fill_merged=True면 합친 칸의 값을 모든 자리에 채운다."""
        grid = [[""] * self.cols for _ in range(self.rows)]
        for c in self.cells:
            text = " ".join(p for p in c["text"] if p)
            spans = [(r, k) for r in range(c["row"], c["row"] + c["rowspan"])
                     for k in range(c["col"], c["col"] + c["colspan"])]
            for idx, (r, k) in enumerate(spans):
                if r < self.rows and k < self.cols and (fill_merged or idx == 0):
                    grid[r][k] = text
        return grid

    def to_dict(self):
        return {"type": "table", "rows": self.rows, "cols": self.cols,
                "caption": " ".join(p for p in self.caption if p), "cells": self.cells}


def extract_hwp(path):
    """hwp를 블록 목록으로 추출한다: [{'type':'text',...}, {'type':'table',...}, ...]"""
    f = olefile.OleFileIO(str(path))
    props = struct.unpack_from("<I", f.openstream("FileHeader").read(), 36)[0]
    if props & 0b110:                           # 암호 문서·배포용 문서는 본문이 암호화돼 있음
        f.close()
        raise ValueError("암호화 또는 배포용 문서")
    compressed = props & 1

    sections = sorted((d for d in f.listdir() if d[0] == "BodyText"), key=lambda d: int(d[1][7:]))
    blocks = []
    for sec in sections:
        data = f.openstream(sec).read()
        if compressed:
            data = zlib.decompress(data, -15)

        stack = []                              # 지금 들어가 있는 표·머리말 (안쪽일수록 뒤)
        for tag, level, payload in read_records(data):
            # 깊이가 얕아지면 그 표(또는 머리말)는 끝난 것
            while stack and level <= stack[-1].level:
                done = stack.pop()
                if isinstance(done, Table):
                    if stack and isinstance(stack[-1], Table) and stack[-1].cells:
                        # 표 안의 표: 마크다운은 표를 겹칠 수 없어 바깥 셀에 글자로 넣는다
                        stack[-1].cells[-1]["text"].append(
                            " / ".join(" ".join(p for p in c["text"] if p) for c in done.cells))
                    elif not stack:
                        blocks.append(done.to_dict())
            top = stack[-1] if stack else None
            if top is not None and not isinstance(top, Table):
                continue                        # 머리말·꼬리말 안쪽은 버림

            if tag == TAG_CTRL_HEADER:
                ctrl = payload[:4][::-1].decode("latin-1")
                if ctrl == "tbl ":
                    stack.append(Table(level))
                elif ctrl in SKIP_CTRLS:
                    skip = type("Skip", (), {})()
                    skip.level = level
                    stack.append(skip)
            elif isinstance(top, Table):
                if tag == TAG_TABLE and level == top.level + 1:
                    top.rows, top.cols = struct.unpack_from("<HH", payload, 4)
                    top.in_caption = False
                elif tag == TAG_LIST_HEADER and level == top.level + 1:
                    if top.rows == 0:           # 표 정보보다 먼저 나온 목록 = 캡션
                        top.in_caption = True
                        continue
                    col, row, colspan, rowspan = struct.unpack_from("<HHHH", payload, 8)
                    top.cells.append({"row": row, "col": col, "rowspan": rowspan,
                                      "colspan": colspan, "text": []})
                elif tag == TAG_PARA_TEXT:
                    if top.in_caption:
                        top.caption.append(decode_text(payload))
                    elif top.cells:
                        top.cells[-1]["text"].append(decode_text(payload))
            elif tag == TAG_PARA_TEXT:
                text = decode_text(payload)
                if text:
                    blocks.append({"type": "text", "text": text})

        while stack:                            # 섹션 끝에서 닫히지 않은 표 정리
            done = stack.pop()
            if isinstance(done, Table) and not stack:
                blocks.append(done.to_dict())
    f.close()
    return blocks


def extract_pdf(path):
    """pdf를 같은 블록 형식으로 추출한다. 표는 PyMuPDF의 표 탐지로 행·열을 살린다."""
    blocks = []
    with pymupdf.open(str(path)) as doc:
        for page in doc:
            items = []                          # (위치 y, 블록)
            boxes = []
            try:
                tables = page.find_tables(strategy="lines").tables
            except Exception:
                tables = []
            for t in tables:
                rows = t.extract()
                if not rows:
                    continue
                cells = [{"row": r, "col": c, "rowspan": 1, "colspan": 1,
                          "text": [(v or "").replace("\n", " ").strip()]}
                         for r, row in enumerate(rows) for c, v in enumerate(row)]
                items.append((t.bbox[1], {"type": "table", "rows": len(rows),
                                          "cols": max(len(r) for r in rows), "cells": cells}))
                boxes.append(pymupdf.Rect(t.bbox))
            for b in page.get_text("blocks", sort=True):
                if b[6] != 0 or not b[4].strip():      # 이미지 블록·빈 블록 제외
                    continue
                if any(box.contains(pymupdf.Rect(b[:4])) for box in boxes):
                    continue                            # 표 안 글자는 표 블록에 이미 있음
                items.append((b[1], {"type": "text", "text": b[4].strip()}))
            for _, block in sorted(items, key=lambda x: x[0]):
                blocks.append({**block, "page": page.number + 1})
    return blocks


def table_to_markdown(block, fill_merged=True):
    """표 블록을 마크다운 표로 조립한다."""
    t = Table(0)
    t.rows, t.cols, t.cells = block["rows"], block["cols"], block["cells"]
    grid = t.to_grid(fill_merged)
    if not grid or not grid[0]:
        return ""
    esc = lambda s: s.replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(esc(v) for v in grid[0]) + " |",
             "|" + "---|" * len(grid[0])]
    lines += ["| " + " | ".join(esc(v) for v in row) + " |" for row in grid[1:]]
    return "\n".join(lines)


def is_layout_table(block):
    """제목 상자처럼 꾸미기용 표인지 판단한다: 1칸짜리이거나, 서로 다른 내용이 2개 이하."""
    texts = {" ".join(p for p in c["text"] if p) for c in block["cells"]} - {""}
    return block["rows"] * block["cols"] <= 1 or len(texts) <= 2


# (안내) extract_hwp·blocks_to_text는 앞선 실험(표 4개 비교)에서 쓴 이전 방식이다.
# 노트북의 예전 셀이 그대로 돌도록 남겨 두고, 서식을 보존하는 새 방식은 아래 extract_hwp_rich()를 쓴다.
def blocks_to_text(blocks, table_as="markdown"):
    """블록 목록을 하나의 글로 합친다. 표는 마크다운 표 또는 일반 텍스트로."""
    parts = []
    for b in blocks:
        if b["type"] == "text":
            parts.append(b["text"])
            continue
        if b.get("caption"):                    # 캡션이 있으면 표 바로 위에 붙여 문맥을 남김
            parts.append(b["caption"])
        if table_as == "markdown" and not is_layout_table(b):
            parts.append(table_to_markdown(b))
        else:
            parts.append("\n".join(" ".join(p for p in c["text"] if p) for c in b["cells"]))
    return "\n\n".join(p for p in parts if p)


# ═══════════════════════════════════════════════════════════════════════════
# 서식 보존 추출 (olefile 개선판)
#   공통 정리(합친 칸 반복·표 종류·막대·표지/목차·마크다운)는 src/parsing/common_rules.py가 맡고,
#   여기서는 hwp 파일에서 "원본 정보를 최대한 많이" 읽어 오는 일만 한다.
#   쪽 번호는 hwp 파일에 저장돼 있지 않아 읽지 않는다 (한컴이 화면에 그릴 때 계산함).
# ═══════════════════════════════════════════════════════════════════════════
import re
from pathlib import Path

from .common_rules import is_layout
from .equation import equation_text

TAG_BIN_DATA = 18        # DocInfo: 그림 파일 목록
TAG_BORDER_FILL = 20     # DocInfo: 테두리·배경 정의
TAG_PICTURE = 85         # 본문: 그림 개체 (어떤 그림 파일을 쓰는지)
TAG_EQUATION = 88        # 본문: 수식 개체 (한글 수식 편집기로 쓴 식)


def visible_borders(p):
    """테두리 정의(BORDER_FILL 레코드) 하나 → [왼, 오, 위, 아래]가 보이는지.
    종류 0(선 없음)과 순백색(FFFFFF) 선은 False. 흰 선은 원문에서 안 보이는데 선으로 세면 도식의 상자가 잘못 이어진다 (F065-b0088).
    한계: 진한 배경 위의 흰 선(보이는 선)도 False가 되고, 영역 테두리(표의 zone)는 읽지 않는다 (F002-b0060은 검은 선 하나가 빠짐)."""
    return [p[2 + 6 * i] != 0 and p[4 + 6 * i:7 + 6 * i] != b"\xff\xff\xff" for i in range(4)]


def read_docinfo(f, compressed):
    """[문서 정보 읽기] DocInfo에서 칸 배경색·테두리 정의와 그림 파일 목록을 읽는다.

    - 테두리·배경 정의(BORDER_FILL): 칸마다 이 정의의 번호(1부터)를 가리킨다.
      앞 24바이트에 왼·오·위·아래 테두리(종류 1 + 굵기 1 + 색 4바이트), 32바이트부터 채우기 정보.
      채우기 종류에 단색(1)이 있으면 36바이트에 배경색(0x00BBGGRR). 0xFFFFFFFF는 "색 없음".
    - 그림 파일(BIN_DATA): 번호 → 저장 이름(BIN0001.png 등)과 압축 여부.
    """
    data = f.openstream("DocInfo").read()
    if compressed:
        data = zlib.decompress(data, -15)
    fills, bins, n_bin = [], {}, 0
    for tag, _, p in read_records(data):
        if tag == TAG_BORDER_FILL:
            bg = None
            if len(p) >= 40 and struct.unpack_from("<I", p, 32)[0] & 1:
                c = struct.unpack_from("<I", p, 36)[0]
                if c != 0xFFFFFFFF:
                    bg = "#%02X%02X%02X" % (c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF)
            fills.append({"bg": bg, "borders": visible_borders(p)})
        elif tag == TAG_BIN_DATA:
            # 본문 그림은 저장 번호(BIN0052의 0x52)가 아니라 "DocInfo에 몇 번째로 등록됐나"(1부터)로 그림을 가리킨다.
            # 대부분 둘이 같지만, 다르면 엉뚱한 그림과 이어진다 (KOICA 문서: 1번째 등록 = BIN0052).
            n_bin += 1
            attr = struct.unpack_from("<H", p, 0)[0]
            if attr & 0xF in (1, 2):                                 # 문서 안에 들어 있는 그림
                sid = struct.unpack_from("<H", p, 2)[0]
                n = struct.unpack_from("<H", p, 4)[0]
                ext = p[6:6 + 2 * n].decode("utf-16le", "ignore")
                bins[n_bin] = {"name": f"BIN{sid:04X}.{ext}", "compress": (attr >> 4) & 3}
    return fills, bins


def save_images(f, bins, compressed, image_dir, prefix):
    """[그림 따로 빼기] 문서에 든 그림 파일을 image_dir에 저장한다.
    그림 속 글자는 읽지 않는다 (OCR은 이번 범위 밖). 본문에는 [그림: 파일명] 자리 표시만 남긴다.
    스캔한 첨부 서류도 그림으로 들어 있으므로 여기서 함께 빠진다.
    DocInfo에 등록된 그림(bins)만 저장한다. BinData 저장소를 통째로 꺼내지 않는 이유: 편집하다 남은,
    어디에도 등록되지 않은 사본이 있을 수 있다 (KOICA 문서: 저장소 85개 중 등록 13개, 같은 그림 4장이 19번씩).
    등록된 그림끼리 내용이 같은 경우는 common_rules.dedup_images가 지운다."""
    if image_dir is None:
        return {}
    image_dir = Path(image_dir)
    image_dir.mkdir(parents=True, exist_ok=True)
    saved = {}
    for bid, b in bins.items():
        if not f.exists(f"BinData/{b['name']}"):
            continue
        raw = f.openstream(f"BinData/{b['name']}").read()
        if b["compress"] == 1 or (b["compress"] == 0 and compressed):
            try:
                raw = zlib.decompress(raw, -15)
            except zlib.error:
                pass
        out = image_dir / f"{prefix}_{b['name']}"
        out.write_bytes(raw)
        saved[bid] = out.name
    return saved


def equation_script(payload):
    """수식 기록에서 식을 꺼낸다: 속성 4바이트 + 글자 수 2바이트 + 식(UTF-16)."""
    n = struct.unpack_from("<H", payload, 4)[0]
    return payload[6:6 + 2 * n].decode("utf-16le", "ignore")


def fill_equations(blocks, equations):
    """글에 남겨 둔 수식 자리(\\x01번호\\x02)를 읽을 수 있는 식으로 바꾼다."""
    def fill(text):
        return re.sub(r"\x01(\d+)\x02", lambda m: equations.get(int(m.group(1)), ""), text)
    for b in blocks:
        if b["type"] == "text":
            b["text"] = fill(b["text"])
        elif b["type"] == "table":
            b["caption"] = fill(b["caption"])
            for c in b["cells"]:
                c["text"] = fill(c["text"])


class RichTable:
    """표 하나 (서식 보존판). 칸마다 위치·합침·글자에 더해 배경색과 테두리를 보관하고,
    표 안의 표는 칸에 섞지 않고 children으로 따로 둔다."""
    def __init__(self, level):
        self.level = level
        self.rows = self.cols = 0
        self.cells = []
        self.caption = []
        self.in_caption = False
        self.children = []

    def add_text(self, text):
        if self.in_caption:
            self.caption.append(text)
        elif self.cells:
            self.cells[-1]["parts"].append(text)


def number_tables(table, tid, parent, out):
    """[표 안의 표 분리] 바깥 표를 먼저, 그 안의 표를 바로 뒤에 따로 블록으로 꺼낸다.
    바깥 칸에는 안쪽 표 자리에 [표 12-1] 표시만 남긴다 (예전: 안쪽 표 글자를 " / "로 칸에 이어 붙였음).
    번호: 본문의 n번째 표 = "n", 그 안의 k번째 표 = "n-k", 더 안쪽 = "n-k-j" (원본에서의 자리, name_tables가 붙임)."""
    cells = []
    for c in table.cells:
        parts = [f"[표 {table.children[p[1]].tid}]" if isinstance(p, tuple) else p for p in c["parts"]]
        cells.append({k: v for k, v in c.items() if k != "parts"} | {"text": " ".join(p for p in parts if p)})
    out.append({"type": "table", "id": tid, "parent": parent, "rows": table.rows, "cols": table.cols,
                "caption": " ".join(p for p in table.caption if p), "cells": cells,
                "has_children": bool(table.children)})
    for child in table.children:
        number_tables(child, child.tid, tid, out)


def name_tables(table, tid):
    """원본 자리대로 표 번호를 붙인다 (꾸미기용 표를 걷어 내도 남은 표의 번호가 바뀌지 않게, 걷기 전에 붙인다)."""
    table.tid = tid
    for k, child in enumerate(table.children, 1):
        name_tables(child, f"{tid}-{k}")


def rich_is_layout(table):
    """꾸미기용 표인가 (공통 규칙 is_layout과 같은 기준). 안쪽 표 자리는 "[표 k]"라는 글 하나로 센다
    (number_tables가 칸에 남기는 자리 표시와 같게 센다)."""
    texts = [" ".join(f"[표 {p[1]}]" if isinstance(p, tuple) else p for p in c["parts"] if p) for c in table.cells]
    return is_layout(table.rows, table.cols, texts)


def layout_parts(table):
    """[꾸미기용 표 → 글] 예전 2단계(finalize)가 꾸미기용 표를 글로 바꾸던 방식(block_text) 그대로 글을 잇는다:
    같은 줄의 칸은 " ", 줄끼리는 "\\n". 달라진 점은 안쪽 표 자리에서 글을 끊고 그 자리에 표를 두는 것뿐이다.
    캡션은 맨 앞 줄로 넣는다 (예전 block_text는 캡션을 빠뜨렸다).
    돌려주는 값: [글, ("NESTED", k), 글, ...] (k: table.children의 자리)"""
    out, lines, line, row = [], [], [], None

    def flush():
        text = "\n".join(lines + [" ".join(line)]).strip()
        if text:
            out.append(text)
        lines.clear()
        line.clear()

    caption = " ".join(p for p in table.caption if p).strip()
    if caption:
        lines.append(caption)
    for c in sorted(table.cells, key=lambda c: (c["row"], c["col"])):
        if row is not None and c["row"] != row and line:
            lines.append(" ".join(line))
            line.clear()
        row = c["row"]
        for p in c["parts"]:
            if isinstance(p, tuple):
                flush()
                out.append(p)
            elif p.strip():
                line.append(p.strip())
    flush()
    return out


def dissolve_layout(table):
    """[① 꾸미기용 표 먼저 걷기] 표 안의 표를 나누기 전에, 안쪽의 꾸미기용 표를 부모 칸의 글로 바꾼다 (안쪽부터).
    꾸미기용 표 안에 있던 진짜 표는 부모 표의 안쪽 표로 올라온다 (번호는 원본 자리 그대로)."""
    kids = []
    for c in table.cells:
        parts = []
        for p in c["parts"]:
            if not isinstance(p, tuple):
                parts.append(p)
                continue
            child = table.children[p[1]]
            dissolve_layout(child)
            if not rich_is_layout(child):
                kids.append(child)
                parts.append(("NESTED", len(kids) - 1))
                continue
            for q in layout_parts(child):
                if isinstance(q, tuple):
                    kids.append(child.children[q[1]])
                    q = ("NESTED", len(kids) - 1)
                parts.append(q)
        c["parts"] = parts
    table.children = kids


def number_top_table(table, tid, out):
    """본문 바로 아래의 표를 블록으로 꺼낸다. 순서: ① 꾸미기용 표 걷기 → ② 표 안의 표 나누기.
    ① 모든 깊이의 표에 같은 규칙 하나: 꾸미기용 표(is_layout)는 글로 바꾸고, 그 안의 진짜 표는 글 사이 제자리에 둔다.
       안쪽 꾸미기용 표는 부모 칸의 글이 되고(dissolve_layout), 맨 바깥 꾸미기용 표는 글 블록(from_table)이 된다.
       예전에는 표 안의 표를 먼저 떼어 낸 뒤 2단계에서 꾸미기용 표를 글로 바꿔서, 안쪽 표가 상자 글 뒤로 몰리고
       글에는 [표 61-1] 자리 표시만 남았다 (F084). 안쪽 표가 있는지, 목차인지 따로 보지 않는다.
    ② 남은 진짜 표만 number_tables로 바깥 표와 안쪽 표를 나눈다.
    표 번호는 원본 자리 그대로 쓴다: 61번 상자 안의 표는 "61-1", "61-2"."""
    name_tables(table, tid)
    dissolve_layout(table)
    if not rich_is_layout(table):
        return number_tables(table, tid, None, out)
    for part in layout_parts(table):
        if isinstance(part, tuple):                       # 안쪽 표 자리: 그 표를 바로 여기에 꺼낸다
            child = table.children[part[1]]
            number_tables(child, child.tid, None, out)
        else:
            out.append({"type": "text", "text": part, "from_table": tid})


def extract_hwp_rich(path, image_dir=None, doc_id="doc"):
    """[olefile 추출] hwp를 서식 정보까지 담은 블록 목록으로 읽는다 (공통 블록 형식: common_rules.py 참고).

    읽는 것: 본문 글, 수식(글로 바꿔 원래 자리에), 표(칸 위치·합침·높이·배경색·테두리·캡션), 표 안의 표(따로),
            꾸미기용 표(표 안의 표를 나누기 전에 글로, 안의 표는 제자리에), 그림 자리(+파일 저장).
    버리는 것: 머리말·꼬리말 (쪽마다 반복되는 장식).
    """
    f = olefile.OleFileIO(str(path))
    props = struct.unpack_from("<I", f.openstream("FileHeader").read(), 36)[0]
    if props & 0b110:
        f.close()
        raise ValueError("암호화 또는 배포용 문서")
    compressed = props & 1
    fills, bins = read_docinfo(f, compressed)
    saved = save_images(f, bins, compressed, image_dir, doc_id)

    def fill_of(bf_id):
        return fills[bf_id - 1] if 0 < bf_id <= len(fills) else {"bg": None, "borders": None}

    blocks, top_tables = [], 0
    equations, waiting = {}, {}                             # 수식 번호 → 식, 문단 깊이 → 아직 식을 못 만난 수식 번호들

    def para_text(payload, level):
        """문단 글자. 수식 자리는 \\x01번호\\x02로 남긴다 (본문 글자에는 제어 문자가 없어 겹치지 않는다).
        식 자체는 문단 글자 뒤에, 같은 깊이의 컨트롤로 순서대로 따로 나온다."""
        waiting[level] = []

        def number(_):
            equations[len(equations)] = ""
            waiting[level].append(len(equations) - 1)
            return f"\x01{len(equations) - 1}\x02"
        return re.sub("\x01", number, decode_text(payload, "\x01"))

    used = set()                                            # 본문(표 안 포함)에서 실제로 쓴 그림 번호
    sections = sorted((d for d in f.listdir() if d[0] == "BodyText"), key=lambda d: int(d[1][7:]))
    for sec in sections:
        data = f.openstream(sec).read()
        if compressed:
            data = zlib.decompress(data, -15)
        stack = []
        for tag, level, payload in read_records(data):
            while stack and level <= stack[-1].level:
                done = stack.pop()
                if isinstance(done, RichTable):
                    if stack and isinstance(stack[-1], RichTable) and stack[-1].cells:
                        outer = stack[-1]
                        outer.children.append(done)
                        outer.cells[-1]["parts"].append(("NESTED", len(outer.children) - 1))
                    elif not stack:
                        top_tables += 1
                        number_top_table(done, str(top_tables), blocks)
            top = stack[-1] if stack else None
            if top is not None and not isinstance(top, RichTable):
                continue                                    # 머리말·꼬리말 안쪽은 버림

            if tag == TAG_CTRL_HEADER:
                ctrl = payload[:4][::-1].decode("latin-1")
                if ctrl == "tbl ":
                    stack.append(RichTable(level))
                elif ctrl in SKIP_CTRLS:
                    skip = type("Skip", (), {})()
                    skip.level = level
                    stack.append(skip)
            elif tag == TAG_EQUATION:
                if waiting.get(level - 1):
                    equations[waiting[level - 1].pop(0)] = equation_text(equation_script(payload))
            elif tag == TAG_PICTURE and len(payload) >= 73:
                bid = struct.unpack_from("<H", payload, 71)[0]
                used.add(bid)
                name = saved.get(bid) or bins.get(bid, {}).get("name", f"그림{bid}")
                if isinstance(top, RichTable):
                    top.add_text(f"[그림: {name}]")
                else:
                    blocks.append({"type": "image", "name": name, "file": saved.get(bid)})
            elif isinstance(top, RichTable):
                if tag == TAG_TABLE and level == top.level + 1:
                    top.rows, top.cols = struct.unpack_from("<HH", payload, 4)
                    top.in_caption = False
                elif tag == TAG_LIST_HEADER and level == top.level + 1:
                    if top.rows == 0:
                        top.in_caption = True
                        continue
                    col, row, colspan, rowspan, _, height = struct.unpack_from("<HHHHII", payload, 8)
                    bf = struct.unpack_from("<H", payload, 32)[0] if len(payload) >= 34 else 0
                    fill = fill_of(bf)
                    top.cells.append({"row": row, "col": col, "rowspan": rowspan, "colspan": colspan,
                                      "height": height, "bg": fill["bg"], "borders": fill["borders"], "parts": []})
                elif tag == TAG_PARA_TEXT:
                    top.add_text(para_text(payload, level))
            elif tag == TAG_PARA_TEXT:
                text = para_text(payload, level)
                if text:
                    blocks.append({"type": "text", "text": text})

        while stack:
            done = stack.pop()
            if isinstance(done, RichTable) and not stack:
                top_tables += 1
                number_top_table(done, str(top_tables), blocks)
    f.close()
    fill_equations(blocks, equations)
    # 본문에서 쓰지 않은 그림 파일은 지운다 (머리말·꼬리말 그림 등). 본문에 자리 표시가 없어 아무도 가리키지
    # 않는 파일이고, 쪽마다 반복되는 로고처럼 같은 그림이 여러 번 등록된 경우가 많다 (예: 94개 중 F001).
    for bid, fname in saved.items():
        if bid not in used:
            (Path(image_dir) / fname).unlink(missing_ok=True)
    return blocks


# ─── 제목 계층 (olefile만: kordoc은 자체 제목 판단을 쓴다) ──────────────────
HEAD_PATTERNS = [            # 위에서부터 큰 제목 (정해진 순서)
    ("장",       re.compile(r"^제\s*\d+\s*[장편]\s*\S")),
    ("로마자",   re.compile(r"^([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|[IVX]{1,4}\.)\s*[.)]?\s*[가-힣A-Za-z]")),
    ("숫자",     re.compile(r"^\d{1,2}(\.(?!\d)\s*|\s+)[가-힣A-Za-z(]")),     # "1. 개요" 또는 "1 개요"
    ("1.1",      re.compile(r"^\d{1,2}\.\d{1,2}\.?\s+[가-힣A-Za-z(]")),        # "1.1. 개요" (소수점 번호)
    ("가.",      re.compile(r"^[가-하]\.\s*[가-힣A-Za-z(]")),
    ("숫자)",    re.compile(r"^\d{1,2}\)\s*[가-힣A-Za-z(]")),
    ("가)",      re.compile(r"^[가-하]\)\s*[가-힣A-Za-z(]")),
]
# 문장 끝: "~다/함/음/임/됨/것" 뒤에 마침표가 있거나, "~습니다/한다/된다/이다/있다/없다"로 끝남
# ("개요", "현황"처럼 제목도 "요·황"으로 끝날 수 있으므로 마침표 없는 짧은 끝말은 문장으로 보지 않는다)
SENTENCE_END = re.compile(r"(다|함|음|임|됨|것)\s*[.。]\s*$|(습니다|한다|된다|이다|있다|없다|바람)\s*[.。]?\s*$")


def detect_headings(blocks, max_depth=3):
    """[제목 계층] 직접 타이핑한 번호(Ⅰ. / 1. / 가. …)로 제목을 찾아 마크다운 #, ##, ###로 바꾼다.

    10개 문서 모두 한컴의 '개요' 기능을 거의 쓰지 않고 번호를 직접 쳤기 때문에, 글자 모양으로 판단한다.
    - 제목 후보: 본문(part=body)의 한 줄짜리 글, 40자 이하, ':'가 없고, 문장으로 끝나지 않음
      (꾸미기용 표에서 바뀐 글, 즉 제목 상자도 포함)
    - 단계: 정해진 순서(제n장 > Ⅰ > 1. > 1.1 > 가. > 1) > 가)) 중 그 문서에 2번 이상 나온 모양만 골라
      위에서부터 1·2·3단계로 둔다. 그보다 깊은 번호는 제목으로 보지 않는다 (목록으로 그대로 둠).
    한계: 글자 모양만 보므로 "1. 일반사항" 같은 목록 항목을 제목으로, 번호 없는 제목을 본문으로 볼 수 있다.
    """
    cands, count = [], {}
    for i, b in enumerate(blocks):
        if b["type"] != "text" or b.get("part") != "body":
            continue
        t = b["text"].strip()
        if "\n" in t or len(t) > 40 or ":" in t or "：" in t or SENTENCE_END.search(t):
            continue
        for name, pat in HEAD_PATTERNS:
            if pat.match(t):
                cands.append((i, name))
                count[name] = count.get(name, 0) + 1
                break
    order = [name for name, _ in HEAD_PATTERNS if count.get(name, 0) >= 2]
    level_of = {name: k + 1 for k, name in enumerate(order[:max_depth])}
    for i, name in cands:
        if name in level_of:
            blocks[i]["heading_level"] = level_of[name]
    return {"heading_order": order[:max_depth]}

