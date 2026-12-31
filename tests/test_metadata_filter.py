import json
import logging
from contextlib import ExitStack
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from src.rag import pipeline
from src.rag.config import (
    ContextConfig,
    GenerationConfig,
    MetadataFilterConfig,
    RagConfig,
    RetrievalConfig,
)
from src.rag.schemas import RagContext, RetrievedChunk
from src.rag.search import metadata_filter, tool
from src.rag.search.metadata_filter import (
    AMBIGUOUS,
    NO_CONDITION,
    NOT_FOUND,
    PROJECT_MISMATCH,
    VALUE_MISMATCH,
    QueryConditions,
    load_catalog,
    select_documents,
)

DOCUMENTS = {
    "F001": {
        "project_name": "학사 정보시스템 구축 용역",
        "organization": ["기관 가"],
        "budget": 1_000_000_000,
        "bid_end_date": "2024-06-10 17:00:00",
        "published_date": "2024-05-01 00:00:00",
        "bid_start_date": "2024-06-01 10:00:00",
        "notice_id": "A-001",
        "notice_round": 0,
        "summary": "학사 관리 화면을 새로 만든다.",
        "body": ["시범 운영 후 GPT 기반 고정학습 챗봇을 연다.", "공통 약칭 ZETA"],
    },
    "F002": {
        "project_name": "누리집 유지보수",
        "organization": ["기관 가", "기관 나"],
        "budget": 50_000_000,
        "bid_end_date": "2024-07-10 17:00:00",
        "published_date": "2024-07-01 00:00:00",
        "bid_start_date": None,
        "notice_id": "A-002",
        "notice_round": 1,
        "summary": "누리집 장애를 점검한다.",
        "body": ["월 1회 점검한다.", "공통 약칭 ZETA"],
    },
    "F003": {
        "project_name": "하천 감시 시스템",
        "organization": ["기관 다"],
        "budget": 1,
        "bid_end_date": None,
        "published_date": "2025-01-05 00:00:00",
        "bid_start_date": None,
        "notice_id": None,
        "notice_round": None,
        "summary": "CCTV로 홍수를 감시한다.",
        "body": ["내부 약칭은 OMEGA로 한다."],
    },
}


@pytest.fixture
def documents_directory(tmp_path):
    directory = tmp_path / "parsed"
    directory.mkdir()
    for document_id, values in DOCUMENTS.items():
        metadata = {key: value for key, value in values.items() if key != "body"}
        blocks = [{"type": "text", "content": text} for text in values["body"]]
        blocks.append(
            {
                "type": "image",
                "content": "그림.png",
                "attributes": {"generated_image_caption": f"{document_id} 전용 도면"},
            }
        )
        (directory / f"{document_id}.json").write_text(
            json.dumps(
                {"document_id": document_id, "metadata": metadata, "blocks": blocks},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return directory


@pytest.fixture
def catalog(documents_directory):
    return load_catalog(documents_directory)


def conditions(**values):
    return QueryConditions(**(dict.fromkeys(QueryConditions.model_fields) | values))


HAKSA = "학사 정보시스템 구축 용역"


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"project_names": [HAKSA]}, ("F001",)),
        ({"project_names": ["학사 정보시스템"]}, ("F001",)),  # 이름을 줄여 적음
        ({"organizations": ["기관 나"]}, ("F002",)),  # 둘째 발주 기관
        ({"organizations": ["기관 가"]}, ("F001", "F002")),
        ({"project_names": [HAKSA], "organizations": ["기관 가"]}, ("F001",)),
        ({"project_names": [HAKSA, "하천 감시 시스템"]}, ("F001", "F003")),
        # 메타데이터에 없는 이름은 본문과 그림 설명에서 찾는다.
        (
            {"organizations": ["기관 가"], "unmatched_names": ["GPT 기반 챗봇"]},
            ("F001",),
        ),
        ({"unmatched_names": ["OMEGA 사업"]}, ("F003",)),
        ({"unmatched_names": ["F002 전용 도면"]}, ("F002",)),
        # 금액은 10% 안쪽이면 같다.
        ({"budget": 1_050_000_000}, ("F001",)),
        ({"budget_max": 100_000_000}, ("F002",)),
        (
            {
                "organizations": ["기관 가"],
                "deadline_from": date(2024, 7, 1),
                "deadline_to": date(2024, 7, 10),
            },
            ("F002",),
        ),
        ({"published_from": date(2025, 1, 1)}, ("F003",)),
        ({"bid_start_to": date(2024, 6, 1)}, ("F001",)),
        ({"notice_id": "A-002"}, ("F002",)),
        ({"notice_round": 1}, ("F002",)),
        ({"notice_round": 0}, ("F001",)),
        ({"summary_keywords": ["CCTV", "홍수"]}, ("F003",)),
        # 문서 값이 비어 있으면 다르다고 보지 않는다.
        ({"project_names": ["하천 감시 시스템"], "budget": 900}, ("F003",)),
        ({"project_names": ["하천 감시 시스템"], "notice_id": "Z"}, ("F003",)),
        # 요약에 없는 말만으로는 멈추지 않는다.
        ({"project_names": [HAKSA], "summary_keywords": ["만족도"]}, ("F001",)),
    ],
)
def test_conditions_select_documents(catalog, values, expected):
    selection = select_documents(conditions(**values), catalog)
    assert selection.document_ids == expected
    assert selection.message is None


@pytest.mark.parametrize(
    ("values", "reason", "candidates"),
    [
        (
            {"project_names": [HAKSA], "organizations": ["기관 다"]},
            PROJECT_MISMATCH,
            ("F001", "F003"),
        ),
        (
            {
                "project_names": [HAKSA, "누리집 유지보수"],
                "organizations": ["기관 다"],
            },
            PROJECT_MISMATCH,
            ("F001", "F002", "F003"),
        ),
        ({"project_names": [HAKSA], "budget": 10}, VALUE_MISMATCH, ("F001",)),
        ({"project_names": [HAKSA], "notice_id": "Z"}, VALUE_MISMATCH, ("F001",)),
        ({"unmatched_names": ["우주선 발사장 사업"]}, NOT_FOUND, ()),
        ({"unmatched_names": ["사업"]}, NOT_FOUND, ()),
        (
            {"organizations": ["기관 나"], "unmatched_names": ["우주선"]},
            NOT_FOUND,
            ("F002",),
        ),
        ({"notice_id": "없는 번호"}, NOT_FOUND, ()),
        ({"unmatched_names": ["ZETA"]}, AMBIGUOUS, ("F001", "F002")),
        ({"summary_keywords": ["한다"]}, AMBIGUOUS, ("F002", "F003")),
    ],
)
def test_conflicts_and_unknown_names_return_guidance(
    catalog, values, reason, candidates
):
    selection = select_documents(conditions(**values), catalog)
    assert selection.reason == reason
    assert selection.document_ids == ()
    assert selection.candidates == candidates
    for document_id in candidates:
        assert catalog[document_id].project_name in selection.message


@pytest.mark.parametrize("values", [{}, {"summary_keywords": ["하도급"]}])
def test_question_without_conditions_searches_all_documents(catalog, values):
    selection = select_documents(conditions(**values), catalog)
    assert selection.reason == NO_CONDITION
    assert selection.document_ids is None
    assert selection.message is None


def test_guidance_shows_unknown_budget_instead_of_placeholder(catalog):
    selection = select_documents(conditions(summary_keywords=["한다"]), catalog)
    assert "하천 감시 시스템 (기관 다, 금액 모름)" in selection.message


def test_instructions_do_not_pair_projects_with_organizations(catalog):
    text = metadata_filter.build_instructions(catalog)
    projects, organizations = text.split("\n[사업명 목록]\n")[1].split(
        "\n[기관명 목록]\n"
    )
    assert projects.split("\n")[:3] == ["누리집 유지보수", "하천 감시 시스템", HAKSA]
    assert organizations.split("\n") == ["기관 가", "기관 나", "기관 다"]


def test_file_fields_are_not_asked():
    """문서 안의 표 이름을 파일명으로 적는 일이 있어 두 칸을 뺐다."""
    assert not {"file_name", "file_format"} & set(QueryConditions.model_fields)
    assert "file_" not in metadata_filter.FILTER_PROMPT


def test_every_field_is_explained_in_prompt():
    for name in QueryConditions.model_fields:
        assert name in metadata_filter.FILTER_PROMPT


def test_missing_documents_are_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_catalog(tmp_path)


@pytest.fixture
def rag(tmp_path, documents_directory, monkeypatch):
    """LLM과 검색만 가짜로 바꾼 필터 켠 RAG."""
    client = Mock()
    usage = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}

    def reply(**values):
        client.responses.parse.return_value = SimpleNamespace(
            output_parsed=conditions(**values),
            model="gpt-6-luna",
            usage=SimpleNamespace(model_dump=lambda: usage),
        )

    retrieve = Mock(return_value=pd.DataFrame({"chunk_id": ["c1"]}))
    context = RagContext(
        content=[{"type": "text", "text": "[C1] 근거"}],
        sources=[{"citation_id": "C1", "document_id": "F001"}],
    )
    respond = Mock(return_value=AIMessage(content="답변 [C1]"))
    model = RunnableLambda(lambda messages: respond(messages))
    model.model_name = "gpt-6-luna"
    monkeypatch.setattr(tool, "OpenAI", Mock(return_value=client))
    monkeypatch.setattr(tool, "open_collection", Mock())
    monkeypatch.setattr(tool, "retrieve_chunks", retrieve)
    monkeypatch.setattr(pipeline, "build_ranked_context", Mock(return_value=context))
    monkeypatch.setattr(tool, "create_model", Mock(return_value=model))

    def config(enabled=True):
        return RagConfig(
            project_root=tmp_path,
            retrieval=RetrievalConfig(tmp_path, "rfp_chunks", "embedding", 10),
            context=ContextConfig(("budget",), Path("data/images")),
            generation=GenerationConfig("gpt-6-luna"),
            metadata_filter=MetadataFilterConfig(
                enabled, "gpt-6-luna", documents_directory
            ),
        )

    capture = {}
    with ExitStack() as resources:
        yield SimpleNamespace(
            client=client,
            reply=reply,
            retrieve=retrieve,
            respond=respond,
            capture=capture,
            config=config,
            open=lambda **options: resources.enter_context(
                pipeline.open_rag_chain(config(**options), capture=capture)
            ),
        )


def test_selected_documents_limit_search(rag):
    rag.reply(project_names=[HAKSA])
    result = pipeline.run_rag("제출 서류는?", rag.open())
    assert result.answer == "답변 [C1]"
    assert rag.retrieve.call_args.kwargs["document_ids"] == ("F001",)
    call = rag.client.responses.parse.call_args.kwargs
    assert call["store"] is False
    assert call["input"] == "제출 서류는?"


@pytest.mark.parametrize(
    "second, expected",
    [
        ({"project_names": [HAKSA]}, ("F001",)),
        ({"unmatched_names": ["ZETA"]}, ()),
        ({}, ()),
    ],
)
def test_name_resolution_retries_once_without_passing_candidates(rag, second, expected):
    parse = rag.client.responses.parse
    rag.reply(unmatched_names=["ZETA"])
    first = parse.return_value
    rag.reply(**second)
    parse.side_effect = [first, parse.return_value]
    question = "ZETA 학사 사업의 SFR-016은?"
    result = pipeline.run_rag(question, rag.open())
    assert parse.call_count == 2
    assert all(c.kwargs["input"] == question for c in parse.call_args_list)
    assert "ZETA" not in parse.call_args.kwargs["instructions"]
    if expected:
        assert rag.retrieve.call_args.kwargs["document_ids"] == expected
    else:
        rag.retrieve.assert_not_called()
        assert "어느 사업" in result.answer


def test_no_condition_searches_everything(rag):
    rag.reply()
    pipeline.run_rag("하도급이 무엇인가요?", rag.open())
    rag.client.responses.parse.assert_called_once()
    assert rag.retrieve.call_args.kwargs["document_ids"] is None


def test_disabled_filter_does_not_call_llm(rag):
    pipeline.run_rag("제출 서류는?", rag.open(enabled=False))
    rag.client.responses.parse.assert_not_called()
    assert rag.retrieve.call_args.kwargs["document_ids"] is None


def test_saved_rankings_bypass_filter_and_database(rag, monkeypatch):
    monkeypatch.setattr(tool, "open_collection", Mock(side_effect=AssertionError))
    saved = Mock(return_value=pd.DataFrame({"chunk_id": ["c1"]}))
    with pipeline.open_rag_chain(rag.config(), retriever=saved) as chain:
        result = pipeline.run_rag("제출 서류는?", chain)
    assert result.answer == "답변 [C1]"
    saved.assert_called_once_with("제출 서류는?")
    rag.client.responses.parse.assert_not_called()
    rag.retrieve.assert_not_called()


@pytest.mark.parametrize("stop", [False, True])
def test_integrated_search_uses_selected_documents_once(rag, monkeypatch, stop):
    config = rag.config()
    config = replace(
        config,
        retrieval=replace(
            config.retrieval,
            multi_query=True,
            rerank=True,
            rerank_types=("schedule", "diagram"),
        ),
    )
    augment = Mock(return_value=rag.retrieve.return_value)
    rerank = Mock(return_value=rag.retrieve.return_value)
    monkeypatch.setattr(tool, "augment_rrf_candidates", augment)
    monkeypatch.setattr(tool, "rerank_chunks", rerank)
    search = Mock(return_value=rag.retrieve.return_value)
    monkeypatch.setattr(tool, "retrieve_multi_query_chunks", search)
    rag.reply(project_names=[HAKSA], organizations=["기관 다"] if stop else None)
    with pipeline.open_rag_chain(config) as chain:
        result = pipeline.run_rag("제출 서류는?", chain)
    rag.client.responses.parse.assert_called_once()
    rag.retrieve.assert_not_called()
    if stop:
        search.assert_not_called()
        augment.assert_not_called()
        rerank.assert_not_called()
        rag.respond.assert_not_called()
        assert not result.sources
    else:
        search.assert_called_once()
        augment.assert_called_once()
        assert augment.call_args.kwargs["document_ids"] == ("F001",)
        rerank.assert_called_once()
        assert search.call_args.kwargs["document_ids"] == ("F001",)
        assert result.answer == "답변 [C1]"


def test_stopped_question_skips_search_and_answer_and_is_logged(rag, caplog):
    rag.reply(project_names=[HAKSA], organizations=["기관 다"])
    with caplog.at_level(logging.INFO, logger="src.rag"):
        result = pipeline.run_rag("기관 다의 학사 정보시스템 예산은?", rag.open())
    assert "서로 맞지 않습니다" in result.answer
    assert result.sources == []
    rag.retrieve.assert_not_called()
    rag.respond.assert_not_called()
    # 평가 코드가 검색 실패가 아니라 빈 결과로 저장할 수 있어야 한다.
    assert list(rag.capture["chunks"].columns) == list(RetrievedChunk.__annotations__)
    assert rag.capture["chunks"].empty
    assert rag.capture["context"] == RagContext(content=[], sources=[])
    assert rag.capture["answer"] == result.answer
    events = {r.event_payload["event"]: r.event_payload for r in caplog.records}
    assert events["metadata_filter_completed"]["stopped"] is True
    assert events["metadata_filter_completed"]["result"] == PROJECT_MISMATCH
    assert events["rag_run_completed"]["total_tokens"] == 12


def test_filter_api_error_is_logged_and_not_hidden(rag, caplog):
    rag.client.responses.parse.side_effect = RuntimeError("API 실패")
    chain = rag.open()
    with pytest.raises(RuntimeError, match="API 실패"):
        pipeline.run_rag("제출 서류는?", chain)
    rag.retrieve.assert_not_called()
    events = [r.event_payload["event"] for r in caplog.records]
    assert "metadata_filter_failed" in events
