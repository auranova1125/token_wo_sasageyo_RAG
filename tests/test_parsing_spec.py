"""규격 변환 테스트. RFP 내용 없이 만든 예시 블록만 쓴다."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.spec import (
    METADATA_FIELDS,
    convert_value,
    load_metadata,
    to_spec,
    validate,
)

META = {name: None for name, _ in METADATA_FIELDS.values()}


def cell(text):
    return {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": text, "bg": None, "borders": None}


def table(tid, parent, part):
    return {"type": "table", "id": tid, "parent": parent, "rows": 1, "cols": 1, "caption": "", "kind": "data",
            "cells": [cell("값")], "part": part}


def sample():
    return to_spec([
        {"type": "text", "text": "사업명", "part": "cover"},
        table("1", None, "cover"),
        {"type": "text", "text": "1. 개요\t1", "part": "toc"},
        {"type": "text", "text": "1. 개요", "part": "body", "heading_path": ["1. 개요"], "page": 3, "page_end": 4},
        table("1-1", "1", "body"),
        {"type": "image", "name": "a.png", "file": "a.png", "part": "body"},
    ], "F000", "data/raw/x.hwp", META, "img")


def test_convert_value():
    assert convert_value("130000000.0", int) == 130000000
    assert convert_value("0.0", int) == 0
    assert convert_value("", int) is None
    assert convert_value("0123", str) == "0123"
    with pytest.raises(ValueError):
        convert_value("1.5", int)


def test_load_metadata(tmp_path):
    f = tmp_path / "list.csv"
    f.write_text(",".join(METADATA_FIELDS) + "\n" + "2024,1.0,이름,,기관,d,,d,요약,hwp,a.hwp\n"
                 + ",0.0,이름,0.0,기관,d,,d,요약,hwp,b.hwp\n", encoding="utf-8")
    did, meta = load_metadata(f)["a.hwp"]
    assert did == "F000"
    assert (meta["notice_id"], meta["notice_round"], meta["budget"]) == ("2024", 1, None)
    _, meta = load_metadata(f)["b.hwp"]
    assert (meta["notice_round"], meta["budget"]) == (0, None)      # 0차는 그대로, 0원은 금액 모름


def test_to_spec():
    doc = sample()
    assert validate(doc) == []
    assert [b["type"] for b in doc["blocks"]] == ["cover", "toc", "text", "table", "image"]
    assert doc["blocks"][1]["attributes"]["entries"] == [{"title": "1. 개요", "level": 1, "page": 1}]
    assert doc["blocks"][2]["position"] == {"section": "1. 개요", "page_start": 3, "page_end": 4}
    assert doc["blocks"][3]["attributes"]["parent_block_id"] == "F000-cover"
    assert doc["blocks"][4]["attributes"]["image_path"] == "img/a.png"


def test_validate_finds_errors():
    doc = sample()
    doc["metadata"] = {**META, "budget": "1억"}
    doc["blocks"][2]["type"] = "title"
    doc["blocks"][3]["block_id"] = doc["blocks"][2]["block_id"]
    assert len(validate(doc)) == 3
