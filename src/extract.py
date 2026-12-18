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


def decode_text(payload):
    """문단 글자 기록을 글자로 바꾼다. 표·그림 위치 표시 같은 제어 문자는 건너뛴다."""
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
            i += 16
    return out.decode("utf-16le", errors="ignore").strip()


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
