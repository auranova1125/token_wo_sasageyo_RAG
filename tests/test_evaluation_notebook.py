import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.evaluation.config import load_config
from src.evaluation.pipeline import run_experiment

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "working_directory", [PROJECT_ROOT, PROJECT_ROOT / "notebooks"]
)
def test_notebook_inspects_question_set_without_api_or_database(
    monkeypatch, working_directory
):
    monkeypatch.chdir(working_directory)
    monkeypatch.setattr("IPython.display.display", Mock())
    api = Mock(side_effect=AssertionError("질문 검토 중 API 클라이언트 생성"))
    database = Mock(side_effect=AssertionError("질문 검토 중 DB 연결"))
    monkeypatch.setattr("openai.OpenAI", api)
    monkeypatch.setattr("chromadb.PersistentClient", database)
    notebook = json.loads((PROJECT_ROOT / "notebooks/evaluation.ipynb").read_text())
    namespace = {}
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            assert cell["execution_count"] is None
            assert not cell["outputs"]
            exec(  # noqa: S102 - 저장소의 노트북 셀을 API·DB 차단 상태에서 검증한다.
                compile("".join(cell["source"]), "evaluation.ipynb", "exec"), namespace
            )
    assert namespace["project_root"] == PROJECT_ROOT
    assert len(namespace["questions"]) == 10
    assert namespace["selected"].iloc[0]["question_id"] == "S001"
    assert namespace["experiment_directory"] is None
    api.assert_not_called()
    database.assert_not_called()


def test_experiment_checks_questions_before_opening_index(tmp_path, monkeypatch):
    config = load_config("configs/evaluation.yaml", project_root=PROJECT_ROOT)
    config = replace(config, output_directory=tmp_path / "results")
    index = Mock(side_effect=ValueError("합성 DB 미준비"))
    monkeypatch.setattr("src.evaluation.pipeline.inspect_index", index)
    with pytest.raises(ValueError, match="DB 미준비"):
        run_experiment(config)
    index.assert_called_once()
    assert not config.output_directory.exists()

    invalid = replace(config, questions_path=tmp_path / "missing.json")
    with pytest.raises(FileNotFoundError):
        run_experiment(invalid)
    assert not config.output_directory.exists()
