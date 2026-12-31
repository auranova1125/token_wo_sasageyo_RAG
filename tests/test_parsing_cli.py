"""표준 CLI 옵션이 HWP·PDF 파싱과 LLM 제목·도식 변환까지 연결되는지 검사한다."""

import csv
import importlib
import subprocess
import sys
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.document_input import load_documents
from src.parsing.extractors.pdf.source import PdfSource


def test_standard_command_preserves_llm_sections_and_mermaid_for_all_files(
    tmp_path, monkeypatch, capsys
):
    cli = importlib.import_module("src.parsing.__main__")
    parser = importlib.import_module("src.parsing.document_parser")
    pipeline = importlib.import_module("src.parsing.pipeline")
    headings = importlib.import_module("src.parsing.postprocessing.heading_detection")
    diagrams = importlib.import_module("src.parsing.diagrams.diagram_conversion")
    document_input = importlib.import_module("src.parsing.document_input")

    raw = tmp_path / "data/raw/documents"
    raw.mkdir(parents=True)
    csv_path = tmp_path / "data/raw/data_list.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=document_input.METADATA_FIELDS)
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

    def prepare_pdf(path, image_dir, document_id):
        image_dir.mkdir(parents=True)
        return nullcontext(PdfSource([], deepcopy(blocks), {}, []))

    pdf_extract = Mock(side_effect=prepare_pdf)
    monkeypatch.setattr(parser, "extract_olefile", hwp_extract)
    monkeypatch.setattr("src.parsing.document_parser.read_pdf", pdf_extract)
    monkeypatch.setattr(headings, "bookmarks", lambda path: [])
    heading_call = Mock(
        side_effect=lambda task, did, *args, **kwargs: {
            "answer": {
                "headings": [
                    {"block_id": f"{did}-b0001", "level": 1, "title": "사업 개요"},
                    {"block_id": f"{did}-b0002", "level": 2, "title": "검수 절차"},
                ]
            },
            "usage": {"input": 10, "output": 5, "reasoning": 0},
        }
    )
    monkeypatch.setattr(headings, "request_structured_response", heading_call)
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
    monkeypatch.setattr(diagrams, "resolve_diagram", diagram_answer)

    output = tmp_path / "data/parsed"
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    (config_dir / "parsing.yaml").write_text(
        "input_directory: data/raw/documents\noutput_directory: data/parsed\n"
        "image_directory: data/images\nmetadata_path: data/raw/data_list.csv\n"
        "headings: llm\ndiagrams: true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(cli, "CONFIG_PATH", config_dir / "parsing.yaml")
    monkeypatch.setattr(cli, "LOG_PATH", tmp_path / "artifacts/logs/parsing.jsonl")
    parse = Mock(wraps=parser.parse_document)
    monkeypatch.setattr(pipeline, "parse_document", parse)
    assert cli.main(["--all"]) == 0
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
    assert "성공 2건 / 실패 0건" in capsys.readouterr().out


@pytest.mark.parametrize("failed", [0, 1])
def test_cli_exit_code_and_scope_arguments(monkeypatch, capsys, failed):
    cli = importlib.import_module("src.parsing.__main__")
    result_type = importlib.import_module("src.parsing.schemas").ParsingResult
    config = object()
    run = Mock(return_value=result_type(Path("data/parsed"), 1, failed, 0))
    load = Mock(return_value=config)
    monkeypatch.setattr(cli, "configure_logging", Mock())
    monkeypatch.setattr(cli, "load_dotenv", Mock())
    monkeypatch.setattr(cli, "load_config", load)
    monkeypatch.setattr(cli, "run_pipeline", run)
    assert (
        cli.main(["F000", "--input-dir", "tmp/raw", "--output-dir", "tmp/parsed"])
        == failed
    )
    assert run.call_args.args == (config, ["F000"])
    assert load.call_args.kwargs["input_directory"] == "tmp/raw"
    assert load.call_args.kwargs["output_directory"] == "tmp/parsed"
    assert f"실패 {failed}건" in capsys.readouterr().out


def test_all_and_document_ids_are_mutually_exclusive():
    cli = importlib.import_module("src.parsing.__main__")
    with pytest.raises(SystemExit) as error:
        cli.main(["--all", "F000"])
    assert error.value.code == 2


@pytest.mark.parametrize("arguments", [[], ["--input-dir", "tmp/raw"]])
def test_cli_requires_scope_before_initialization(monkeypatch, arguments):
    cli = importlib.import_module("src.parsing.__main__")
    load = Mock()
    run = Mock()
    monkeypatch.setattr(cli, "load_config", load)
    monkeypatch.setattr(cli, "run_pipeline", run)
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)
    assert error.value.code == 2
    load.assert_not_called()
    run.assert_not_called()


def test_package_import_and_help_work_without_legacy_path_or_kordoc():
    code = "from src.parsing import pipeline; import sys; assert not any('kordoc' in name for name in sys.modules)"
    subprocess.run(
        [sys.executable, "-c", code], check=True, capture_output=True, text=True
    )
    result = subprocess.run(
        [sys.executable, "-m", "src.parsing", "--help"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "python -m src.parsing" in result.stdout
    assert "--input-dir" in result.stdout
    assert "--llm" not in result.stdout
