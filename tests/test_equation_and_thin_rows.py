"""수식 읽기와 보이지 않는 얇은 줄 합치기 테스트. RFP 내용 없이 만든 예시만 쓴다."""

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.equation import equation_text
from parsing.extractors.olefile_extractor import fill_equations
from parsing.extractors.olefile_records import decode_text, equation_script
from parsing.postprocessing.table_processing import merge_thin_rows, to_grid


@pytest.mark.parametrize(
    "script, text",
    [
        ("점수=가`나 TIMES LEFT ( {다} over {라} RIGHT )", "점수 = 가 나 × (다 / 라)"),
        ("{가-나}over {다-라}", "(가 - 나) / (다 - 라)"),  # 여러 항이면 괄호
        (
            "{가} over {(나`-`다)`} TIMES 100",
            "가 / (나 - 다) × 100",
        ),  # 이미 괄호가 있으면 그대로
        (
            "{(가+나)-(다+라)} over 2",
            "((가 + 나) - (다 + 라)) / 2",
        ),  # 앞뒤 괄호가 서로 다른 짝
        ("sum _{k=1} ^{n} 가 _{k}", "∑_(k = 1)^n 가_k"),
        ("sqrt {Q}", "√Q"),
        ("가 UNKNOWN 나", "가 UNKNOWN 나"),  # 모르는 명령은 남긴다
        ("[가 } 나", "[가 나"),  # 짝이 안 맞아도 뒤를 버리지 않는다
        ("", ""),
    ],
)
def test_equation_text(script, text):
    assert equation_text(script) == text


def test_equation_goes_back_to_its_place():
    control = struct.pack("<H4s8xH", 11, b"deqe", 11)  # 글 속의 수식 자리 (16바이트)
    para = "앞 ".encode("utf-16le") + control + " 뒤".encode("utf-16le")
    assert decode_text(para) == "앞  뒤"
    assert decode_text(para, "@") == "앞 @ 뒤"
    script = "가 over 나"
    assert (
        equation_script(
            struct.pack("<IH", 0, len(script)) + script.encode("utf-16le") + b"\x00\x00"
        )
        == script
    )
    blocks = [
        {"type": "text", "text": "앞 \x010\x02 뒤"},
        {"type": "table", "caption": "", "cells": [{"text": "\x011\x02"}]},
    ]
    fill_equations(blocks, {0: "가 / 나", 1: "다"})
    assert (blocks[0]["text"], blocks[1]["cells"][0]["text"]) == ("앞 가 / 나 뒤", "다")


def table(rows, *cells):
    keys = ("row", "col", "rowspan", "colspan", "height", "text")
    return {
        "rows": rows,
        "cols": 1 + max(c[1] for c in cells),
        "cells": [dict(zip(keys, c)) for c in cells],
    }


def test_offset_border_makes_no_mixed_row():
    # 왼쪽 칸(8, 9)과 오른쪽 칸(A, B)의 경계가 1만큼 어긋나 가운데에 "8 | B" 줄이 생긴 표
    t = table(
        3,
        (0, 0, 2, 1, 2001, "8"),
        (0, 1, 1, 1, 2000, "A"),
        (1, 1, 2, 1, 2001, "B"),
        (2, 0, 1, 1, 2000, "9"),
    )
    assert to_grid(t) == [["8", "A"], ["8", "B"], ["9", "B"]]
    assert merge_thin_rows(t) == 1
    assert to_grid(t) == [["8", "A"], ["9", "B"]]
    assert all(c["rowspan"] == 1 and "height" not in c for c in t["cells"])


@pytest.mark.parametrize(
    "name, t",
    [
        (
            "보이는 줄",
            table(
                3,
                (0, 0, 2, 1, 3000, "8"),
                (0, 1, 1, 1, 2000, "A"),
                (1, 1, 2, 1, 3000, "B"),
                (2, 0, 1, 1, 2000, "9"),
            ),
        ),
        (
            "그 줄에만 있는 칸이 있음",
            table(2, (0, 0, 1, 1, 100, "A"), (1, 0, 1, 1, 2000, "B")),
        ),
        (
            "높이를 모름",
            table(
                3,
                (0, 0, 2, 1, 0, "8"),
                (0, 1, 1, 1, 2000, "A"),
                (1, 1, 2, 1, 2000, "B"),
                (2, 0, 1, 1, 2000, "9"),
            ),
        ),
        (
            "계단 모양: 얇은 줄의 합이 큼",
            table(
                4,
                (0, 0, 1, 1, 2000, "A"),
                (0, 1, 2, 1, 2300, "B"),
                (0, 2, 3, 1, 2600, "C"),
                (1, 0, 3, 1, 2600, "a"),
                (2, 1, 2, 1, 2300, "b"),
                (3, 2, 1, 1, 2000, "c"),
            ),
        ),
    ],
)
def test_real_rows_are_kept(name, t):
    before = to_grid(t)
    assert merge_thin_rows(t) == 0, name
    assert to_grid(t) == before


def test_decode_text_converts_private_use_arrow():
    assert decode_text("접수 \uf0e8 검토".encode("utf-16le")) == "접수 ➔ 검토"
