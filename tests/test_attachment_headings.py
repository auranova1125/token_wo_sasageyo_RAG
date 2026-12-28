"""별지·붙임·별첨 줄을 제목으로 잡는 규칙 테스트. RFP 내용 없이 만든 예시만 쓴다."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.postprocessing.heading_rules import attachment_headings, attachment_match


def body(text, level=None):
    b = {"type": "text", "text": text, "part": "body"}
    return (
        b | {"heading_level": level, "heading_text": text, "heading_from": "toc"}
        if level
        else b
    )


def run(blocks):
    attachment_headings(blocks)
    return [
        (b["heading_level"], b["heading_text"])
        for b in blocks
        if b.get("heading_from") == "attachment"
    ]


@pytest.mark.parametrize(
    "text",
    [
        "[별지 제1호 서식]",
        "【붙임 2】",
        "〔별첨 1〕 보안특약",
        "[별지양식 3]",
        "[붙임 6-1]",
        "[붙임13]",
    ],
)
def test_match(text):
    assert attachment_match(text)


@pytest.mark.parametrize(
    "text",
    [
        "※ [별지서식 11] 표지 사용",
        "【붙임 1】조항에 따름",
        "[별지 3] 참조",
        "붙임 : 세부내역",
        "[붙임 1] 계획서 양식 ........ 12",
        "[붙임 1]에 따라 제출하여야 한다.",
    ],
)
def test_not_match(text):
    assert not attachment_match(text)


def test_name_and_level_in_attachment_chapter():
    table = {
        "type": "table",
        "part": "body",
        "rows": 2,
        "cols": 3,
        "cells": [
            {"row": 0, "col": 0, "rowspan": 1, "colspan": 3, "text": "참가 신청서"}
        ],
    }
    assert run(
        [
            body("1 개요", 1),
            body("2 별지서식", 1),
            body("[별지 1]"),
            body("일반현황"),
            body("[별지 2]"),
            table,
        ]
    ) == [(2, "[별지 1] 일반현황"), (2, "[별지 2] 참가 신청서")]


def test_level_by_position():
    # 뒤에 장이 더 있으면 그 장 아래, 본문이 다 끝난 뒤면 1단계
    assert run(
        [
            body("1 보안", 1),
            body("[붙임 1] 특약"),
            body("2 기타", 1),
            body("[별지 1] 서약서"),
        ]
    ) == [(2, "[붙임 1] 특약"), (1, "[별지 1] 서약서")]


def test_nested_between_other_kind():
    assert run(
        [
            body("1 개요", 1),
            body("[붙임 1] 서식"),
            body("내용입니다."),
            body("[별지 1] 현황"),
            body("내용입니다."),
            body("[붙임 2] 계약"),
        ]
    ) == [(1, "[붙임 1] 서식"), (2, "[별지 1] 현황"), (1, "[붙임 2] 계약")]


def test_not_nested_across_chapters():
    assert run(
        [
            body("1 보안", 1),
            body("[붙임 1] 특약"),
            body("2 별지서식", 1),
            body("[별지 1] 현황"),
            body("내용입니다."),
            body("[붙임 1] 계약"),
        ]
    ) == [(2, "[붙임 1] 특약"), (2, "[별지 1] 현황"), (2, "[붙임 1] 계약")]


def test_same_level_as_toc_sibling_and_other_brackets():
    name = body("표지 양식", 1) | {"heading_text": "[별지 1] 표지 양식"}
    assert run(
        [
            body("1 개요", 1),
            body("【별지 1】"),
            name,
            body("【별지 2】"),
            body("현황"),
            body("[별표 1] 기준", 1),
        ]
    ) == [(1, "[별지 1] 표지 양식"), (1, "【별지 2】 현황")]


def test_list_is_not_heading():
    blocks = [
        body("1 개요", 1),
        body("[붙임 1] 가"),
        body("[붙임 2] 나"),
        body("본문입니다."),
        body("[붙임 1] 가"),
        body("본문입니다."),
        body("[붙임 2] 나"),
    ]
    attachment_headings(blocks)
    assert [
        i for i, b in enumerate(blocks) if b.get("heading_from") == "attachment"
    ] == [4, 6]
