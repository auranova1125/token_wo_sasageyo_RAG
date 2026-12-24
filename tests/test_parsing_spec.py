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


def table(tid, parent, part, kind="data"):
    return {"type": "table", "id": tid, "parent": parent, "rows": 1, "cols": 1, "caption": "", "kind": kind,
            "cells": [cell("값")], "part": part}


def sample():
    schedule = {**table("2", None, "body", "schedule"),
                "bars": {"summary": ["분석: M+1 ~ M+2"]}}
    return to_spec([
        {"type": "text", "text": "사업명", "part": "cover"},
        table("1", None, "cover"),
        {"type": "text", "text": "1. 개요\t1", "part": "toc"},
        {"type": "text", "text": "1. 개요", "part": "body", "heading_path": ["1. 개요"], "page": 3, "page_end": 4},
        table("1-1", "1", "body"),
        {"type": "image", "name": "a.png", "file": "a.png", "part": "body"},
        schedule,
    ], "F000", "data/raw/documents/x.hwp", META, "data/images/F000")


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


def test_load_metadata_duplicates(tmp_path):
    f = tmp_path / "list.csv"
    f.write_text(",".join(METADATA_FIELDS) + "\n" + ",,이름,,기관B,d,,d,요약,hwp,b.hwp\n"
                 + "2024,0.0,이름,,기관A,d,,d,요약,hwp,a.hwp\n", encoding="utf-8")
    out = load_metadata(f, duplicates={"F000": "F001"})
    assert list(out) == ["a.hwp"]                                   # 빠지는 행은 없음, 번호는 그대로
    did, meta = out["a.hwp"]
    assert (did, meta["notice_id"], meta["organization"]) == ("F001", "2024", "기관A, 기관B")


def test_to_spec():
    doc = sample()
    assert validate(doc) == []
    assert [b["type"] for b in doc["blocks"]] == ["cover", "toc", "text", "table", "image", "schedule"]
    assert doc["blocks"][1]["attributes"]["entries"] == [{"title": "1. 개요", "level": 1, "page": 1}]
    assert doc["blocks"][2]["position"] == {"section": "1. 개요", "page_start": 3, "page_end": 4}
    assert doc["blocks"][3]["attributes"]["parent_block_id"] == "F000-cover"
    image = doc["blocks"][4]                     # 데이터 경로 규격: content와 position.image_path에 그림 경로
    assert image["content"] == image["position"]["image_path"] == "data/images/F000/a.png"
    assert image["attributes"] == {}
    assert "일정 막대 요약" in doc["blocks"][5]["content"]


def test_validate_finds_errors():
    doc = sample()
    doc["metadata"] = {**META, "budget": "1억"}
    doc["blocks"][2]["type"] = "title"
    doc["blocks"][3]["block_id"] = doc["blocks"][2]["block_id"]
    assert len(validate(doc)) == 3


def test_validate_paths(tmp_path):
    doc = sample()
    doc["document_id"] = "F0001"
    doc["source_path"] = "data\\raw\\documents\\x.hwp"
    doc["blocks"][4]["content"] = ""
    assert len(validate(doc)) == 3
    # root를 주면 원본·그림 파일이 실제로 있는지 본다
    (tmp_path / "data/raw/documents").mkdir(parents=True)
    (tmp_path / "data/raw/documents/x.hwp").write_bytes(b"")
    assert validate(sample(), tmp_path) == ["F000-b0003 그림 파일이 없음"]
    (tmp_path / "data/images/F000").mkdir(parents=True)
    (tmp_path / "data/images/F000/a.png").write_bytes(b"")
    assert validate(sample(), tmp_path) == []
