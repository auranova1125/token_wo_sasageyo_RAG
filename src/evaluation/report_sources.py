"""보고서에 표시할 원본 근거와 실제 검색·전달 출처를 연결한다."""

from pathlib import Path
from urllib.parse import quote

import pandas as pd

from .retrieval import (
    context_metadata,
    match_context_reference,
    match_retrieval_reference,
    reference_block,
)

_BLOCK_TYPES = {
    "text": "텍스트",
    "table": "표",
    "schedule": "일정표",
    "diagram": "도식",
    "image": "이미지",
}


def _location(position: dict) -> str:
    """확인 가능한 페이지와 섹션만 표시한다."""
    start, end = position.get("page_start"), position.get("page_end")
    parts = []
    if start is not None:
        pages = f"{start}~{end}" if end is not None and start != end else str(start)
        parts.append(f"{pages}쪽")
    if section := position.get("section"):
        parts.append(section.replace(" > ", " › "))
    return " · ".join(parts) or "—"


def _preview(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 100 else text[:100] + "…"


def image_link(answers: Path, document_id: str, filename: str) -> str:
    """실험에 보관된 원본 이미지에만 상대 링크를 생성한다."""
    relative = Path(document_id) / filename
    if relative.is_absolute() or ".." in relative.parts:
        return ""
    if not (answers.parent / "images" / relative).is_file():
        return ""
    return "../images/" + quote(relative.as_posix())


def describe_sources(run: dict) -> list[dict]:
    """문서 메타데이터와 검색 청크를 실제 인용 ID에 연결한다. 순위는 청크에서 읽는다."""
    context = run.get("context") or {}
    sources = context.get("sources", [])
    rows = []
    for source in sources:
        if source["evidence_type"] != "metadata":
            continue
        metadata = context_metadata(context, source)
        rows.append(
            {
                "citation_id": source["citation_id"],
                "type": "문서 메타데이터",
                "rank": None,
                "id": source["document_id"],
                "location": "—",
                "preview": _preview(
                    metadata.get("project_name") or source.get("file_name") or "—"
                ),
            }
        )
    citations = {
        source.get("chunk_id"): source["citation_id"]
        for source in sources
        if source.get("chunk_id")
    }
    chunks = run.get("retrieved_chunks") or []
    seen = {}
    for chunk in sorted(
        chunks, key=lambda row: (row.get("search_round", 1), row["rank"])
    ):
        key = chunk["chunk_id"]
        if "search_round" in chunk:
            label = f"{chunk['search_round']}차 {chunk['rank']}위"
            if key in seen:
                seen[key]["rank_label"] += " · " + label
                continue
        kind = chunk["type"]
        preview = chunk["content"]
        if kind == "image" and chunk.get("embedding_text"):
            preview = "캡션 · " + chunk["embedding_text"]
        rows.append(
            {
                "citation_id": citations.get(chunk["chunk_id"]),
                "type": "블록 · " + _BLOCK_TYPES.get(kind, kind),
                "rank": chunk["rank"],
                "id": chunk["block_id"],
                "location": _location(chunk.get("position") or {}),
                "preview": _preview(preview),
                "image": (chunk["document_id"], chunk["content"])
                if kind == "image"
                else None,
            }
        )
        if "search_round" in chunk:
            rows[-1]["rank_label"] = label
            seen[key] = rows[-1]
    if not chunks:
        for source in sources:
            if "chunk_id" not in source:
                continue
            prefix = f"[{source['citation_id']}] "
            text = next(
                (
                    item["text"]
                    for item in context["content"]
                    if item["type"] == "text" and item["text"].startswith(prefix)
                ),
                "",
            )
            rows.append(
                {
                    "citation_id": source["citation_id"],
                    "type": "원본 이미지"
                    if source["evidence_type"] == "image"
                    else "원문 조회",
                    "rank": None,
                    "id": source["block_id"],
                    "location": _location(source.get("position") or {}),
                    "preview": _preview(text.split("내용:\n", 1)[-1]),
                    "image": (
                        (source["document_id"], Path(source["image_path"]).name)
                        if source.get("image_path")
                        else None
                    ),
                }
            )
    for source in sources:
        if "neighbor_of" not in source:
            continue
        prefix = f"[{source['citation_id']}] "
        text = next(
            item["text"]
            for item in context["content"]
            if item["type"] == "text" and item["text"].startswith(prefix)
        )
        rows.append(
            {
                "citation_id": source["citation_id"],
                "type": f"주변 텍스트 · {source['neighbor_of']} 인접",
                "rank": None,
                "id": source["block_id"],
                "location": _location(source.get("position") or {}),
                "preview": _preview(text.split("내용:\n", 1)[-1]),
                "image": None,
            }
        )
    return rows


def expected_sources(question: dict, run: dict, documents: pd.DataFrame) -> list[dict]:
    """각 대안의 원본 위치·근거 구절·검색 순위·전달 상태를 평가와 같은 방식으로 확인한다."""
    chunks = pd.DataFrame(run.get("retrieved_chunks") or [])
    context = run.get("context")
    rows = []
    for group in question.get("evidence_groups", []):
        alternatives = group["alternatives"]
        for index, ref in enumerate(alternatives, start=1):
            doc_id = ref["document_id"]
            label = group["description"]
            if len(alternatives) > 1:
                label += f" (대안 {index}/{len(alternatives)})"
            if ref["kind"] == "metadata":
                field = ref["field"]
                value = documents.loc[doc_id, "metadata"][field]
                source = {
                    "type": "문서 메타데이터",
                    "id": doc_id,
                    "location": field,
                    "preview": str(value),
                }
                search = (
                    "문서 검색"
                    if not chunks.empty and chunks["document_id"].eq(doc_id).any()
                    else "문서 미검색"
                )
            else:
                block = reference_block(documents, ref)
                kind = block["type"]
                source = {
                    "type": "블록 · " + _BLOCK_TYPES.get(kind, kind),
                    "id": block["block_id"],
                    "location": _location(block.get("position") or {}),
                    "preview": " / ".join(ref.get("quotes", [])),
                }
                if kind == "image":
                    source["image"] = (doc_id, block["content"])
                    caption = block.get("attributes", {}).get("generated_image_caption")
                    source["preview"] = _preview(
                        f"캡션 · {caption}" if caption else block["content"]
                    )
                rank, complete = match_retrieval_reference(ref, chunks, documents)
                search = f"{rank}위" if rank is not None else "미검색"
                if rank is not None and "search_round" in chunks:
                    positions = []
                    for number, group_rows in chunks.groupby("search_round"):
                        hit, _ = match_retrieval_reference(ref, group_rows, documents)
                        if hit is not None:
                            positions.append(f"{number}차 {hit}위")
                    search = " · ".join(positions)
                if rank is None and not chunks.empty:
                    same_block = chunks["document_id"].eq(doc_id) & chunks[
                        "block_id"
                    ].eq(ref["block_id"])
                    if same_block.any():
                        search = "블록만 검색"
                if rank is not None and not complete:
                    search += " (일부)"
            if run.get("retrieved_chunks") is None:
                search = "미확인"
            delivery = "미확인"
            if context is not None:
                covered, ids = match_context_reference(ref, context, documents)
                delivery = ", ".join(sorted(ids)) if ids else "미전달"
                if ids and not covered:
                    delivery += " (일부)"
            rows.append(
                {**source, "label": label, "search": search, "delivery": delivery}
            )
    return rows
