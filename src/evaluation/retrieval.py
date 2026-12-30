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


def reference_block(documents: pd.DataFrame, reference: dict) -> dict:
    """문서 ID와 블록 ID로 원본 블록을 찾는다."""
    blocks = documents.loc[reference["document_id"], "blocks"]
    return next(block for block in blocks if block["block_id"] == reference["block_id"])


def context_metadata(context: dict, source: dict) -> dict:
    """모델에 실제 전달된 문서 메타데이터를 출처 단위로 읽는다."""
    for text in _matching_texts(context, source):
        try:
            metadata = json.loads(text.split("\n", 2)[2])
        except (ValueError, IndexError):
            continue
        if isinstance(metadata, dict):
            return metadata
    return {}


def match_context_reference(
    reference: dict, context: dict, documents: pd.DataFrame
) -> tuple[bool, set[str]]:
    """필수 근거의 완전 충족 여부와 실제 근거를 담은 출처 ID를 반환한다."""
    sources = [
        source
        for source in context["sources"]
        if source["document_id"] == reference["document_id"]
    ]
    relevant = set()
    if reference["kind"] == "metadata":
        field = reference["field"]
        expected = documents.loc[reference["document_id"], "metadata"][field]
        for source in sources:
            if source["evidence_type"] != "metadata":
                continue
            metadata = context_metadata(context, source)
            if expected is not None and metadata.get(field) == expected:
                relevant.add(source["citation_id"])
        return bool(relevant), relevant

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
                        relevant.add(source["citation_id"])
        return bool(relevant), relevant

    original = reference_block(documents, reference)["content"]
    pieces = []
    for source in sources:
        if source["evidence_type"] != "content":
            continue
        texts = _matching_texts(context, source)
        parts = [text.split("내용:\n", 1)[1] for text in texts if "내용:\n" in text]
        if _quote_matches(original, parts, reference["quotes"])[0]:
            relevant.add(source["citation_id"])
        pieces.extend(parts)
    # 한 구절이 여러 청크에 걸쳐도 원문에서 연속된 구간만 완전한 근거로 인정한다.
    return _quote_matches(original, pieces, reference["quotes"])[1], relevant


def _context_metrics(
    groups: list[dict], context: dict | None, documents: pd.DataFrame
) -> dict:
    """실제 전달한 출처를 한 번만 세고 근거별 충족 여부를 보존한다."""
    details = []
    relevant = set()
    for number, group in enumerate(groups, start=1):
        matches = (
            [
                match_context_reference(ref, context, documents)
                for ref in group["alternatives"]
            ]
            if context is not None
            else []
        )
        ids = {cid for _, sources in matches for cid in sources}
        relevant.update(ids)
        details.append(
            {
                "group": number,
                "description": group["description"],
                "context_covered": any(covered for covered, _ in matches)
                if matches
                else None,
                "relevant_source_ids": sorted(ids),
            }
        )
    applicable = bool(groups) and context is not None
    source_count = len(context["sources"]) if context is not None else None
    covered = sum(item["context_covered"] is True for item in details)
    return {
        "context_recall": covered / len(groups) if applicable else None,
        "context_precision": len(relevant) / source_count
        if applicable and source_count
        else None,
        "all_context_evidence": covered == len(groups) if applicable else None,
        "source_count": source_count,
        "relevant_source_ids": sorted(relevant),
        "evidence_groups": details,
        "missing_context_groups": [
            item["description"] for item in details if item["context_covered"] is False
        ],
    }


def match_retrieval_reference(
    reference: dict, chunks: pd.DataFrame, documents: pd.DataFrame
) -> tuple[int | None, bool]:
    """근거가 처음 검색된 순위와 전체 구절 충족 여부를 반환한다."""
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
    source = reference_block(documents, reference)["content"]
    first_rank = None
    for row in matching.to_dict(orient="records"):
        if _quote_matches(source, [row["content"]], reference["quotes"])[0]:
            first_rank = int(row["rank"])
            break
    return first_rank, _quote_matches(
        source, matching["content"].tolist(), reference["quotes"]
    )[1]


def _search_metrics(
    groups: list[dict],
    chunks: pd.DataFrame,
    documents: pd.DataFrame,
    *,
    k: int,
    available: bool,
) -> dict:
    """원래 순위를 유지해 k별 검색 지표와 근거 그룹의 충족 여부를 계산한다."""
    details = []
    for number, group in enumerate(groups, start=1):
        references = group["alternatives"]
        matches = [
            match_retrieval_reference(ref, chunks, documents) for ref in references
        ]
        ranks = [rank for rank, _ in matches if rank is not None]
        applicable = any(ref["kind"] != "metadata" for ref in references)
        details.append(
            {
                "group": number,
                "description": group["description"],
                "retrieval_applicable": applicable,
                "first_relevant_rank": min(ranks) if ranks else None,
                "retrieval_covered": any(complete for _, complete in matches)
                if applicable and available
                else None,
                "document_hit": any(
                    not chunks.empty
                    and chunks["document_id"].eq(ref["document_id"]).any()
                    for ref in references
                )
                if available
                else None,
            }
        )
    eligible = [item for item in details if item["retrieval_applicable"]]
    first = [
        item["first_relevant_rank"]
        for item in eligible
        if item["first_relevant_rank"] is not None
    ]
    applicable = bool(eligible) and available
    return {
        "k": k,
        "hit_at_k": bool(first) if applicable else None,
        "mrr_at_k": (1 / min(first) if first else 0.0) if applicable else None,
        "evidence_coverage_at_k": sum(
            item["retrieval_covered"] is True for item in eligible
        )
        / len(eligible)
        if applicable
        else None,
        "all_evidence_at_k": all(item["retrieval_covered"] for item in eligible)
        if applicable
        else None,
        "document_hit_at_k": all(item["document_hit"] for item in details)
        if details and available
        else None,
        "missing_retrieval_groups": [
            item["description"]
            for item in eligible
            if item["retrieval_covered"] is False
        ],
        "evidence_groups": details,
    }


def evaluate_retrieval(
    questions: pd.DataFrame,
    runs: pd.DataFrame,
    documents: pd.DataFrame,
    *,
    ks: tuple[int, ...],
) -> list[dict]:
    """문항별 실제 컨텍스트 점수와 k별 검색 결과를 함께 반환한다."""
    answers = {row["question_id"]: row for row in runs.to_dict(orient="records")}
    cases = []
    for question in questions.to_dict(orient="records"):
        qid = question["question_id"]
        run = answers.get(qid, {})
        groups = question["evidence_groups"]
        raw_chunks = run.get("retrieved_chunks")
        available = isinstance(raw_chunks, list)
        chunks = pd.DataFrame(raw_chunks if available else [])
        if not chunks.empty:
            chunks = chunks.sort_values("rank")
        context = run.get("context")
        metrics = _context_metrics(
            groups, context if isinstance(context, dict) else None, documents
        )
        if "searches" in run:
            # 서로 다른 도구 호출의 순위는 합치지 않는다. 컨텍스트는 누적본으로 채점한다.
            retrieval = []
            for search in run["searches"]:
                number = search["number"]
                rows = (
                    chunks.loc[chunks["search_round"].eq(number)]
                    if not chunks.empty
                    else chunks
                )
                for k in ks:
                    selected = rows.loc[rows["rank"].le(k)] if not rows.empty else rows
                    result = _search_metrics(
                        groups, selected, documents, k=k, available=available
                    )
                    retrieval.append({"search_round": number, **result})
        else:
            retrieval = [
                _search_metrics(
                    groups,
                    chunks.loc[chunks["rank"].le(k)] if not chunks.empty else chunks,
                    documents,
                    k=k,
                    available=available,
                )
                for k in ks
            ]
        failures = []
        if not available:
            failures.append("execution_error" if run else "not_run")
        if "searches" in run:
            missing = any(
                item["description"] in metrics["missing_context_groups"]
                for item in groups
                if any(ref["kind"] != "metadata" for ref in item["alternatives"])
            )
        else:
            missing = bool(retrieval[-1]["missing_retrieval_groups"])
        if missing:
            failures.append("retrieval_missing")
        if metrics["missing_context_groups"]:
            failures.append("context_missing")
        cases.append(
            {
                "question_id": qid,
                "tags": question["tags"],
                "run_status": run.get("status", "not_run"),
                "expected_behaviors": question["expected_behaviors"],
                **metrics,
                "retrieval": retrieval,
                "failure_types": failures,
            }
        )
    return cases
