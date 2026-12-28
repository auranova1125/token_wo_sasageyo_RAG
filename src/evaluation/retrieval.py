"""문서·블록·원문 구절을 기준으로 검색과 실제 컨텍스트의 근거 포함을 채점한다."""

import json

import pandas as pd


def _occurrences(text: str, value: str):
    start = 0
    while value and (position := text.find(value, start)) >= 0:
        yield position, position + len(value)
        start = position + 1


def _quote_matches(
    source: str, pieces: list[str], quotes: list[str]
) -> tuple[bool, bool]:
    """청크 경계를 넘는 근거를 원문 구간의 합집합으로 확인한다. (일부 관련, 전체 충족)."""
    spans = sorted(span for piece in pieces for span in _occurrences(source, piece))
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    complete, relevant = [], False
    for quote in quotes:
        direct = any(quote in piece for piece in pieces)
        covered = direct or any(
            left <= start and end <= right
            for start, end in _occurrences(source, quote)
            for left, right in merged
        )
        overlaps = any(
            source[max(start, left) : min(end, right)].strip()
            for start, end in _occurrences(source, quote)
            for left, right in merged
            if max(start, left) < min(end, right)
        )
        complete.append(covered)
        relevant = relevant or direct or overlaps
    return relevant, all(complete)


def _matching_texts(context: dict, source: dict) -> list[str]:
    prefix = f"[{source['citation_id']}] "
    return [
        item["text"]
        for item in context["content"]
        if item["type"] == "text" and item["text"].startswith(prefix)
    ]


def _block_content(documents: pd.DataFrame, reference: dict) -> str:
    blocks = documents.loc[reference["document_id"], "blocks"]
    return next(
        block["content"]
        for block in blocks
        if block["block_id"] == reference["block_id"]
    )


def _context_contains(
    reference: dict, context: dict | None, documents: pd.DataFrame
) -> bool | None:
    if context is None:
        return None
    sources = [
        source
        for source in context["sources"]
        if source["document_id"] == reference["document_id"]
    ]
    if reference["kind"] == "metadata":
        expected = documents.loc[reference["document_id"], "metadata"][
            reference["field"]
        ]
        for source in sources:
            if source["evidence_type"] != "metadata":
                continue
            for text in _matching_texts(context, source):
                try:
                    metadata = json.loads(text.split("\n", 2)[2])
                except (ValueError, IndexError):
                    continue
                if (
                    metadata.get(reference["field"]) == expected
                    and expected is not None
                ):
                    return True
        return False
    sources = [
        source for source in sources if source.get("block_id") == reference["block_id"]
    ]
    if reference["kind"] == "image":
        for source in sources:
            if source["evidence_type"] != "image":
                continue
            for index, item in enumerate(context["content"][:-1]):
                if item["type"] == "text" and item["text"].startswith(
                    f"[{source['citation_id']}] "
                ):
                    image = context["content"][index + 1]
                    if image["type"] == "image" and image.get("base64"):
                        return True
        return False
    texts = [
        text
        for source in sources
        if source["evidence_type"] == "content"
        for text in _matching_texts(context, source)
    ]
    # 구절이 둘 이상의 청크 본문에 걸치면 래퍼를 제거하고 원문 구간으로 합친다.
    pieces = texts + [
        text.split("내용:\n", 1)[1] for text in texts if "내용:\n" in text
    ]
    return _quote_matches(
        _block_content(documents, reference), pieces, reference["quotes"]
    )[1]


def _retrieval_match(
    reference: dict, chunks: pd.DataFrame, documents: pd.DataFrame
) -> tuple[int | None, bool]:
    if reference["kind"] == "metadata" or chunks.empty:
        return None, False
    matching = chunks.loc[
        chunks["document_id"].eq(reference["document_id"])
        & chunks["block_id"].eq(reference["block_id"])
    ]
    if matching.empty:
        return None, False
    if reference["kind"] == "image":
        images = matching.loc[matching["type"].eq("image")]
        if images.empty:
            return None, False
        return int(images["rank"].min()), True
    source = _block_content(documents, reference)
    first_rank = None
    for row in matching.to_dict(orient="records"):
        if _quote_matches(source, [row["content"]], reference["quotes"])[0]:
            first_rank = int(row["rank"])
            break
    return first_rank, _quote_matches(
        source, matching["content"].tolist(), reference["quotes"]
    )[1]


def evaluate_retrieval(
    questions: pd.DataFrame,
    runs: pd.DataFrame,
    documents: pd.DataFrame,
    *,
    ks: tuple[int, ...],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """질문별·근거 그룹별 검색 지표를 반환한다. 실패·미실행·미적용은 null이다."""
    cases, groups = [], []
    for question in questions.to_dict(orient="records"):
        found = runs.loc[runs["question_id"].eq(question["question_id"])]
        run = found.iloc[0].to_dict() if not found.empty else {}
        raw_chunks = run.get("retrieved_chunks")
        available = isinstance(raw_chunks, list)
        context = run.get("context")
        if not isinstance(context, dict):
            context = None
        for k in ks:
            chunks = pd.DataFrame(raw_chunks or [])
            if not chunks.empty:
                chunks = chunks.loc[chunks["rank"].le(k)].sort_values("rank")
            details = []
            for number, group in enumerate(question["evidence_groups"], start=1):
                matches = [
                    _retrieval_match(ref, chunks, documents)
                    for ref in group["alternatives"]
                ]
                ranks = [rank for rank, _ in matches if rank is not None]
                applicable = any(
                    ref["kind"] != "metadata" for ref in group["alternatives"]
                )
                covered = (
                    any(complete for _, complete in matches)
                    if applicable and available
                    else None
                )
                context_matches = [
                    _context_contains(ref, context, documents)
                    for ref in group["alternatives"]
                ]
                delivered = any(context_matches) if context is not None else None
                document_hit = (
                    any(
                        not chunks.empty
                        and chunks["document_id"].eq(ref["document_id"]).any()
                        for ref in group["alternatives"]
                    )
                    if available
                    else None
                )
                details.append(
                    {
                        "question_id": question["question_id"],
                        "k": k,
                        "group": number,
                        "description": group["description"],
                        "retrieval_applicable": applicable,
                        "first_relevant_rank": min(ranks) if ranks else None,
                        "retrieval_covered": covered,
                        "document_hit": document_hit,
                        "context_covered": delivered,
                    }
                )
            eligible = [item for item in details if item["retrieval_applicable"]]
            first = [
                item["first_relevant_rank"]
                for item in eligible
                if item["first_relevant_rank"] is not None
            ]
            retrieval_applicable = bool(eligible) and available
            missing = [
                item["description"]
                for item in eligible
                if item["retrieval_covered"] is False
            ]
            missing_context = [
                item["description"]
                for item in details
                if item["context_covered"] is False
            ]
            failures = []
            if not available:
                failures.append("execution_error" if run else "not_run")
            if missing:
                failures.append("retrieval_missing")
            if missing_context:
                failures.append("context_missing")
            cases.append(
                {
                    "question_id": question["question_id"],
                    "tags": question["tags"],
                    "k": k,
                    "run_status": run.get("status", "not_run"),
                    "hit_at_k": bool(first) if retrieval_applicable else None,
                    "mrr_at_k": 1 / min(first)
                    if first
                    else 0.0
                    if retrieval_applicable
                    else None,
                    "evidence_coverage_at_k": sum(
                        item["retrieval_covered"] is True for item in eligible
                    )
                    / len(eligible)
                    if retrieval_applicable
                    else None,
                    "all_evidence_at_k": all(
                        item["retrieval_covered"] for item in eligible
                    )
                    if retrieval_applicable
                    else None,
                    "document_hit_at_k": all(item["document_hit"] for item in details)
                    if details and available
                    else None,
                    "context_coverage": sum(
                        item["context_covered"] is True for item in details
                    )
                    / len(details)
                    if details and context is not None
                    else None,
                    "all_context_evidence": all(
                        item["context_covered"] for item in details
                    )
                    if details and context is not None
                    else None,
                    "missing_retrieval_groups": missing,
                    "missing_context_groups": missing_context,
                    "failure_types": failures,
                }
            )
            groups.extend(details)
    return pd.DataFrame(cases), pd.DataFrame(groups)
