"""olefile로 HWP 본문·서식·수식·그림을 추출한다."""

import re
from pathlib import Path

import olefile

from .olefile_equations import equation_text, fill_equations
from .olefile_images import save_images
from .olefile_records import (
    SKIP_CTRLS,
    TAG_CTRL_HEADER,
    TAG_EQUATION,
    TAG_LIST_HEADER,
    TAG_PARA_TEXT,
    TAG_PICTURE,
    TAG_TABLE,
    cell_properties,
    control_id,
    decode_text,
    equation_script,
    picture_id,
    read_docinfo,
    read_records,
    table_size,
)
from .olefile_streams import read_body_sections, read_compression, read_stream
from .olefile_tables import RichTable, number_top_table


def extract_olefile(path, image_dir=None, doc_id="doc"):
    """HWP를 서식·중첩 표·수식을 보존한 블록 목록으로 반환한다.

    image_dir가 있으면 본문에 쓰인 이미지를 저장한다. 파일 읽기 실패는 전달한다."""
    with olefile.OleFileIO(str(path)) as f:
        compressed = read_compression(f)
        fills, bins = read_docinfo(read_stream(f, "DocInfo", compressed))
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
        for data in read_body_sections(f, compressed):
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
                    ctrl = control_id(payload)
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
                elif tag == TAG_PICTURE and (bid := picture_id(payload)) is not None:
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
                        top.rows, top.cols = table_size(payload)
                        top.in_caption = False
                    elif tag == TAG_LIST_HEADER and level == top.level + 1:
                        if top.rows == 0:
                            top.in_caption = True
                            continue
                        cell = cell_properties(payload)
                        fill = fill_of(cell.pop("fill_id"))
                        top.cells.append(
                            {
                                **cell,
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
