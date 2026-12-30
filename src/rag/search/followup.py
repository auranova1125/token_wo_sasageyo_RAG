"""정해진 문서 안에서 원문 핵심어와 인접한 청크를 확인한다."""

import json
import re
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from src.data_pipeline.storage import decode_chunk_metadata

from ..schemas import RetrievedChunk, SourceReference


def normalize(text: str) -> str:
    """띄어쓰기와 문장부호 차이를 제거한다."""
    return re.sub(r"[\W_]+", "", text).casefold()


def _document_rows(collection, document_id: str) -> list[dict]:
    stored = collection.get(
        where={"document_id": document_id}, include=["metadatas", "documents"]
    )
    return [
        dict(decode_chunk_metadata(meta), chunk_id=cid, embedding_text=text)
        for cid, meta, text in zip(
            stored["ids"], stored["metadatas"], stored["documents"], strict=True
        )
        if meta["document_id"] == document_id
    ]


def _rank(rows: list[dict], excluded: set[str], top_k: int) -> pd.DataFrame:
    """이번 회차의 순위만 정한다. 직접 조회에는 벡터 거리가 없다."""
    selected = [row for row in rows if row["chunk_id"] not in excluded][:top_k]
    return pd.DataFrame(
        [dict(row, rank=i, distance=None) for i, row in enumerate(selected, 1)],
        columns=list(RetrievedChunk.__annotations__),
    )


def keyword_search(
    collection,
    document_id: str,
    keywords: Sequence[str],
    excluded: set[str],
    top_k: int,
) -> pd.DataFrame:
    """모든 핵심어가 함께 등장하는 청크를 원문 순서로 반환한다."""
    terms = {normalize(term) for term in keywords} - {""}
    if len(terms) < 2:
        return _rank([], excluded, top_k)
    matches = []
    for row in _document_rows(collection, document_id):
        text = normalize(row["content"])
        if all(term in text for term in terms):
            matches.append(row)
    matches.sort(key=lambda row: (row["block_id"], row["sequence_in_block"]))
    return _rank(matches, excluded, top_k)


def neighbor_search(
    collection, source: SourceReference, documents_directory: Path, excluded: set[str]
) -> pd.DataFrame:
    """같은 블록의 앞뒤 조각 또는 같은 섹션의 바로 옆 텍스트만 가져온다."""
    document_id = source["document_id"]
    rows = _document_rows(collection, document_id)
    current = next((r for r in rows if r["chunk_id"] == source["chunk_id"]), None)
    if current is None:
        return _rank([], excluded, 2)
    block_id, sequence = current["block_id"], current["sequence_in_block"]
    section = current["position"].get("section")
    blocks = json.loads(
        (documents_directory / f"{document_id}.json").read_text(encoding="utf-8")
    )["blocks"]
    index = next(
        (i for i, block in enumerate(blocks) if block["block_id"] == block_id), None
    )
    if index is None:
        return _rank([], excluded, 2)
    matches = []
    same = {r["sequence_in_block"]: r for r in rows if r["block_id"] == block_id}
    for step in (-1, 1):
        other = same.get(sequence + step)
        if other is not None:
            matches.append(other)
            continue
        if not section or not 0 <= index + step < len(blocks):
            continue
        block = blocks[index + step]
        if (
            block["type"] != "text"
            or block.get("position", {}).get("section") != section
        ):
            continue
        adjacent = [
            r
            for r in rows
            if r["block_id"] == block["block_id"]
            and r["type"] == "text"
            and r["position"].get("section") == section
        ]
        if adjacent:
            matches.append(max(adjacent, key=lambda r: -step * r["sequence_in_block"]))
    return _rank(matches, excluded, 2)
