"""검색 순위·구절 경계·대안 근거·메타데이터 컨텍스트를 검사한다."""

import json

import pandas as pd
import pytest

from src.evaluation.retrieval import evaluate_retrieval


def reference(block_id="b1", quotes=None):
    return {
        "kind": "block",
        "document_id": "F000",
        "block_id": block_id,
        "quotes": quotes or ["보완 후 재시험"],
    }


def group(*references):
    return {"description": "필수 근거", "alternatives": list(references)}


def score(groups, chunks, context=None):
    questions = pd.DataFrame(
        [{"question_id": "Q1", "tags": [], "evidence_groups": groups}]
    )
    runs = pd.DataFrame(
        [
            {
                "question_id": "Q1",
                "status": "completed",
                "retrieved_chunks": chunks,
                "context": context,
            }
        ]
    )
    documents = pd.DataFrame(
        [
            {
                "document_id": "F000",
                "metadata": {"budget": 0},
                "blocks": [
                    {"block_id": "b1", "content": "앞 보완 후 재시험 뒤"},
                    {"block_id": "b2", "content": "운영 교육 총 2회"},
                ],
            }
        ]
    ).set_index("document_id")
    return evaluate_retrieval(questions, runs, documents, ks=(1, 3, 5))


def chunk(content, rank=1, block_id="b1", **fields):
    return {
        "rank": rank,
        "document_id": "F000",
        "block_id": block_id,
        "type": "text",
        "content": content,
        **fields,
    }


def test_same_block_without_quote_is_not_hit_and_original_ranks_are_preserved():
    cases, _ = score(
        [group(reference())], [chunk("앞 "), chunk("보완 후 재시험", rank=3)]
    )
    assert cases["hit_at_k"].tolist() == [False, True, True]
    assert cases["mrr_at_k"].tolist() == [0, pytest.approx(1 / 3), pytest.approx(1 / 3)]


def test_quote_crossing_chunk_boundary_is_covered_without_joining_gaps():
    cases, _ = score(
        [group(reference())], [chunk("앞 보완 후", 1), chunk(" 재시험 뒤", 3)]
    )
    assert cases["all_evidence_at_k"].tolist() == [False, True, True]
    cases, _ = score([group(reference())], [chunk("앞 보완", 1), chunk("재시험 뒤", 3)])
    assert not cases["all_evidence_at_k"].any()


def test_alternatives_are_not_mixed_and_all_groups_are_required():
    evidence = group(
        reference(quotes=["보완", "재시험"]), reference("b2", ["운영 교육", "2회"])
    )
    cases, _ = score([evidence], [chunk("보완"), chunk("2회", 2, "b2")])
    assert not cases["all_evidence_at_k"].any()
    cases, _ = score(
        [group(reference()), group(reference("b2", ["2회"]))], [chunk("보완 후 재시험")]
    )
    assert cases.iloc[-1]["evidence_coverage_at_k"] == 0.5
    assert not cases.iloc[-1]["all_evidence_at_k"]


def test_metadata_document_hit_is_separate_from_content_hit_and_delivery():
    metadata = {"kind": "metadata", "document_id": "F000", "field": "budget"}
    context = {
        "content": [
            {"type": "text", "text": '[C1] 문서 메타데이터\n출처: {}\n{"budget": 0}'}
        ],
        "sources": [
            {"citation_id": "C1", "evidence_type": "metadata", "document_id": "F000"}
        ],
    }
    cases, _ = score([group(metadata)], [chunk("관계없는 본문")], context)
    assert cases["hit_at_k"].isna().all()
    assert cases["mrr_at_k"].isna().all()
    assert cases["document_hit_at_k"].all()
    assert cases["all_context_evidence"].all()
    context["content"][0]["text"] = "[C1] 문서 메타데이터\n출처: {}\n{}"
    cases, _ = score([group(metadata)], [chunk("관계없는 본문")], context)
    assert not cases["all_context_evidence"].any()


def test_actual_context_is_scored_instead_of_source_reference_only():
    source = {
        "citation_id": "C2",
        "evidence_type": "content",
        "document_id": "F000",
        "block_id": "b1",
    }
    context = {
        "content": [
            {"type": "text", "text": "[C2] 청크 원문\n출처: 보완 후 재시험\n내용:\n앞 "}
        ],
        "sources": [source],
    }
    cases, _ = score([group(reference())], [chunk("보완 후 재시험")], context)
    assert cases["all_evidence_at_k"].all()
    assert not cases["all_context_evidence"].any()
    context["content"].append(
        {"type": "text", "text": "[C2] 청크 원문\n내용:\n보완 후 재시험"}
    )
    cases, _ = score([group(reference())], [chunk("앞 ")], context)
    assert not cases["hit_at_k"].any()
    assert cases["all_context_evidence"].all()


def test_missing_image_is_not_delivered_just_because_caption_exists():
    image = {"kind": "image", "document_id": "F000", "block_id": "b1"}
    context = {
        "sources": [
            {
                "citation_id": "C1",
                "evidence_type": "image",
                "document_id": "F000",
                "block_id": "b1",
            }
        ],
        "content": [{"type": "text", "text": "[C1] 원본 이미지\n캡션"}],
    }
    cases, _ = score([group(image)], [chunk("a.png", type="image")], context)
    assert cases["all_evidence_at_k"].all()
    assert not cases["all_context_evidence"].any()
    context["content"].append({"type": "image", "base64": "AA=="})
    cases, _ = score([group(image)], [chunk("a.png", type="image")], context)
    assert cases["all_context_evidence"].all()


def test_unanswerable_failure_and_empty_retrieval_are_distinct():
    cases, _ = score([], [])
    assert cases["hit_at_k"].isna().all()
    cases, _ = score([group(reference())], None)
    assert cases["hit_at_k"].isna().all()
    cases, _ = score([group(reference())], [])
    assert cases["hit_at_k"].tolist() == [False, False, False]


def test_scores_can_be_saved_with_null_instead_of_nan():
    from src.evaluation.results import frame_records

    cases, _ = score([], [])
    encoded = json.dumps(frame_records(cases), allow_nan=False)
    assert '"hit_at_k": null' in encoded
