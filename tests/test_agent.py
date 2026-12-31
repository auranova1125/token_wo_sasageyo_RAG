"""대화 그래프를 실제 SQLite에 연결하고 모델과 검색 결과만 대체한다."""

import json
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from langchain_core.messages import AIMessage

from src.agent import generation, pipeline
from src.agent.decision import Decision, Plan
from src.common.logging_utils import capture_events
from src.rag.config import (
    ContextConfig,
    GenerationConfig,
    MetadataFilterConfig,
    RagConfig,
    RetrievalConfig,
)
from src.rag.schemas import RetrievedChunk
from src.rag.search import metadata_filter
from src.rag.search import tool as rag


def plan(question, scope="new", *, citations=None):
    return Plan(
        question=question,
        scope=scope,
        reason="범위 판단",
        citation_ids=citations or [],
        clarification="어느 사업인가요?" if scope == "clarify" else "",
    )


def decide(action="answer", query=""):
    return Decision(
        action=action,
        query=query,
        reason="근거 판단",
        clarification="",
        method="rag",
        keywords=[],
        anchor="",
        missing="",
    )


def conditions(**values):
    fields = dict.fromkeys(metadata_filter.QueryConditions.model_fields)
    return metadata_filter.QueryConditions(**(fields | values))


def chunk(doc, key, rank=1):
    return {
        "document_id": doc,
        "chunk_id": key,
        "block_id": f"{doc}-b{key}",
        "rank": rank,
        "type": "text",
        "content": f"{key} 본문",
        "source_path": f"{doc}.hwp",
        "metadata": {"project_name": doc, "budget": 100},
        "attributes": {},
        "position": {},
    }


@pytest.fixture
def setup(monkeypatch, tmp_path):
    config = RagConfig(
        tmp_path,
        RetrievalConfig(tmp_path, "c", "e", 10, multi_query=True),
        ContextConfig(("project_name", "budget"), tmp_path),
        GenerationConfig("model"),
        MetadataFilterConfig(True, "model", tmp_path),
    )
    for key, name in [("F001", "고려대"), ("F002", "철도"), ("F003", "다른 사업")]:
        document = {
            "document_id": key,
            "metadata": {
                "project_name": name,
                "organization": ["기관"],
                "budget": 300 if key == "F003" else 100,
            },
            "blocks": [],
        }
        (tmp_path / f"{key}.json").write_text(json.dumps(document), encoding="utf-8")
    extract = Mock(return_value=conditions(project_names=["고려대"]))
    monkeypatch.setattr(metadata_filter, "extract_conditions", extract)
    filter_ = metadata_filter.MetadataFilter(config.metadata_filter, client=Mock())
    model = Mock()
    model.model_name = "model"
    planner, decider = Mock(), Mock()
    model.with_structured_output.side_effect = lambda schema, **kw: (
        planner if schema is Plan else decider
    )
    collection = Mock()
    query_model = Mock()
    tool = rag.RagSearch(config, Mock(), collection, filter_, query_model, None)
    monkeypatch.setattr(
        pipeline, "open_rag_search", lambda config: nullcontext((tool, model))
    )
    retrieve = Mock(return_value=pd.DataFrame([chunk("F001", "a")]))
    monkeypatch.setattr(rag, "retrieve_multi_query_chunks", retrieve)
    generate = Mock(return_value="확인했습니다. [C1]")
    monkeypatch.setattr(generation, "generate_answer", generate)

    def responses(*values):
        for value in values:
            yield {
                "parsed": value,
                "raw": AIMessage(
                    content="",
                    usage_metadata={
                        "input_tokens": 5,
                        "output_tokens": 2,
                        "total_tokens": 7,
                    },
                ),
            }

    def prepare(plans, decisions):
        planner.invoke.side_effect = responses(*plans)
        decider.invoke.side_effect = responses(*decisions)

    return SimpleNamespace(
        config=config,
        prepare=prepare,
        extract=extract,
        model=model,
        query_model=query_model,
        collection=collection,
        retrieve=retrieve,
        generate=generate,
        planner=planner,
        decider=decider,
    )


def test_agent_selects_planner_decider_and_answer_models(setup, monkeypatch):
    config = replace(
        setup.config,
        generation=replace(
            setup.config.generation, planner_model="plan", decision_model="decide"
        ),
    )
    models = {"plan": Mock(), "decide": Mock()}
    monkeypatch.setattr(pipeline, "create_model", lambda name, **kw: models[name])
    with pipeline.open_agent(config) as agent:
        assert agent.model.answer_model is setup.model
        assert agent.model.planner is models["plan"].with_structured_output.return_value
        assert (
            agent.model.decider is models["decide"].with_structured_output.return_value
        )
        assert models["plan"].with_structured_output.call_args.args[0] is Plan
        assert models["decide"].with_structured_output.call_args.args[0] is Decision


def test_reranking_tracks_initial_search_retry_and_new_turn(setup):
    setup.prepare(
        [plan("제출 방법", "inherit")], [decide("search", "기간"), decide(), decide()]
    )
    setup.retrieve.return_value = pd.DataFrame(
        [chunk("F001", str(i), i) for i in range(1, 31)]
    )
    setup.query_model.model_name = "test-reranker"
    setup.query_model.invoke.return_value = AIMessage(
        content=json.dumps(list(range(1, 11)))
    )
    with pipeline.open_agent(setup.config) as agent, capture_events() as events:
        agent.tool.config = replace(
            setup.config, retrieval=replace(setup.config.retrieval, rerank=True)
        )
        first = pipeline.run_agent("예산과 기간", agent, thread_id="t")
        second = pipeline.run_agent("제출 방법은?", agent, thread_id="t")

    completed = [e for e in events if e["event"] == "reranking_completed"]
    assert [(e["run_id"], e["number"]) for e in completed] == [
        (first.run_id, 1),
        (first.run_id, 2),
        (second.run_id, 1),
    ]
    assert setup.query_model.invoke.call_count == 3
    for event, search in zip(completed, first.searches + second.searches, strict=True):
        assert event["method"] == search["method"] == "rag"
        assert event["model"] == "test-reranker"
        assert event["candidate_count"] == 30
        assert event["result_count"] == len(search["hits"]) == 10
        assert event["elapsed_seconds"] >= 0


def test_accumulated_evidence_preserves_each_ranking_and_resets_per_run(setup):
    setup.prepare(
        [plan("제출 방법", "inherit")],
        [decide("search", "구축 기간"), decide(), decide()],
    )
    setup.retrieve.side_effect = [
        pd.DataFrame([chunk("F001", "a"), chunk("F001", "b", 2)]),
        pd.DataFrame([chunk("F001", "c"), chunk("F001", "a", 2)]),
        pd.DataFrame([chunk("F001", "b")]),
    ]
    setup.generate.return_value = "예산 [D1] 기간 [C3] [C99]"
    capture = {}
    with pipeline.open_agent(setup.config) as agent, capture_events("src") as events:
        result = pipeline.run_agent(
            "예산과 기간", agent, thread_id="one", capture=capture
        )
        next_ = pipeline.run_agent("제출 방법은?", agent, thread_id="one")
    assert capture["context"].sources == result.sources
    assert capture["searches"] == result.searches
    assert capture["context"] is setup.generate.call_args_list[0].args[1]
    assert [s["citation_id"] for s in result.sources] == ["D1", "C1", "C2", "C3"]
    assert result.cited_ids == ["D1", "C3"]
    assert [(h["rank"], h["citation_id"]) for h in result.searches[1]["hits"]] == [
        (1, "C3"),
        (2, "C1"),
    ]
    assert [s["citation_id"] for s in next_.sources] == ["D1", "C1"]
    assert result.run_id != next_.run_id
    assert all(e["thread_id"] == "one" for e in events)
    assert [
        e["total_tokens"] for e in events if e["event"] == "agent_run_completed"
    ] == [14, 14]
    assert all(
        c.kwargs["document_ids"] == ("F001",) for c in setup.retrieve.call_args_list
    )
    assert setup.extract.call_count == 1
    assert setup.generate.call_args.kwargs["model"] is setup.model
    assert setup.retrieve.call_args.kwargs["model"] is setup.query_model


def test_pending_question_survives_restart_and_other_threads_are_isolated(setup):
    setup.prepare(
        [
            plan("고려대 제출 기한", "narrow"),
        ],
        [decide()],
    )
    setup.extract.side_effect = [
        conditions(budget=100),
        conditions(),
        conditions(project_names=["고려대"]),
    ]
    with pipeline.open_agent(setup.config) as agent:
        result = pipeline.run_agent("제출 기한은?", agent, thread_id="a")
        assert result.behavior == "clarify"
        assert not result.sources
    with pipeline.open_agent(setup.config) as agent:
        isolated = pipeline.run_agent("기한은?", agent, thread_id="b")
        assert isolated.behavior == "clarify"
        assert not isolated.searches[0]["candidates"]
        result = pipeline.run_agent("고려대", agent, thread_id="a")
    prompts = [
        json.loads(c.args[0][-1].content) for c in setup.planner.invoke.call_args_list
    ]
    assert len(prompts) == 1
    assert prompts[0]["pending_question"] == "제출 기한은?"
    assert set(prompts[0]["candidate_projects"]) == {"고려대", "철도"}
    assert "다른 사업" not in setup.extract.call_args.kwargs["instructions"]
    assert result.behavior == "answer"
    assert setup.retrieve.call_args.kwargs["document_ids"] == ("F001",)


@pytest.mark.parametrize(
    "actions, count",
    [
        ([decide("abstain")], 1),
        ([decide("search", "  질문 ")], 1),
        (
            [
                decide("search", "둘"),
                decide("search", "셋"),
                decide("search", "넷"),
                decide("search", "다섯"),
            ],
            4,
        ),
    ],
)
def test_search_stops_and_keeps_partial_evidence(setup, actions, count):
    setup.prepare([], actions)
    with pipeline.open_agent(setup.config) as agent:
        result = pipeline.run_agent("질문", agent, thread_id="a")
    assert result.behavior == "abstain"
    assert len(result.searches) == setup.retrieve.call_count == count
    assert "확인하지 못한 부분" in setup.generate.call_args.args[0]


def test_scope_switch_expansion_narrowing_and_release(setup):
    setup.prepare(
        [
            plan("철도", "expand"),
            plan("철도", "narrow"),
            plan("고려대"),
            plan("전체 사업", "all"),
        ],
        [decide()] * 5,
    )
    setup.extract.side_effect = [
        conditions(project_names=["고려대"]),
        conditions(project_names=["철도"]),
        conditions(project_names=["철도"]),
        conditions(project_names=["고려대"]),
        conditions(),
    ]
    with pipeline.open_agent(setup.config) as agent:
        for question in ["A", "B도", "B만", "A로 변경", "전체 사업"]:
            pipeline.run_agent(question, agent, thread_id="a")
    assert [c.kwargs["document_ids"] for c in setup.retrieve.call_args_list] == [
        ("F001",),
        ("F001", "F002"),
        ("F002",),
        ("F001",),
        None,
    ]


def test_all_documents_remain_unrestricted_on_retry(setup):
    setup.prepare(
        [],
        [decide("search", "전자 제출"), decide()],
    )
    setup.extract.return_value = conditions()
    with pipeline.open_agent(setup.config) as agent:
        result = pipeline.run_agent("전체 사업의 제출 방식", agent, thread_id="a")
    assert setup.extract.call_count == 1
    assert [call.kwargs["document_ids"] for call in setup.retrieve.call_args_list] == [
        None,
        None,
    ]
    assert [row["document_ids"] for row in result.searches] == [None, None]


@pytest.mark.parametrize(
    "criteria",
    [
        conditions(project_names=["다른 사업"]),
        conditions(organizations=["기관"]),
        conditions(),
    ],
)
def test_narrow_requires_one_match_inside_previous_scope(setup, criteria):
    setup.prepare([plan("그중 하나만", "narrow")], [decide()])
    setup.extract.side_effect = [conditions(project_names=["고려대", "철도"]), criteria]
    with pipeline.open_agent(setup.config) as agent:
        pipeline.run_agent("고려대와 철도 비교", agent, thread_id="a")
        result = pipeline.run_agent("그중 하나만", agent, thread_id="a")
    assert result.behavior == "clarify"
    assert result.searches[0]["candidates"] == ("F001", "F002")
    assert setup.retrieve.call_count == 1
    assert not result.sources


def test_first_question_without_previous_project_asks_for_scope(setup):
    setup.prepare([], [])
    setup.extract.return_value = conditions()
    with pipeline.open_agent(setup.config) as agent:
        result = pipeline.run_agent("그 사업의 기간은?", agent, thread_id="a")
    assert result.behavior == "clarify"
    setup.extract.assert_called_once()
    setup.retrieve.assert_not_called()


@pytest.mark.parametrize("citation", ["D1", "C1"])
def test_reuse_reads_only_cited_evidence_without_new_search(setup, citation):
    setup.prepare([plan("그 금액의 10%", "reuse", citations=[citation])], [decide()])
    setup.generate.return_value = f"예산은 100원입니다. [{citation}]"
    row = chunk("F001", "a")
    for field in ("metadata", "attributes", "position"):
        row[field] = json.dumps(row[field])
    setup.collection.get.return_value = {"ids": ["a"], "metadatas": [row]}
    with pipeline.open_agent(setup.config) as agent:
        pipeline.run_agent("예산", agent, thread_id="a")
        result = pipeline.run_agent("그 금액의 10%는?", agent, thread_id="a")
    assert not result.searches
    assert setup.retrieve.call_count == 1
    assert [s["citation_id"] for s in result.sources] == (
        ["D1"] if citation == "D1" else ["D1", "C1"]
    )
    assert result.cited_ids == [citation]


def test_incomplete_reuse_does_not_mix_old_evidence_with_fallback_search(setup):
    setup.prepare(
        [plan("그 금액의 10%", "reuse", citations=["D1", "C1"])],
        [decide(), decide()],
    )
    setup.generate.return_value = "예산 [D1] [C1]"
    row = chunk("F001", "a")
    for field in ("metadata", "attributes", "position"):
        row[field] = json.dumps(row[field])
    setup.collection.get.side_effect = [
        {"ids": ["a"], "metadatas": [row]},
        {"ids": [], "metadatas": []},
    ]
    setup.retrieve.side_effect = [
        pd.DataFrame([chunk("F001", "a")]),
        pd.DataFrame([chunk("F001", "b")]),
    ]
    with pipeline.open_agent(setup.config) as agent:
        pipeline.run_agent("예산", agent, thread_id="a")
        result = pipeline.run_agent("그 금액의 10%는?", agent, thread_id="a")
    assert len(result.searches) == 1
    assert [s["citation_id"] for s in result.sources] == ["D1", "C1"]
    assert result.sources[1]["chunk_id"] == "b"
    assert setup.retrieve.call_args.kwargs["document_ids"] == ("F001",)


def test_missing_target_does_not_search_all_documents(setup):
    setup.prepare([], [])
    setup.extract.return_value = conditions()
    with pipeline.open_agent(setup.config) as agent, capture_events() as events:
        result = pipeline.run_agent("예산은?", agent, thread_id="a")
    assert [e["reason"] for e in events if e["event"] == "reranking_skipped"] == [
        "document_selection_stopped"
    ]
    setup.query_model.invoke.assert_not_called()
    assert result.behavior == "clarify"
    setup.retrieve.assert_not_called()
    setup.generate.assert_not_called()


def test_no_evidence_does_not_generate_an_answer(setup):
    setup.prepare([], [decide()])
    setup.retrieve.return_value = pd.DataFrame(
        columns=list(RetrievedChunk.__annotations__)
    )
    with pipeline.open_agent(setup.config) as agent:
        result = pipeline.run_agent("예산", agent, thread_id="a")
    assert result.behavior == "abstain"
    assert not result.sources
    setup.generate.assert_not_called()


def test_agent_can_search_terms_then_expand_another_source(setup, monkeypatch):
    first = decide("search").model_copy(
        update={
            "method": "keyword",
            "keywords": ["교체 인력", "인건비"],
            "missing": "부담 주체",
        }
    )
    second = decide("search").model_copy(
        update={"method": "neighbor", "anchor": "C2", "missing": "투입공수"}
    )
    lookup = Mock(return_value=pd.DataFrame([chunk("F001", "b")]))
    adjacent = Mock(return_value=pd.DataFrame([chunk("F001", "c")]))
    monkeypatch.setattr(pipeline, "keyword_search", lookup)
    monkeypatch.setattr(pipeline, "neighbor_search", adjacent)
    question = "고려대 교체 인력의 인건비와 투입공수"
    setup.prepare([], [first, second, decide()])
    with pipeline.open_agent(setup.config) as agent, capture_events() as events:
        result = pipeline.run_agent(question, agent, thread_id="t")
    assert [
        (e["number"], e["method"], e["reason"])
        for e in events
        if e["event"] == "reranking_skipped"
    ] == [
        (1, "rag", "rerank_disabled"),
        (2, "keyword", "followup_search"),
        (3, "neighbor", "followup_search"),
    ]
    setup.query_model.invoke.assert_not_called()
    assert [s["method"] for s in result.searches] == ["rag", "keyword", "neighbor"]
    assert [s["hits"][0]["citation_id"] for s in result.searches] == ["C1", "C2", "C3"]
    assert lookup.call_args.args[1] == "F001"
    assert lookup.call_args.args[3] == {"a"}
    assert adjacent.call_args.args[1]["chunk_id"] == "b"
    assert adjacent.call_args.args[3] == {"a", "b"}
    assert setup.retrieve.call_count == 1


def test_review_precedes_history_and_source_reuse(setup, monkeypatch):
    setup.prepare([], [decide()])
    setup.retrieve.return_value = pd.DataFrame(
        [chunk("F001", "a"), chunk("F001", "b", 2)]
    )
    review = Mock(return_value="검수 완료 [C2]")
    monkeypatch.setattr(generation, "review_citations", review)
    with pipeline.open_agent(setup.config) as agent:
        agent.tool.config = replace(
            setup.config,
            generation=replace(setup.config.generation, citation_review=True),
        )
        result = pipeline.run_agent("고려대", agent, thread_id="t")
        saved = agent.graph.get_state({"configurable": {"thread_id": "t"}}).values
    assert result.answer == saved["history"][-1]["answer"] == "검수 완료 [C2]"
    assert result.cited_ids == ["C2"]
    assert saved["last_sources"][0]["chunk_id"] == "b"
    review.assert_called_once()


def test_clarification_keeps_multiple_candidates_for_the_next_turn(setup):
    setup.prepare(
        [
            plan("그 사업의 마감", "clarify"),
            plan("고려대 마감", "narrow"),
        ],
        [decide(), decide()],
    )
    setup.extract.side_effect = [
        conditions(project_names=["고려대", "철도"]),
        conditions(project_names=["고려대"]),
    ]
    with pipeline.open_agent(setup.config) as agent:
        pipeline.run_agent("두 사업 비교", agent, thread_id="a")
        result = pipeline.run_agent("그 사업의 마감은?", agent, thread_id="a")
        assert result.behavior == "clarify"
        state = agent.graph.get_state({"configurable": {"thread_id": "a"}}).values
        assert not state["documents"]
        assert set(state["candidates"]) == {"F001", "F002"}
        result = pipeline.run_agent("고려대", agent, thread_id="a")
        assert result.behavior == "answer"
        assert result.searches[0]["document_ids"] == ("F001",)
        assert "다른 사업" not in setup.extract.call_args.kwargs["instructions"]


@pytest.mark.parametrize(
    "question",
    [
        ("고려대의 GPT 기반 챗봇을 시범 운영한 뒤 만족도가 높지 않으면 어떻게 되나요?"),
        (
            "앞선 질문: 서민금융 채팅 상담시스템 구축 사업의 예산은 얼마인가요?\n후속 질문: 그럼 구축 기간은요?"
        ),
    ],
)
def test_first_question_uses_original_input_for_filter_search_and_generation(
    setup, question
):
    setup.prepare([], [decide()])
    with pipeline.open_agent(setup.config) as agent:
        result = pipeline.run_agent(question, agent, thread_id="first")
    setup.planner.invoke.assert_not_called()
    assert result.behavior == "answer"
    assert setup.extract.call_args.args[0] == question
    assert setup.retrieve.call_args.args[0] == question
    assert setup.generate.call_args.args[0] == question
    assert (
        setup.generate.call_args.kwargs["prompt_version"]
        == setup.config.generation.prompt_version
    )
    assert result.searches[0]["query"] == question


def test_source_numbers_are_scoped_to_threads_and_survive_restart(setup):
    setup.prepare(
        [plan("기간", "inherit"), plan("예산", "inherit")],
        [decide()] * 4,
    )
    setup.retrieve.side_effect = [
        pd.DataFrame([chunk("F001", "a"), chunk("F001", "b", 2)]),
        pd.DataFrame([chunk("F001", "a")]),
        pd.DataFrame([chunk("F001", "c")]),
        pd.DataFrame([chunk("F002", "other")]),
    ]
    setup.generate.side_effect = [
        "예산 [C2] [C2] [D1] [C99]",
        "기간 [C1]",
        "다른 자료 [C1]",
        "다른 대화 [C1]",
    ]
    with pipeline.open_agent(setup.config) as agent:
        first = pipeline.run_agent("예산", agent, thread_id="A")
        second = pipeline.run_agent("기간", agent, thread_id="A")
        third = pipeline.run_agent("추가 자료", agent, thread_id="A")
        other = pipeline.run_agent("철도", agent, thread_id="B")
    assert first.display_answer == "예산 [S1] [S1] [S2] [출처 확인 불가]"
    assert first.citation_map == {"C2": "S1", "D1": "S2"}
    assert second.display_answer == "기간 [S3]"
    assert third.display_answer == "다른 자료 [S4]"
    assert other.display_answer == "다른 대화 [S1]"
    assert [s["citation_id"] for s in first.display_sources] == ["S1", "S2"]
    assert len(first.sources) == 3

    def read(*, ids, **kwargs):
        key = ids[0]
        row = chunk("F002" if key == "other" else "F001", key)
        for field in ("metadata", "attributes", "position"):
            row[field] = json.dumps(row[field])
        return {"ids": ids, "metadatas": [row]}

    setup.collection.get.side_effect = read
    with pipeline.open_agent(setup.config) as agent:
        again = pipeline.run_agent("S1 다시 보여줘", agent, thread_id="A")
        other_again = pipeline.run_agent("S1 내용 보여줘", agent, thread_id="B")
        missing = pipeline.run_agent("S2 다시 보여줘", agent, thread_id="B")
    assert again.display_answer == "[S1] b 본문"
    assert other_again.display_answer == "[S1] other 본문"
    assert missing.behavior == "abstain"
    assert "등록된 출처가 없습니다" in missing.answer
    assert setup.collection.get.call_count == 2
    assert setup.retrieve.call_count == 4
    assert setup.generate.call_count == 4


def test_source_explanation_uses_all_citing_answers_and_partial_failure(setup):
    setup.prepare([plan("같은 사업의 총액", "inherit")], [decide(), decide()])
    setup.generate.side_effect = [
        "첫 근거 [C1]",
        "다시 인용 [C1] [D1]",
        "근거 설명 [C1]",
    ]
    row = chunk("F001", "a")
    for field in ("metadata", "attributes", "position"):
        row[field] = json.dumps(row[field])
    setup.collection.get.return_value = {"ids": ["a"], "metadatas": [row]}
    with pipeline.open_agent(setup.config) as agent:
        pipeline.run_agent("예산", agent, thread_id="A")
        pipeline.run_agent("총액", agent, thread_id="A")
        explanation = pipeline.run_agent(
            "S1을 인용한 근거를 설명해줘", agent, thread_id="A"
        )
        partial = pipeline.run_agent("S1과 S99를 비교해줘", agent, thread_id="A")
        setup.collection.get.return_value = {"ids": [], "metadatas": []}
        unavailable = pipeline.run_agent("S1 다시 보여줘", agent, thread_id="A")
    prompt = setup.generate.call_args.args[0]
    assert "첫 근거 [S1]" in prompt and "다시 인용 [S1]" in prompt
    assert explanation.display_answer == "근거 설명 [S1]"
    assert not explanation.searches
    assert (
        "a 본문" in partial.display_answer and "비교하기 어렵습니다" in partial.answer
    )
    assert unavailable.behavior == "abstain"
    assert "원문을 확인할 수 없습니다" in unavailable.answer
    assert setup.generate.call_count == 3
    assert setup.retrieve.call_count == 2
