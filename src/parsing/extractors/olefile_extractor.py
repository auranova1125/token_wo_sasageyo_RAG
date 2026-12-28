"""olefile로 HWP 본문·서식·수식·그림을 추출한다."""

import re
import struct
import zlib
from pathlib import Path

import olefile

from ..equation import equation_text
from .olefile_images import save_images
from .olefile_records import (
    SKIP_CTRLS,
    TAG_CTRL_HEADER,
    TAG_EQUATION,
    TAG_LIST_HEADER,
    TAG_PARA_TEXT,
    TAG_PICTURE,
    TAG_TABLE,
    decode_text,
    equation_script,
    read_docinfo,
    read_records,
)
from .olefile_tables import RichTable, number_top_table


def fill_equations(blocks, equations):
    """글에 남겨 둔 수식 자리(\\x01번호\\x02)를 읽을 수 있는 식으로 바꾼다."""

    def fill(text):
        return re.sub(
            r"\x01(\d+)\x02", lambda m: equations.get(int(m.group(1)), ""), text
        )

    for b in blocks:
        if b["type"] == "text":
            b["text"] = fill(b["text"])
        elif b["type"] == "table":
            b["caption"] = fill(b["caption"])
            for c in b["cells"]:
                c["text"] = fill(c["text"])


def extract_with_olefile(path, image_dir=None, doc_id="doc"):
    """[olefile 추출] hwp를 서식 정보까지 담은 블록 목록으로 읽는다 (공통 블록 형식: common_rules.py 참고).

    읽는 것: 본문 글, 수식(글로 바꿔 원래 자리에), 표(칸 위치·합침·높이·배경색·테두리·캡션), 표 안의 표(따로),
            꾸미기용 표(표 안의 표를 나누기 전에 글로, 안의 표는 제자리에), 그림 자리(+파일 저장).
    버리는 것: 머리말·꼬리말 (쪽마다 반복되는 장식).
    """
    with olefile.OleFileIO(str(path)) as f:
        props = struct.unpack_from("<I", f.openstream("FileHeader").read(), 36)[0]
        if props & 0b110:
            raise ValueError("암호화 또는 배포용 문서")
        compressed = props & 1
        fills, bins = read_docinfo(f, compressed)
        saved = save_images(f, bins, compressed, image_dir, doc_id)

        def fill_of(bf_id):
            return (
                fills[bf_id - 1]
                if 0 < bf_id <= len(fills)
                else {"bg": None, "borders": None}
            )

        blocks, top_tables = [], 0
        equations, waiting = (
            {},
            {},
        )  # 수식 번호 → 식, 문단 깊이 → 아직 식을 못 만난 수식 번호들

        def para_text(payload, level):
            """문단 글자. 수식 자리는 \\x01번호\\x02로 남긴다 (본문 글자에는 제어 문자가 없어 겹치지 않는다).
            식 자체는 문단 글자 뒤에, 같은 깊이의 컨트롤로 순서대로 따로 나온다."""
            waiting[level] = []

            def number(_):
                equations[len(equations)] = ""
                waiting[level].append(len(equations) - 1)
                return f"\x01{len(equations) - 1}\x02"

            return re.sub("\x01", number, decode_text(payload, "\x01"))

        used = set()  # 본문(표 안 포함)에서 실제로 쓴 그림 번호
        sections = sorted(
            (d for d in f.listdir() if d[0] == "BodyText"), key=lambda d: int(d[1][7:])
        )
        for sec in sections:
            data = f.openstream(sec).read()
            if compressed:
                data = zlib.decompress(data, -15)
            stack = []
            for tag, level, payload in read_records(data):
                while stack and level <= stack[-1].level:
                    done = stack.pop()
                    if isinstance(done, RichTable):
                        if (
                            stack
                            and isinstance(stack[-1], RichTable)
                            and stack[-1].cells
                        ):
                            outer = stack[-1]
                            outer.children.append(done)
                            outer.cells[-1]["parts"].append(
                                ("NESTED", len(outer.children) - 1)
                            )
                        elif not stack:
                            top_tables += 1
                            number_top_table(done, str(top_tables), blocks)
                top = stack[-1] if stack else None
                if top is not None and not isinstance(top, RichTable):
                    continue  # 머리말·꼬리말 안쪽은 버림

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
                        equations[waiting[level - 1].pop(0)] = equation_text(
                            equation_script(payload)
                        )
                elif tag == TAG_PICTURE and len(payload) >= 73:
                    bid = struct.unpack_from("<H", payload, 71)[0]
                    used.add(bid)
                    name = saved.get(bid) or bins.get(bid, {}).get("name", f"그림{bid}")
                    if isinstance(top, RichTable):
                        top.add_text(f"[그림: {name}]")
                    else:
                        blocks.append(
                            {"type": "image", "name": name, "file": saved.get(bid)}
                        )
                elif isinstance(top, RichTable):
                    if tag == TAG_TABLE and level == top.level + 1:
                        top.rows, top.cols = struct.unpack_from("<HH", payload, 4)
                        top.in_caption = False
                    elif tag == TAG_LIST_HEADER and level == top.level + 1:
                        if top.rows == 0:
                            top.in_caption = True
                            continue
                        col, row, colspan, rowspan, _, height = struct.unpack_from(
                            "<HHHHII", payload, 8
                        )
                        bf = (
                            struct.unpack_from("<H", payload, 32)[0]
                            if len(payload) >= 34
                            else 0
                        )
                        fill = fill_of(bf)
                        top.cells.append(
                            {
                                "row": row,
                                "col": col,
                                "rowspan": rowspan,
                                "colspan": colspan,
                                "height": height,
                                "bg": fill["bg"],
                                "borders": fill["borders"],
                                "parts": [],
                            }
                        )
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
    fill_equations(blocks, equations)
    # 본문에서 쓰지 않은 그림 파일은 지운다 (머리말·꼬리말 그림 등). 본문에 자리 표시가 없어 아무도 가리키지
    # 않는 파일이고, 쪽마다 반복되는 로고처럼 같은 그림이 여러 번 등록된 경우가 많다 (예: 94개 중 F001).
    for bid, fname in saved.items():
        if bid not in used:
            (Path(image_dir) / fname).unlink(missing_ok=True)
    return blocks
