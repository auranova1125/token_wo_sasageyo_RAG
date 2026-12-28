"""표준 CLI 옵션이 HWP·PDF 파싱과 LLM 제목·도식 변환까지 연결되는지 검사한다."""

import csv
import importlib
import sys
from copy import deepcopy
from functools import partial
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.document_input import load_documents


def test_standard_command_preserves_llm_sections_and_mermaid_for_all_files(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))
    cli = importlib.import_module("parsing.parse_document")
    headings = importlib.import_module("parsing.llm_headings")
    diagrams = importlib.import_module("parsing.llm_diagrams")
    spec = importlib.import_module("parsing.spec")

    raw = tmp_path / "data/raw/documents"
    raw.mkdir(parents=True)
    csv_path = tmp_path / "data/raw/data_list.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=spec.METADATA_FIELDS)
        writer.writeheader()
        for filename in ("sample.hwp", "sample.pdf"):
            (raw / filename).touch()
            writer.writerow(
                {
                    "파일명": filename,
                    "파일형식": Path(filename).suffix[1:],
                    "발주 기관": "합성기관",
                }
            )

    blocks = [
        {"type": "text", "text": "사업 개요"},
        {"type": "text", "text": "검수 절차"},
        {"type": "text", "text": "미충족이면 보완 후 재검수합니다."},
        {
            "type": "table",
            "id": "t1",
            "rows": 1,
            "cols": 5,
            "caption": "검수 흐름",
            "parent": None,
            "cells": [
                {
                    "row": 0,
                    "col": col,
                    "rowspan": 1,
                    "colspan": 1,
                    "text": text,
                    "bg": None,
                    "borders": [text != "→"] * 4,
                }
                for col, text in enumerate(["접수", "→", "검토", "→", "승인"])
            ],
        },
    ]
    hwp_extract = Mock(side_effect=lambda *args: deepcopy(blocks))
    pdf_extract = Mock(side_effect=lambda *args: deepcopy(blocks))
    monkeypatch.setattr(cli, "extract_with_olefile", hwp_extract)
    monkeypatch.setattr(cli, "extract_pdf", pdf_extract)
    monkeypatch.setattr(headings, "bookmarks", lambda path: [])
    heading_call = Mock(
        side_effect=lambda task, did, *args: {
            "answer": {
                "headings": [
                    {"block_id": f"{did}-b0001", "level": 1, "title": "사업 개요"},
                    {"block_id": f"{did}-b0002", "level": 2, "title": "검수 절차"},
                ]
            },
            "usage": {"input": 10, "output": 5, "reasoning": 0},
        }
    )
    monkeypatch.setattr(headings, "call_llm", heading_call)
    mermaid = 'flowchart TD\n A["접수"] --> B["검토"] --> C["승인"]'
    diagram_answer = Mock(
        return_value={
            "connected": True,
            "kind": "흐름도",
            "reason": "순서가 있는 절차",
            "mermaid": mermaid,
            "source": "llm",
            "usage": {},
        }
    )
    monkeypatch.setattr(diagrams, "diagram_answer", diagram_answer)

    output = tmp_path / "data/parsed"
    images = tmp_path / "data/images"
    for name, value in {
        "ROOT": tmp_path,
        "RAW": raw,
        "CSV": csv_path,
        "OUT": output,
    }.items():
        monkeypatch.setattr(cli, name, value)
    # 함수의 이미지 루트 기본값 대신 임시 경로를 지정하여 실제 데이터 폴더를 건드리지 않는다.
    parse = Mock(wraps=partial(cli.parse_document, image_root=images))
    monkeypatch.setattr(cli, "parse_document", parse)
    monkeypatch.setattr(
        sys, "argv", ["parse_document.py", "--all", "--diagrams", "--llm"]
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 0
    assert parse.call_count == 2
    for call in parse.call_args_list:
        assert call.kwargs["headings"] == "llm"
        assert call.kwargs["diagrams"] is True
    hwp_extract.assert_called_once()
    pdf_extract.assert_called_once()
    assert heading_call.call_count == diagram_answer.call_count == 2

    documents = load_documents(output)
    assert [doc["document_id"] for doc in documents] == ["F000", "F001"]
    for document in documents:
        assert [block["type"] for block in document["blocks"]] == [
            "text",
            "text",
            "text",
            "diagram",
        ]
        assert document["blocks"][0]["position"]["section"] == "사업 개요"
        for block in document["blocks"][1:]:
            assert block["position"]["section"] == "사업 개요 > 검수 절차"
        assert document["blocks"][1]["attributes"]["heading_level"] == 2
        assert document["blocks"][1]["attributes"]["heading_from"] == "llm"
        assert mermaid in document["blocks"][-1]["content"]
        chunks = chunk_document(document, chunk_size=1500, chunk_overlap=150)
        assert chunks.iloc[-1]["position"]["section"] == "사업 개요 > 검수 절차"
        assert mermaid in chunks.iloc[-1]["content"]
    assert capsys.readouterr().out.count("규격 위반: 없음") == 2
