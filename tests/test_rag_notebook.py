import json
import logging
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.common.logging_utils import log_event
from src.rag.schemas import RagResult

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("fails", [False, True])
def test_notebook_runs_modules_and_inspects_logs_without_repeating_requests(
    tmp_path, monkeypatch, fails
):
    notebook = json.loads((PROJECT_ROOT / "notebooks/rag.ipynb").read_text())
    (tmp_path / "src/rag").mkdir(parents=True)
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs/rag.yaml").write_text(
        (PROJECT_ROOT / "configs/rag.yaml").read_text(), encoding="utf-8"
    )
    questions_path = tmp_path / "data/examples/questions.json"
    questions_path.parent.mkdir(parents=True)
    questions = [f"파일에서 불러온 질문 {index}" for index in range(9)]
    questions_path.write_text(
        json.dumps(questions, ensure_ascii=False), encoding="utf-8"
    )
    notebook_directory = tmp_path / "notebooks"
    notebook_directory.mkdir()
    monkeypatch.chdir(notebook_directory)
    monkeypatch.syspath_prepend(str(tmp_path))
    display = Mock()
    monkeypatch.setattr("IPython.display.display", display)
    chain = object()
    builder = Mock(return_value=chain)
    monkeypatch.setattr("src.rag.pipeline.build_rag_chain", builder)
    source = {
        "citation_id": "C1",
        "evidence_type": "content",
        "document_id": "F001",
        "file_name": "예시.hwp",
        "source_path": "data/raw/documents/예시.hwp",
        "block_id": "schedule-001",
    }
    expected = RagResult("M+3에는 개발을 수행합니다. [C1]", [source])
    failure = RuntimeError("테스트 실패")

    def run_question(question, prepared_chain):
        assert prepared_chain is chain
        log_event(
            "src.rag.retrieval",
            "retrieval_hit",
            rank=1,
            distance=0.1,
            document_id="F001",
            block_id="schedule-001",
            chunk_id="chunk-001",
            type="schedule",
        )
        log_event(
            "src.rag.context",
            "context_built",
            text_blocks=[{"type": "text", "text": "[C1] 개발: M+2~M+3"}],
            image_paths=[],
            sources=[source],
        )
        if fails:
            log_event("src.rag.generation", "generation_failed", reason="테스트 실패")
            raise failure
        log_event(
            "src.rag.generation",
            "generation_completed",
            answer=expected.answer,
            model_used=True,
        )
        return expected

    runner = Mock(side_effect=run_question)
    monkeypatch.setattr("src.rag.pipeline.run_rag", runner)
    logger = logging.getLogger("src.rag")
    handlers, level = logger.handlers[:], logger.level
    for handler in handlers:
        logger.removeHandler(handler)
    namespace = {"result": RagResult("이전 질문의 답변", [])}
    failure_count = 0
    try:
        for cell in notebook["cells"]:
            if cell["cell_type"] != "code":
                continue
            code = compile("".join(cell["source"]), f"rag.ipynb:{cell['id']}", "exec")
            try:
                exec(code, namespace)  # noqa: S102 - 저장소의 노트북 셀을 모의 API로 검증한다.
            except RuntimeError as error:
                if not fails or error is not failure:
                    raise
                failure_count += 1
    finally:
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
            handler.close()
        for handler in handlers:
            logger.addHandler(handler)
        logger.setLevel(level)

    builder.assert_called_once()
    assert failure_count == int(fails)
    runner.assert_called_once_with(namespace["question"], chain)
    assert namespace["questions"] == questions
    assert namespace["question"] == questions[namespace["question_index"]]
    assert namespace["project_root"] == tmp_path
    assert namespace["result"] is (None if fails else expected)
    assert namespace["retrieval_hits"]["rank"].tolist() == [1]
    assert not namespace["context_events"].empty
    assert display.call_count >= 4
    assert namespace["log_path"].is_file()
