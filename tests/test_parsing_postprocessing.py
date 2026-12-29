"""후처리 결과·블록 ID·모델 입력과 검수 출력의 경계를 검사한다."""

from copy import deepcopy
from unittest.mock import Mock

from src.parsing.document_format import build_document
from src.parsing.document_input import METADATA_FIELDS
from src.parsing.inspection import output as inspection_output
from src.parsing.postprocessing import heading_detection
from src.parsing.postprocessing.pipeline import process_blocks


def test_processed_ids_are_reused_by_model_input_and_output(monkeypatch):
    blocks = [
        {"type": "text", "text": "  "},
        {"type": "text", "text": "사업 개요"},
        {"type": "image", "name": "a.png", "file": "a.png"},
        {"type": "text", "text": "제출 방법"},
    ]
    request = Mock(
        return_value={
            "answer": {
                "headings": [
                    {"block_id": "F000-b0001", "level": 1, "title": "사업 개요"},
                    {"block_id": "F000-b0003", "level": 2, "title": "제출 방법"},
                ]
            },
            "usage": {},
        }
    )
    monkeypatch.setattr(heading_detection, "request_structured_response", request)
    monkeypatch.setattr(
        inspection_output,
        "render_markdown",
        Mock(side_effect=AssertionError("운영 후처리는 검수 문서를 만들지 않는다")),
    )
    assert process_blocks(blocks, "F000", "sample.hwp") is blocks
    assert [b["block_id"] for b in blocks] == ["F000-b0001", "F000-b0002", "F000-b0003"]
    assert blocks[-1]["heading_path"] == ["사업 개요", "제출 방법"]
    model_input = request.call_args.args[3]
    assert "| F000-b0003 | text | 제출 방법 |" in model_input
    assert "F000-b0002" not in model_input  # 이미지는 제목 판단에서만 제외한다.
    before = deepcopy(blocks)
    metadata = {key: None for key, _ in METADATA_FIELDS.values()}
    document = build_document(blocks, "F000", "data/raw/documents/sample.hwp", metadata)
    assert blocks == before
    assert [b["block_id"] for b in document["blocks"]] == [
        b["block_id"] for b in blocks
    ]


def test_pdf_bookmarks_are_loaded_once_per_title_detection(monkeypatch):
    bookmarks = Mock(return_value=[[1, "사업 개요", 1]])
    monkeypatch.setattr(heading_detection, "bookmarks", bookmarks)
    request = Mock(return_value={"answer": {"headings": []}, "usage": {}})
    monkeypatch.setattr(heading_detection, "request_structured_response", request)
    blocks = [{"type": "text", "text": "사업 개요", "page": 1}]
    process_blocks(blocks, "F000", "sample.pdf")
    bookmarks.assert_called_once_with("sample.pdf")
    assert "## 책갈피\n| level | 제목 | 쪽 |" in request.call_args.args[3]


def test_inspection_explicitly_creates_markdown_and_summary(tmp_path):
    blocks = [{"type": "text", "text": "검수용 본문"}]
    markdown, summary = inspection_output.inspect_blocks(
        blocks, "F000", out_dir=tmp_path
    )
    assert markdown == "검수용 본문"
    assert summary["table_kinds"] == {}
    assert summary["headings"] == 0
    assert (tmp_path / "F000.md").read_text() == markdown
    assert (tmp_path / "F000.json").is_file()
