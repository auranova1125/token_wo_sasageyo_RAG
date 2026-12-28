"""목차 항목 ↔ 본문 제목 맞추기 (안내문 떼기, 별지 번호로 맞추기) 테스트. RFP 내용 없이 만든 예시만 쓴다."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.postprocessing.heading_rules import drop_note, toc_headings, toc_hit


def toc(*lines):
    return {
        "type": "text",
        "part": "toc",
        "text": "\n".join(f"{t}\t{i + 1}" for i, t in enumerate(lines)),
    }


def body(text):
    return {"type": "text", "part": "body", "text": text}


def headings(blocks):
    toc_headings(blocks)
    return [
        (b["heading_level"], b["heading_text"])
        for b in blocks
        if b.get("heading_from") == "toc"
    ]


def test_drop_note():
    assert drop_note("5. 제출서류   ※ 자세한 사항은 공고 참조") == "5. 제출서류"
    assert drop_note("1. 사업명 : 예시 구축 사업") == "1. 사업명"
    assert drop_note("2. 사업기간") == "2. 사업기간"


def test_hit_ways():
    assert toc_hit("5. 제출서류", "5. 제출서류  ※ 공고 참조", "안내문 뗌")
    assert not toc_hit(
        "5. 제출서류", "5. 제출서류", "안내문 뗌"
    )  # 안내문이 없으면 "글"로 맞춘다
    assert toc_hit("[별지 4] 서약서", "[별지4]", "번호")
    assert not toc_hit("[별지 4] 서약서", "[별지 5]", "번호")
    assert not toc_hit("[별지 4] 서약서", "[붙임 4]", "번호")


def test_note_and_label_fill_only_gaps():
    blocks = [
        toc("Ⅰ. 개요", "1. 사업명", "2. 사업기간", "[별지 1] 서약서"),
        body("Ⅰ. 개요"),
        body("1. 사업명 : 예시 사업"),
        body("2. 사업기간"),
        body("[별지 1]"),
        body("서 약 서"),
    ]
    assert headings(blocks) == [
        (1, "Ⅰ. 개요"),
        (2, "1. 사업명"),
        (2, "2. 사업기간"),
        (1, "[별지 1] 서약서"),
    ]


def test_note_match_does_not_jump_ahead():
    # 본문에 없는 목차 항목이 뒤쪽 서식의 "1. 사업명 : …"과 맞춰져 그 사이 항목을 다 놓치면 안 된다
    blocks = [
        toc("Ⅰ. 개요", "1. 사업명", "Ⅱ. 추진", "Ⅲ. 서식"),
        body("Ⅰ. 개요"),
        body("내용입니다."),
        body("Ⅱ. 추진"),
        body("내용입니다."),
        body("Ⅲ. 서식"),
        body("1. 사업명 : 예시 사업"),
    ]
    assert headings(blocks) == [(1, "Ⅰ. 개요"), (1, "Ⅱ. 추진"), (1, "Ⅲ. 서식")]


def test_text_match_beats_label_line():
    # 이름으로 맞는 줄이 있으면 그 앞의 번호 줄로 옮기지 않는다
    blocks = [
        toc("Ⅰ. 개요", "[별지 1] 일반현황"),
        body("Ⅰ. 개요"),
        body("[별지 1]"),
        body("[별지 1] 일반현황"),
    ]
    toc_headings(blocks)
    assert (
        blocks[3].get("heading_from") == "toc"
        and blocks[2].get("heading_from") != "toc"
    )
