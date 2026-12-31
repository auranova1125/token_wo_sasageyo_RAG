import base64
import json
import logging
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from langchain_core.messages import HumanMessage, convert_to_openai_messages
from PIL import Image

from src.common.schemas import DocumentMetadata
from src.rag.config import ContextConfig
from src.rag.pipeline import build_ranked_context

CONFIG = ContextConfig(
    image_directory=Path("data/images"),
    metadata_fields=(
        "project_name",
        "organization",
        "budget",
        "notice_id",
        "notice_round",
        "published_date",
        "bid_start_date",
        "bid_end_date",
        "file_name",
    ),
)


@pytest.fixture
def image_path(tmp_path):
    image_path = tmp_path / "data/images/F002/example.png"
    image_path.parent.mkdir(parents=True)
    Image.new("RGB", (32, 32), "blue").save(image_path)
    return image_path


@pytest.fixture
def chunks(image_path):
    metadata = {field: None for field in DocumentMetadata.__annotations__}
    metadata.update(
        project_name="가상 사업",
        organization=["가상기관", "공동 발주기관"],
        budget=0,
        notice_id="SAMPLE-001",
        notice_round=0,
        summary="컨텍스트에 포함하지 않을 요약",
        file_format="컨텍스트에 포함하지 않을 형식",
    )
    return pd.DataFrame(
        [
            {
                "rank": index + 1,
                "distance": 0.1 * index,
                "chunk_id": f"chunk-{index}",
                "document_id": "F001" if index < 4 else "F002",
                "block_id": f"block-{index}",
                "type": block_type,
                "sequence_in_block": 0,
                "content": content,
                "embedding_text": "컨텍스트에 포함하지 않을 검색용 텍스트",
                "source_path": f"data/raw/documents/F{1 if index < 4 else 2:03}.hwp",
                "metadata": {
                    **metadata,
                    "file_name": f"F{1 if index < 4 else 2:03}.hwp",
                },
                "position": {"page_start": None, "page_end": None, "section": "본문"},
                "attributes": {
                    "title": "시스템 구성도",
                    "generated_image_caption": "사용자가 업무 서버에 접속하는 그림",
                }
                if block_type == "image"
                else {"title": f"제목 {index}", "unit": "점"},
            }
            for index, (block_type, content) in enumerate(
                [
                    ("text", "  제안서는 전자조달시스템에 제출합니다.\n"),
                    (
                        "table",
                        "| 항목 | 배점 |\n| --- | --- |\n" + "| 보안 | 10 |\n" * 200,
                    ),
                    (
                        "schedule",
                        "| 업무 | M+1 | M+2 |\n| 개발 | ■ | ■ |\n■는 수행 기간이다.",
                    ),
                    (
                        "diagram",
                        '검수 절차\n```mermaid\nflowchart TD\n A["요청"] --> B["검수"]\n```',
                    ),
                    ("image", "example.png"),
                ]
            )
        ]
    )


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ({"page_start": 5, "page_end": 5}, "인쇄 5쪽 · 파일 8페이지"),
        ({"page_start": 5, "page_end": 7}, "인쇄 5~7쪽 · 파일 8페이지"),
        ({"page_start": None, "page_end": None}, "파일 8페이지"),
    ],
)
def test_pdf_pages_survive_context_and_display(
    chunks, tmp_path, capsys, printed, expected
):
    from main import print_result
    from src.rag.context import format_source_pages
    from src.rag.schemas import RagResult

    chunks.at[0, "position"] = {"page_start": 8, "page_end": 8}
    chunks.at[0, "attributes"] = {"printed_page_range": printed}
    context = build_ranked_context(chunks.iloc[:1], CONFIG, project_root=tmp_path)
    source = context.sources[-1]
    assert (
        format_source_pages(source["position"], source.get("printed_page_range"))
        == expected
    )
    print_result(RagResult("위치 [C1]", [source]))
    assert expected in capsys.readouterr().out


def test_context_preserves_whole_content_attributes_and_source_positions(
    chunks, tmp_path
):
    chunks.at[0, "position"] = {"page_start": 3, "page_end": 4, "section": "제출 방식"}
    chunks.at[1, "attributes"] = {
        "title": "평가 기준",
        "cells": [
            {"row": 0, "col": 0, "rowspan": 2, "content": "보안", "bg": "#EEE"},
            {"row": 0, "col": 1, "text": "배점", "borders": {"left": "solid"}},
            {"row": 1, "col": 1, "text": "별도 기준", "_sources": [{"page": 1}]},
        ],
    }
    for index in (2, 3):
        chunks.at[index, "attributes"] = {"cells": [{"bg": "#EEE", "text": "원본"}]}
    before = deepcopy(chunks.to_dict("records"))
    context = build_ranked_context(chunks, CONFIG, project_root=tmp_path)

    body_blocks = [
        block for block in context.content if "청크 원문\n" in block.get("text", "")
    ]
    assert len(body_blocks) == 4
    for block, original in zip(body_blocks, chunks.iloc[:4]["content"], strict=True):
        assert block["text"].endswith(original)
    assert '"rowspan": 2' in body_blocks[1]["text"]
    assert "별도 기준" in body_blocks[1]["text"]
    assert all(
        key not in body_blocks[1]["text"] for key in ("#EEE", "borders", "_sources")
    )
    assert body_blocks[1]["text"].count("배점") == 1
    assert all("#EEE" in block["text"] for block in body_blocks[2:])
    assert "flowchart TD" in body_blocks[3]["text"]
    sources = [
        source for source in context.sources if source["evidence_type"] == "content"
    ]
    assert sources[0]["position"] == {
        "page_start": 3,
        "page_end": 4,
        "section": "제출 방식",
    }
    assert sources[1]["position"] == {"section": "본문"}
    assert [source["chunk_id"] for source in sources] == chunks.iloc[:4][
        "chunk_id"
    ].tolist()
    assert chunks.to_dict("records") == before


def test_metadata_is_once_per_document_and_distinct_from_block_evidence(
    chunks, tmp_path
):
    context = build_ranked_context(chunks, CONFIG, project_root=tmp_path)
    metadata_sources = [s for s in context.sources if s["evidence_type"] == "metadata"]
    assert [s["document_id"] for s in metadata_sources] == ["F001", "F002"]
    for source in metadata_sources:
        assert not {"chunk_id", "block_id", "position"} & source.keys()
    for block in context.content[:2]:
        selected = json.loads(block["text"].split("\n", 2)[2])
        assert selected["budget"] == 0
        assert selected["notice_round"] == 0
        assert selected["organization"] == ["가상기관", "공동 발주기관"]
        assert "published_date" not in selected
        assert "summary" not in selected
        assert "file_format" not in selected
    text = "\n".join(
        block["text"] for block in context.content if block["type"] == "text"
    )
    assert "컨텍스트에 포함하지 않을" not in text
    ids = [source["citation_id"] for source in context.sources]
    assert ids == ["D1", "D2", "C1", "C2", "C3", "C4", "C5"]
    for citation_id in ids:
        assert f"[{citation_id}]" in text


def test_original_image_bytes_reach_openai_message_content(
    chunks, tmp_path, image_path
):
    context = build_ranked_context(chunks, CONFIG, project_root=tmp_path)
    image = next(block for block in context.content if block["type"] == "image")
    original = image_path.read_bytes()
    assert base64.b64decode(image["base64"]) == original
    assert image["mime_type"] == "image/png"
    message = HumanMessage(content_blocks=context.content)
    converted = convert_to_openai_messages(message)
    image_input = next(
        part for part in converted["content"] if part["type"] == "image_url"
    )
    assert image_input["image_url"]["url"] == f"data:image/png;base64,{image['base64']}"
    source = next(s for s in context.sources if s["evidence_type"] == "image")
    assert source["image_path"] == "data/images/F002/example.png"
    assert "생성 캡션은 보조 설명" in context.content[-2]["text"]
    assert context.content[-2]["text"].count("사용자가 업무 서버에 접속하는 그림") == 1
    assert "generated_image_caption" in context.content[-2]["text"]


@pytest.mark.parametrize(
    "format,mime",
    [
        ("PNG", "image/png"),
        ("JPEG", "image/jpeg"),
        ("WEBP", "image/webp"),
        ("GIF", "image/gif"),
    ],
)
def test_image_mime_comes_from_actual_file_format(
    chunks, tmp_path, image_path, format, mime
):
    # 확장자는 PNG로 유지해도 실제 파일 형식을 사용한다.
    Image.new("RGB", (32, 32), "blue").save(image_path, format=format)
    context = build_ranked_context(chunks.iloc[[-1]], CONFIG, project_root=tmp_path)
    image = next(block for block in context.content if block["type"] == "image")
    assert image["mime_type"] == mime


@pytest.mark.parametrize(
    "failure", ["missing", "corrupt", "unsupported", "animated", "absolute", "outside"]
)
def test_bad_image_is_logged_and_other_evidence_survives(
    chunks, tmp_path, image_path, caplog, failure
):
    path = image_path
    if failure == "missing":
        path.unlink()
    elif failure == "corrupt":
        path.write_bytes(b"not an image")
    elif failure == "unsupported":
        Image.new("RGB", (32, 32)).save(path, format="BMP")
    elif failure == "animated":
        Image.new("RGB", (32, 32), "blue").save(
            path,
            format="GIF",
            save_all=True,
            append_images=[Image.new("RGB", (32, 32), "red")],
            duration=100,
        )
    elif failure == "absolute":
        chunks.at[4, "content"] = str(path)
    else:
        chunks.at[4, "content"] = "../outside.png"

    context = build_ranked_context(chunks, CONFIG, project_root=tmp_path)
    assert len(context.sources) == 6
    assert all(source["evidence_type"] != "image" for source in context.sources)
    assert all(block["type"] == "text" for block in context.content)
    text = "\n".join(block["text"] for block in context.content)
    assert "이 이미지의 내용은 확인하지 못했습니다" in text
    assert "사용자가 업무 서버에 접속하는 그림" not in text
    event = next(
        r.event_payload
        for r in caplog.records
        if r.event_payload["event"] == "context_image_failed"
    )
    assert event["document_id"] == "F002"
    assert event["block_id"] == "block-4"
    assert event["chunk_id"] == "chunk-4"


def test_missing_caption_keeps_valid_original_image(chunks, tmp_path, caplog):
    chunks.at[4, "attributes"] = {}
    context = build_ranked_context(chunks.iloc[[-1]], CONFIG, project_root=tmp_path)
    assert context.content[-1]["type"] == "image"
    assert context.sources[-1]["evidence_type"] == "image"
    assert caplog.records[-1].event_payload["event"] == "context_image_caption_missing"


def test_skipped_image_does_not_renumber_later_chunks(chunks, tmp_path, image_path):
    image_path.unlink()
    hits = chunks.iloc[[0, 4, 1]].copy()
    hits["rank"] = [1, 2, 3]
    context = build_ranked_context(hits, CONFIG, project_root=tmp_path)
    assert [s["citation_id"] for s in context.sources] == ["D1", "D2", "C1", "C3"]
    assert context.content[-1]["text"].startswith("[C3] 청크 원문")


def test_no_usable_evidence_returns_no_sources(chunks, tmp_path, image_path):
    chunks.at[4, "metadata"] = {
        field: None for field in DocumentMetadata.__annotations__
    }
    image_path.unlink()
    context = build_ranked_context(chunks.iloc[[-1]], CONFIG, project_root=tmp_path)
    assert context.sources == []
    assert "자료 누락 안내(답변 근거 아님)" in context.content[0]["text"]
    empty = build_ranked_context(pd.DataFrame(), CONFIG, project_root=tmp_path)
    assert empty.content == []
    assert empty.sources == []


def test_context_logs_actual_text_and_image_reference_without_base64(
    chunks, tmp_path, caplog
):
    with caplog.at_level(logging.INFO, logger="src.rag.context"):
        context = build_ranked_context(chunks, CONFIG, project_root=tmp_path)
    event = caplog.records[-1].event_payload
    image = next(block for block in context.content if block["type"] == "image")
    assert event["event"] == "context_built"
    assert event["source_count"] == 7
    assert event["image_count"] == 1
    assert event["image_paths"] == ["data/images/F002/example.png"]
    assert event["sources"] == context.sources
    assert event["text_blocks"] == [
        block for block in context.content if block["type"] == "text"
    ]
    assert image["base64"] not in json.dumps(event)


def test_selected_fields_and_citations_are_stable_between_calls(chunks, tmp_path):
    config = replace(CONFIG, metadata_fields=("budget",))
    first = build_ranked_context(chunks, config, project_root=tmp_path)
    second = build_ranked_context(chunks, config, project_root=tmp_path)
    assert first == second
    assert json.loads(first.content[0]["text"].split("\n", 2)[2]) == {"budget": 0}


def test_empty_body_is_skipped_without_removing_document_metadata(
    chunks, tmp_path, caplog
):
    chunks.at[0, "content"] = "  "
    context = build_ranked_context(chunks.iloc[[0]], CONFIG, project_root=tmp_path)
    assert [s["evidence_type"] for s in context.sources] == ["metadata"]
    assert caplog.records[-1].event_payload["event"] == "context_chunk_skipped"


def test_image_root_comes_from_config_and_position_path_is_not_used(
    chunks, tmp_path, image_path, monkeypatch
):
    config = replace(CONFIG, image_directory=Path("data/synthetic_examples/images"))
    destination = tmp_path / config.image_directory / "F002" / "example.png"
    destination.parent.mkdir(parents=True)
    image_path.rename(destination)
    chunks.at[4, "position"] = {
        "section": "시스템 구성도",
        "image_path": "data/images/unused.png",
    }
    notebook_directory = tmp_path / "notebooks"
    notebook_directory.mkdir()
    monkeypatch.chdir(notebook_directory)
    context = build_ranked_context(chunks, config, project_root=tmp_path)
    assert context.content[-1]["type"] == "image"
    source = context.sources[-1]
    assert source["image_path"] == "data/synthetic_examples/images/F002/example.png"
    assert source["position"]["image_path"] == "data/images/unused.png"
    model_text = "\n".join(
        block["text"] for block in context.content if block["type"] == "text"
    )
    assert "data/synthetic_examples/images" not in model_text
    assert "data/images/unused.png" not in model_text
    assert '"image_path"' not in model_text
    assert "[C5] 원본 이미지" in model_text


def test_position_image_paths_stay_in_sources_for_non_image_blocks(chunks, tmp_path):
    chunks.at[0, "position"] = {"image_path": "data/images/F001/unused.png"}
    context = build_ranked_context(chunks.iloc[[0]], CONFIG, project_root=tmp_path)
    assert context.sources[-1]["position"] == {
        "image_path": "data/images/F001/unused.png"
    }
    assert "image_path" not in context.content[-1]["text"]
    assert "unused.png" not in context.content[-1]["text"]
