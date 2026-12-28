"""꾸미기용 표를 표 안의 표보다 먼저 글로 바꾸는 규칙 테스트. RFP 내용 없이 만든 예시만 쓴다."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.extractors.olefile_tables import RichTable, number_top_table


def table(rows, cols, cells, children=()):
    t = RichTable(0)
    t.rows, t.cols = rows, cols
    t.cells = [
        {
            "row": 0,
            "col": k,
            "rowspan": 1,
            "colspan": 1,
            "height": 1000,
            "bg": None,
            "borders": None,
            "parts": list(parts),
        }
        for k, parts in enumerate(cells)
    ]
    t.children = list(children)
    return t


def data_table(*children):
    return table(
        1,
        3,
        [
            ["사업명"],
            ["금액"],
            ["기간", *(("NESTED", k) for k in range(len(children)))],
        ],
        children,
    )


def shape(out):
    return [(b["type"], b.get("text") or b.get("id")) for b in out]


def test_layout_box_becomes_text_with_tables_in_place():
    """1칸 상자: 표 앞뒤의 글은 한 블록씩, 안쪽 표는 그 사이 제자리에 (2단계에서 하던 꾸미기 표 → 글 규칙 그대로)."""
    box = table(
        1,
        1,
        [["주요 실적", "가. 사업 내용", ("NESTED", 0), "주) 최근 3년만"]],
        [data_table()],
    )
    out = []
    number_top_table(box, "7", out)
    assert shape(out) == [
        ("text", "주요 실적 가. 사업 내용"),
        ("table", "7-1"),
        ("text", "주) 최근 3년만"),
    ]
    assert out[0]["from_table"] == "7" and out[1]["parent"] is None
    assert "[표" not in out[2]["text"]


def test_same_rule_with_or_without_table_and_for_toc():
    """안에 표가 있든 없든, 목차든 같은 규칙: 글로 바꾼다."""
    plain = table(1, 1, [["Ⅰ. 제안개요", "Ⅱ. 일반현황"]])
    toc = table(1, 1, [["목 차", "1. 개요 ··· 1", ("NESTED", 0)]], [data_table()])
    for box, want in (
        (plain, [("text", "Ⅰ. 제안개요 Ⅱ. 일반현황")]),
        (toc, [("text", "목 차 1. 개요 ··· 1"), ("table", "3-1")]),
    ):
        out = []
        number_top_table(box, "3", out)
        assert shape(out) == want


def test_inner_layout_goes_into_parent_cell_before_nesting():
    """일반 표 칸 안의 꾸미기 상자: 따로 떼어 내지 않고 칸의 글이 된다. 그 안의 진짜 표만 안쪽 표로, 번호는 원본 자리대로."""
    note = table(1, 1, [["<참고>", ("NESTED", 0)]], [data_table()])
    outer = data_table(table(1, 1, [["바로 아래 꾸미기"]]), note)
    out = []
    number_top_table(outer, "5", out)
    assert shape(out) == [("table", "5"), ("table", "5-2-1")]
    assert out[0]["cells"][2]["text"] == "기간 바로 아래 꾸미기 <참고> [표 5-2-1]"
    assert out[1]["parent"] == "5"


def test_rows_are_joined_like_before():
    """여러 줄 꾸미기 표: 같은 줄의 칸은 빈칸, 줄끼리는 줄바꿈 (예전 block_text와 같게)."""
    t = RichTable(0)
    t.rows, t.cols = 2, 1
    t.cells = [
        {
            "row": r,
            "col": 0,
            "rowspan": 1,
            "colspan": 1,
            "height": 1000,
            "bg": None,
            "borders": None,
            "parts": [text],
        }
        for r, text in enumerate(["제목", "부제"])
    ]
    out = []
    number_top_table(t, "1", out)
    assert shape(out) == [("text", "제목\n부제")]
