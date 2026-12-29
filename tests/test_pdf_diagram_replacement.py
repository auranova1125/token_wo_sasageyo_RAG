"""다이어그램 중간 블록 대체 규칙."""

import copy

import pymupdf
import pytest

from src.parsing.postprocessing.pdf.diagrams import replace_diagram_blocks


def loc(bbox, page=1, side="전체"):
    return {"bbox": bbox, "page": page, "side": side, "source": "test"}


def block(kind, locations, **kwargs):
    return {
        "type": kind,
        "page": 1,
        "page_end": 1,
        "side_start": "전체",
        "side_end": "전체",
        "_locations": locations,
        **kwargs,
    }


@pytest.fixture
def page():
    doc = pymupdf.open()
    p = doc.new_page(width=200, height=200)
    yield p
    doc.close()


def candidate():
    return {
        "자동 분류": "diagram",
        "후보 ID": "F000-p001-v001",
        "PDF 쪽": 1,
        "PNG bbox": (0, 0, 100, 100),
        "읽기 영역": (0, 0, 200, 200),
    }


def table(locations):
    return block(
        "table",
        locations,
        rows=1,
        cols=1,
        cells=[{"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "제목"}],
    )


def test_image_replacement_does_not_modify_input(page):
    blocks = [
        table([loc((10, 10, 40, 40))]),
        block("image", [loc((20, 20, 30, 30))], file="old.png"),
        block("table", [loc((30, 30, 40, 40)), loc((10, 10, 40, 40), 2)], page_end=2),
        block(
            "image", [loc((110, 110, 140, 140), 2)], file="old.png", page=2, page_end=2
        ),
    ]
    before = copy.deepcopy(blocks)
    result = replace_diagram_blocks(blocks, candidate(), page, "전체")
    assert blocks == before
    assert result["new_block"]["type"] == "image" and result["new_block"][
        "content"
    ].endswith(".png")
    assert [r["블록 순서"] for r in result["removed"]] == [1, 2]
    assert any(x["type"] == "table" and x["page_end"] == 2 for x in result["blocks"])
    assert result["shared_files"] == ["old.png"] and result["png"].startswith(
        b"\x89PNG"
    )
    assert any(r["블록 순서"] == 3 for r in result["review"])


def test_diagram_contains_original_markdown(page):
    result = replace_diagram_blocks(
        [table([loc((10, 10, 40, 40))])], candidate(), page, "전체"
    )
    assert result["new_block"]["type"] == "diagram"
    assert "| 제목 |" in result["new_block"]["content"]
    assert "file" not in result["new_block"]


def test_98_percent_and_partial_image_hold(page):
    # 98%는 포함, 97%는 일부 겹침이다.
    blocks = [
        block("text", [loc((2, 10, 102, 20))], text="98"),
        block("text", [loc((3, 30, 103, 40))], text="97"),
    ]
    result = replace_diagram_blocks(blocks, candidate(), page, "전체")
    assert [x["블록 순서"] for x in result["removed"]] == [1]
    assert any(r["블록 순서"] == 2 for r in result["review"])
    with pytest.raises(ValueError, match="일부만 겹쳐"):
        replace_diagram_blocks(
            [
                table([loc((10, 10, 40, 40))]),
                block("image", [loc((90, 10, 110, 30))], file="a.png"),
            ],
            candidate(),
            page,
            "전체",
        )


def test_unknown_location_and_invalid_area_fail_closed(page):
    with pytest.raises(ValueError, match="위치"):
        replace_diagram_blocks([{"type": "text", "page": 1}], candidate(), page, "전체")
    with pytest.raises(ValueError, match="bbox"):
        replace_diagram_blocks(
            [block("text", [loc((10, 10, 20, 20))], text="x")],
            candidate(),
            page,
            "전체",
            bbox=(-1, 0, 100, 100),
        )
