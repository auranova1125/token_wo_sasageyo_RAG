"""llm_headings: LLM 입력 모양과 답 붙이기 (API는 부르지 않는다)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from parsing import llm_headings
from parsing.llm_headings import blocks_table, body_ids, build_input, make_llm_headings


def sample_blocks():
    return [
        {"type": "text", "text": "표지 글", "part": "cover"},
        {"type": "text", "text": "Ⅰ. 사업 개요 …… 3", "part": "toc"},
        {"type": "text", "text": "Ⅰ. 사업 개요", "part": "body"},
        {
            "type": "table",
            "kind": "data",
            "caption": "[표 1] 현황|비교",
            "part": "body",
            "cells": [
                {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "구분"},
                {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "내용"},
            ],
            "rows": 1,
            "cols": 2,
        },
        {"type": "image", "file": "a.png", "part": "body"},
        {"type": "text", "text": "1. 추진 배경", "part": "body"},
        {"type": "text", "text": "본 사업은 노후 시스템을 고도화한다.", "part": "body"},
    ]


def test_body_ids_match_spec_numbering():
    # to_spec처럼 본문 블록(그림 포함)마다 1부터 번호를 매긴다
    assert body_ids(sample_blocks(), "F000") == {
        2: "F000-b0001",
        3: "F000-b0002",
        4: "F000-b0003",
        5: "F000-b0004",
        6: "F000-b0005",
    }


def test_blocks_table_uses_team_terms():
    lines = blocks_table(sample_blocks(), "F000").split("\n")
    assert lines[0] == "| block_id | type | content |"
    assert lines[2] == "| F000-b0001 | text | Ⅰ. 사업 개요 |"
    assert lines[3].startswith("| F000-b0002 | table | ")
    assert (
        "현황/비교" in lines[3] and lines[3].count("|") == 4
    )  # content 안의 | 는 / 로 바꿔 표가 깨지지 않게
    assert all("image" not in line for line in lines)  # 그림 블록은 보내지 않는다
    text = build_input(sample_blocks(), "F000", "x.hwp")
    assert (
        text.startswith("## 목차\nⅠ. 사업 개요")
        and "## 책갈피" not in text
        and "## blocks\n" in text
    )


def test_make_llm_headings_keeps_checked_answers(monkeypatch):
    answers = [
        {"block_id": "F000-b0001", "level": 1, "title": "Ⅰ. 사업 개요"},
        {"block_id": "F000-b0004", "level": 2, "title": "1. 추진 배경"},
        {"block_id": "F000-b0002", "level": 2, "title": "구분"},  # 표 블록 → 버림
        {
            "block_id": "F000-b0005",
            "level": 2,
            "title": "지어낸 제목",
        },  # 문서에 없는 글자 → 버림
        {"block_id": "F000-b9999", "level": 1, "title": "없는 블록"},
    ]  # 없는 번호 → 버림
    fake = {
        "key": "k",
        "model": "fake",
        "usage": {"input": 0, "output": 0, "reasoning": 0},
        "answer": {"headings": answers},
    }
    monkeypatch.setattr(llm_headings, "call_llm", lambda *a, **k: fake)
    blocks, log = sample_blocks(), {}
    result = make_llm_headings("F000", "x.hwp", log=log)(blocks)
    assert result == {"llm_headings": 2}
    assert (blocks[2]["heading_level"], blocks[2]["heading_text"]) == (
        1,
        "Ⅰ. 사업 개요",
    )
    assert (blocks[5]["heading_level"], blocks[5]["heading_from"]) == (2, "llm")
    assert len(log["F000"]["버린 답"]) == 3
