"""노트북이 독립 진입점으로 공통 파이프라인과 조회 함수를 사용하는지 검사한다."""

import json
from pathlib import Path
from unittest.mock import Mock

import dotenv
import IPython.display
import pandas as pd

from src.common import logging_utils
from src.data_pipeline import document_input
from src.parsing import config, pipeline
from src.parsing.schemas import ParsingResult


def test_notebook_cells_use_shared_modules_without_cli_or_real_api(
    tmp_path, monkeypatch
):
    root = Path(__file__).resolve().parents[1]
    notebook = json.loads((root / "notebooks/baseline/parsing.ipynb").read_text())
    cells = [
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    ]
    settings = config.ParsingConfig(
        root,
        tmp_path / "raw",
        tmp_path / "parsed",
        tmp_path / "images",
        tmp_path / "list.csv",
    )
    run = Mock(return_value=ParsingResult(settings.output_directory, 2, 0, 0))
    load = Mock(return_value=settings)
    show = Mock()
    documents = Mock(
        return_value=[
            {
                "metadata": {"organization": ["합성기관"]},
                "blocks": [
                    {
                        "block_id": "F024-b0001",
                        "type": "text",
                        "content": "합성 본문",
                        "position": {"section": "개요"},
                    }
                ],
            }
        ]
    )
    monkeypatch.setattr(config, "load_config", load)
    monkeypatch.setattr(pipeline, "run_pipeline", run)
    monkeypatch.setattr(logging_utils, "configure_logging", Mock())
    monkeypatch.setattr(
        logging_utils,
        "read_logs",
        Mock(
            return_value=pd.DataFrame(
                [
                    {
                        "event": "parsing_run_completed",
                        "run_id": "sample",
                        "elapsed_seconds": 1,
                        "input_tokens": 10,
                        "output_tokens": 5,
                        "total_tokens": 15,
                        "token_usage_complete": True,
                    }
                ]
            )
        ),
    )
    monkeypatch.setattr(document_input, "load_documents", documents)
    monkeypatch.setattr(dotenv, "load_dotenv", Mock())
    monkeypatch.setattr(IPython.display, "display", show)
    monkeypatch.chdir(root / "notebooks/baseline")
    namespace = {}
    for index, source in enumerate(cells):
        exec(compile(source, f"parsing.ipynb:cell{index}", "exec"), namespace)  # noqa: S102 - 저장소의 노트북 셀을 모의 의존성으로 검증한다.
    assert namespace["PROJECT_ROOT"] == root
    run.assert_called_once_with(settings, ["F024", "F050"], progress=print)
    documents.assert_called_once_with(settings.output_directory / "F024.json")
    assert namespace["blocks"].iloc[0]["content_length"] == len("합성 본문")
    assert show.call_count >= 4
    namespace["document_ids"] = []
    namespace["run_all"] = True
    exec(compile(cells[2], "parsing.ipynb:run", "exec"), namespace)  # noqa: S102 - 동일 실행 셀의 전체 범위 호출을 검증한다.
    assert run.call_args.args == (settings, [])


def test_notebook_rejects_ambiguous_scope_before_run(monkeypatch):
    import pytest

    root = Path(__file__).resolve().parents[1]
    notebook = json.loads((root / "notebooks/baseline/parsing.ipynb").read_text())
    cell = next(
        "".join(c["source"])
        for c in notebook["cells"]
        if c["cell_type"] == "code" and "result = run_pipeline" in "".join(c["source"])
    )
    run = Mock()
    for run_all, document_ids in ((False, []), (True, ["F024"])):
        with pytest.raises(ValueError, match="문서 ID"):
            exec(  # noqa: S102 - 저장소 노트북 셀을 모의 의존성으로 검증한다.
                compile(cell, "parsing.ipynb:run", "exec"),
                {"run_all": run_all, "document_ids": document_ids, "run_pipeline": run},
            )
    run.assert_not_called()
