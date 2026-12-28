"""도식 → Mermaid (diagram_mech, llm_diagrams). API는 부르지 않는다 (LLM 답은 가짜)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from parsing.diagrams import diagram_conversion
from parsing.diagrams.diagram_conversion import cells_texts, convert_diagrams
from parsing.diagrams.diagram_graph import build_graph, graph_to_mermaid, validate_graph
from parsing.extractors.olefile_records import visible_borders
from parsing.postprocessing.table_processing import classify_table

ALL, NONE = [True] * 4, [False] * 4


def cell(row, col, text="", borders=NONE, colspan=1):
    return {
        "row": row,
        "col": col,
        "rowspan": 1,
        "colspan": colspan,
        "bg": None,
        "borders": borders,
        "text": text,
    }


def org_chart():
    """[기관 A]          맨 위 상자에서 내려온 선이 가로 막대에서 갈라져
           |               아래 두 상자로 간다 (선은 빈 칸의 테두리 조각)
       +---+------+
       |          |
    [부서 B]   [부서 C]"""
    return [
        cell(0, 2, "기관 A", ALL, colspan=3),
        cell(1, 2, borders=[False, True, False, False]),  # 세로선 x=3
        cell(2, 0, borders=[False, True, False, False]),  # 세로선 x=1
        cell(
            2, 1, borders=[False, False, True, False], colspan=5
        ),  # 가로 막대 y=2, x 1→6
        cell(2, 6, borders=[True, False, False, False]),  # 세로선 x=6
        cell(3, 0, "부서 B", ALL, colspan=2),
        cell(3, 5, "부서 C", ALL, colspan=2),
    ]


def test_mech_org_chart():
    cells = org_chart()
    g = build_graph(cells)
    assert sorted(g["edges"]) == [
        ("B1", "J1", "---"),
        ("B2", "J1", "---"),
        ("B3", "J1", "---"),
    ]
    assert validate_graph(cells, g)[0]
    m = graph_to_mermaid(g)
    assert m.startswith("flowchart TD") and 'B1["기관 A"]' in m and 'J1((" "))' in m


def test_mech_arrow_cells():
    cells = [
        cell(0, 0, "접수", ALL),
        cell(0, 1, "→"),
        cell(0, 2, "검토", ALL),
        cell(0, 3, "◀"),
        cell(0, 4, "보완", ALL),
    ]
    g = build_graph(cells)
    assert g["edges"] == [("B1", "B2", "-->"), ("B3", "B2", "-->")]
    assert validate_graph(cells, g)[0]


def test_mech_not_ok():
    cut = [c for c in org_chart() if c["col"] != 6]  # 부서 C로 가는 세로선이 없다
    ok, why = validate_graph(cut)
    assert not ok and "끊김" in why
    label = org_chart() + [cell(4, 3, "(YES)")]  # 상자 밖 글자
    ok, why = validate_graph(label)
    assert not ok and "상자 밖" in why
    assert validate_graph([cell(0, 0, "가", ALL), cell(0, 2, "나", ALL)]) == (
        False,
        "이을 선·화살표 칸이 없음",
    )


def doc_with(cells):
    attrs = {
        "kind": "diagram",
        "rows": 4,
        "cols": 7,
        "cells": cells,
        "caption": "추진 체계",
    }
    return {
        "blocks": [
            {
                "block_id": "F000-b0001",
                "type": "diagram",
                "content": "",
                "position": {},
                "attributes": attrs,
            }
        ]
    }


def fake_llm(answer):
    def call(
        task,
        block_id,
        instructions,
        text,
        schema,
        force=False,
        model=None,
        image=None,
        key_text=None,
    ):
        assert text == cells_texts(org_chart()) and callable(
            image
        )  # 그림은 함수로 넘겨 API 부를 때만 그린다
        return {
            "answer": {"kind": "조직도", "reason": "이유", "mermaid": "", **answer},
            "usage": None,
        }

    return call


def test_apply_diagrams_mech(monkeypatch):
    monkeypatch.setattr(
        diagram_conversion,
        "request_structured_response",
        fake_llm({"connected": True, "mermaid": "flowchart TD\n  x"}),
    )
    b = convert_diagrams(doc_with(org_chart()))["blocks"][0]
    assert b["type"] == "diagram"
    assert b["content"].startswith("추진 체계\n```mermaid\nflowchart TD") and b[
        "content"
    ].endswith("```")
    assert "J1" in b["content"]  # LLM 답(x)이 아니라 mech 답
    assert (b["attributes"]["diagram_source"], b["attributes"]["diagram_kind"]) == (
        "mech",
        "조직도",
    )


def test_apply_diagrams_llm(monkeypatch):
    cells = org_chart() + [cell(4, 3, "(YES)")]
    monkeypatch.setattr(
        diagram_conversion, "cells_texts", lambda c: cells_texts(org_chart())
    )
    monkeypatch.setattr(
        diagram_conversion,
        "request_structured_response",
        fake_llm(
            {"connected": True, "mermaid": "```mermaid\nflowchart TD\n  a --> b\n```"}
        ),
    )
    b = convert_diagrams(doc_with(cells))["blocks"][0]
    assert b["content"] == "추진 체계\n```mermaid\nflowchart TD\n  a --> b\n```"
    assert b["attributes"]["diagram_source"] == "llm"


def test_apply_diagrams_not_connected(monkeypatch):
    monkeypatch.setattr(
        diagram_conversion,
        "request_structured_response",
        fake_llm({"connected": False, "kind": "서식"}),
    )
    b = convert_diagrams(doc_with(org_chart()))["blocks"][0]
    assert b["type"] == "table" and b["attributes"]["kind"] == "data"
    assert b["content"].startswith("추진 체계\n| ") and "기관 A" in b["content"]
    assert b["attributes"]["diagram_source"] == "not_connected"


def test_form_with_flow_arrows_is_not_diagram():
    flow = [
        cell(1, k, t) for k, t in enumerate(["신청서 작성", "➔", "접 수", "➔", "결재"])
    ]
    label = lambda k, t: cell(0, k, t, ALL)
    kind = lambda cells: classify_table({"rows": 2, "cols": 5, "cells": cells})[0]
    assert kind([label(0, "접수 번호"), label(1, "처리기간")] + flow) == "data"
    assert (
        kind([label(0, "접수 번호")] + flow) == "diagram"
    )  # 한 칸만 있으면 양식으로 보지 않는다
    assert kind(flow) == "diagram"


def test_white_border_is_invisible():
    line = lambda kind, rgb: (
        bytes([kind, 1]) + bytes.fromhex(rgb) + b"\x00"
    )  # 종류 + 굵기 + 색 4바이트
    fill = (
        b"\x00\x00"
        + line(1, "000000")
        + line(1, "ffffff")
        + line(0, "000000")
        + line(1, "fefefe")
    )
    assert visible_borders(fill) == [
        True,
        False,
        False,
        True,
    ]  # 검은 선 / 흰 선 / 선 없음 / 거의 흰 선
