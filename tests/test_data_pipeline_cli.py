from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from src.data_pipeline import __main__ as cli


@pytest.mark.parametrize("args", [[], ["--help"], ["unknown"], ["show-chunk"]])
def test_usage_commands_do_not_prepare_data(args, monkeypatch, capsys):
    prepare = Mock()
    config = Mock()
    read = Mock()
    monkeypatch.setattr(cli, "prepare_data", prepare)
    monkeypatch.setattr(cli, "load_config", config)
    monkeypatch.setattr(cli, "read_chunks", read)

    if args:
        with pytest.raises(SystemExit) as error:
            cli.main(args)
        assert error.value.code == (0 if args == ["--help"] else 2)
    else:
        cli.main(args)
    output = capsys.readouterr()
    if args == ["show-chunk"]:
        assert "chunk_id" in output.err
    else:
        assert "run" in output.out + output.err
    assert "show-chunk" in output.out + output.err
    prepare.assert_not_called()
    config.assert_not_called()
    read.assert_not_called()


@pytest.mark.parametrize("found", [True, False])
def test_show_chunk_reads_without_running_pipeline_or_loading_credentials(
    monkeypatch, capsys, found
):
    chunk = {
        "chunk_id": "example-chunk",
        "document_id": "F000",
        "block_id": "text-001",
        "type": "text",
        "sequence_in_block": 1,
        "content": "원문 첫 줄\n원문 둘째 줄",
        "embedding_text": "실제 임베딩 입력",
        "source_path": "data/raw/documents/example.hwp",
        "parsed_document_file": "F000.json",
        "position": {"section": "제출 안내", "page_start": None},
        "metadata": {"project_name": "가상 사업"},
        "attributes": {"title": "제출 방식"},
    }
    read = Mock(return_value=pd.DataFrame([chunk] if found else []))
    prepare = Mock(side_effect=AssertionError("조회 중 파이프라인 실행"))
    load_dotenv = Mock()
    config = SimpleNamespace(storage=object())
    monkeypatch.setattr(cli, "configure_logging", Mock())
    monkeypatch.setattr(cli, "load_config", Mock(return_value=config))
    monkeypatch.setattr(cli, "read_chunks", read)
    monkeypatch.setattr(cli, "prepare_data", prepare)
    monkeypatch.setattr(cli, "load_dotenv", load_dotenv)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    if found:
        cli.main(["show-chunk", "example-chunk"])
    else:
        with pytest.raises(SystemExit) as error:
            cli.main(["show-chunk", "example-chunk"])
        assert error.value.code == 1
    read.assert_called_once_with(config.storage, chunk_ids=["example-chunk"])
    prepare.assert_not_called()
    load_dotenv.assert_not_called()
    output = capsys.readouterr().out
    if found:
        for expected in (
            chunk["content"],
            chunk["embedding_text"],
            chunk["source_path"],
            "제출 안내",
            "가상 사업",
            "제출 방식",
            "F000",
            "text-001",
        ):
            assert expected in output
    else:
        assert "청크를 찾을 수 없습니다: example-chunk" in output
