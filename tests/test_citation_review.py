from unittest.mock import Mock

import pytest

from notebooks.experiments.rag_integration.citation_review_v1 import (
    CitationEdit,
    CitationReview,
    apply_review,
)
from src.rag.citation_review import Review, apply_checks, review_citations
from src.rag.schemas import RagContext


def edit(anchor, *ids):
    return CitationEdit(
        anchor=anchor, old="[C3][C5]", new_ids=list(ids), reason="직접 근거"
    )


def test_review_changes_only_the_selected_citation_group():
    draft = "**대외비 금지** [C3][C5]\n기타 조건 [C3][C5]"
    review = CitationReview(edits=[edit("금지** ", "C2")], suggestions=["조건 보완"])
    result, changes = apply_review(draft, review, {"C2", "C3", "C5"})
    assert result == "**대외비 금지** [C2]\n기타 조건 [C3][C5]"
    assert changes[0]["status"] == "applied"


@pytest.mark.parametrize(
    "edits",
    [
        [edit("조건 ", "C2")],
        [edit("첫 조건 ", "C99")],
        [edit("첫 조건 ", "C2"), edit("첫 조건 ", "D1")],
        [edit("첫 조건 ", "C2", "본문 변경")],
    ],
)
def test_review_rejects_ambiguous_conflicting_or_invalid_edits(edits):
    draft = "첫 조건 [C3][C5]\n둘째 조건 [C3][C5]"
    review = CitationReview(edits=edits, suggestions=[])
    answer, changes = apply_review(draft, review, {"C2", "C3", "C5", "D1"})
    assert answer == draft
    assert all(change["status"] != "applied" for change in changes)


def test_review_failure_keeps_valid_citations_but_flags_unknown_ids():
    model = Mock()
    model.root_client.responses.parse.side_effect = TimeoutError()
    context = RagContext(
        content=[{"type": "text", "text": "[C1] 제출 기한"}],
        sources=[{"citation_id": "C1"}],
    )
    answer = review_citations(
        "기한은?", context, "기한 [C1] 추가 정보 [D9]", model=model
    )
    assert answer == "기한 [C1] 추가 정보 [출처 확인 불가]"


def test_v2_validates_coverage_and_exact_source_text():
    draft = "제출 [C1] 및 제출 [C1]"
    context = {
        "sources": [
            {"citation_id": "C1", "evidence_type": "content"},
            {"citation_id": "C2", "evidence_type": "content"},
        ],
        "content": [{"type": "text", "text": "[C2] 청크 원문\n내용:\n제출 기한"}],
    }
    check = {
        "target": "R1",
        "claim": "제출",
        "verdict": "wrong_source",
        "reason": "기한 명시",
        "evidence": [{"source_id": "C2", "quote": "제출 기한"}],
    }
    assert (
        apply_checks(draft, context, Review.model_validate({"checks": [check]}))[0]
        == draft
    )
    second = {
        **check,
        "target": "R2",
        "evidence": [{"source_id": "C2", "quote": "없는 구절"}],
    }
    result, changes = apply_checks(
        draft, context, Review.model_validate({"checks": [check, second]})
    )
    assert result == "제출 [C2] 및 제출 [C1]"
    assert [c["status"] for c in changes] == ["applied", "unverified_quote"]
