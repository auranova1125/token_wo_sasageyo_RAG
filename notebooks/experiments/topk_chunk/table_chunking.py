"""긴 표 청킹 실험. 파싱 원본과 기본 파이프라인을 그대로 사용한다."""

from shutil import copytree

import pandas as pd

from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.embedding import embed_chunks
from src.data_pipeline.storage import _chroma_metadata
from src.data_pipeline.table_chunking import MAX_CHARS, split_table, table_segments
from src.evaluation.results import fingerprint
from src.rag.retrieval import open_collection


def prepare_tables(documents, chunking, limit=MAX_CHARS):
    """기존 데이터 파이프라인의 청크에서 긴 표만 교체할 실험용 행을 만든다."""
    changes, details = [], []
    for document in documents:
        blocks = {
            b["block_id"]: b
            for b in document["blocks"]
            if b["type"] == "table" and len(b["content"]) > limit
        }
        if not blocks:
            continue
        original = chunk_document(
            document,
            chunk_size=chunking.chunk_size,
            chunk_overlap=chunking.chunk_overlap,
            table_max_chars=None,
        )
        for row in original.loc[original.block_id.isin(blocks)].to_dict("records"):
            block = blocks[row["block_id"]]
            parts, header, safe, groups = split_table(block, limit)
            details.append(
                {
                    "document_id": row["document_id"],
                    "block_id": row["block_id"],
                    "old_id": row["chunk_id"],
                    "original_chars": len(row["content"]),
                    "parts": len(parts),
                    "header": header,
                    "groups": len(groups),
                    "max_chars": max(len(part[-1]) for part in parts),
                    "split_rows": sum(bool(part[2]) for part in parts),
                    "split_spans": sum(
                        part[1] not in safe and part[3] is None for part in parts[:-1]
                    ),
                    "total_chars": sum(len(part[-1]) for part in parts),
                }
            )
            for seq, (text, info) in enumerate(table_segments(block, limit)):
                chunk_id = fingerprint(
                    [row["document_id"], row["block_id"], seq, text]
                )[:16]
                changes.append(
                    {
                        **row,
                        "content": text,
                        "sequence_in_block": seq,
                        "chunk_id": chunk_id,
                        "attributes": info,
                    }
                )
    changed, audit = pd.DataFrame(changes), pd.DataFrame(details)
    assert changed.chunk_id.is_unique and audit.old_id.is_unique
    assert changed.content.str.len().max() <= limit
    return changed, audit


def build_index(base_config, trial_config, changes, audit, embedding_config):
    """기준 DB를 복사한 후 변경된 청크만 새로 임베딩하고 교체한다."""
    origin, target = base_config.persist_directory, trial_config.persist_directory
    if origin.resolve() == target.resolve() or target.exists():
        raise FileExistsError(f"실험용 새 경로가 필요합니다: {target}")
    if target.resolve().is_relative_to(origin.resolve()):
        raise ValueError("실험 DB는 기준 DB 밖에 있어야 합니다.")
    embedded = embed_chunks(changes, embedding_config)
    if embedded.embedding.isna().any():
        raise ValueError("표 임베딩 실패")
    copytree(origin, target)
    collection = open_collection(trial_config)
    previous = collection.get(ids=audit.old_id.tolist(), include=["metadatas"])
    if set(previous["ids"]) != set(audit.old_id):
        raise ValueError("기준 DB의 원본 청크가 일치하지 않습니다.")
    hashes = changes.groupby("document_id").parsed_document_sha256.first()
    if any(
        m["parsed_document_sha256"] != hashes[m["document_id"]]
        for m in previous["metadatas"]
    ):
        raise ValueError("기준 DB와 현재 원본이 다릅니다.")
    old_count = collection.count()
    for i in range(0, len(embedded), 128):
        batch = embedded.iloc[i : i + 128]
        collection.upsert(
            ids=batch.chunk_id.tolist(),
            embeddings=batch.embedding.tolist(),
            documents=batch.embedding_text.tolist(),
            metadatas=[_chroma_metadata(row) for _, row in batch.iterrows()],
        )
    collection.delete(ids=audit.old_id.tolist())
    assert collection.count() == old_count - len(audit) + len(changes)
    assert set(collection.get(ids=changes.chunk_id.tolist(), include=[])["ids"]) == set(
        changes.chunk_id
    )
    assert not collection.get(ids=audit.old_id.tolist(), include=[])["ids"]
    return collection.count()
