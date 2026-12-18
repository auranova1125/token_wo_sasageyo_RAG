import hashlib
import json
from copy import deepcopy

from langchain_text_splitters import RecursiveCharacterTextSplitter

from .schemas import Chunk, ParsedDocument


def chunk_document(
    document: ParsedDocument,
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> list[Chunk]:
    """문서의 블록 순서를 유지하면서 타입별로 청킹한다."""
    if chunk_size <= 0 or not 0 <= chunk_overlap < chunk_size:
        raise ValueError(
            "chunk_size는 양수이고, chunk_overlap은 0 이상 chunk_size 미만이어야 합니다."
        )

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        length_function=len,
        strip_whitespace=False,
    )

    chunks: list[Chunk] = []

    for block in document["blocks"]:
        if block["type"] == "text":
            parts = (
                splitter.split_text(block["content"])
                if block["content"].strip()
                else []
            )
        else:
            # 표·도식·이미지는 빈 텍스트여도 블록 전체를 유지한다.
            parts = [block["content"]]

        for chunk_index, content in enumerate(parts):
            identity = json.dumps(
                [
                    document["document_id"],
                    block["block_id"],
                    block["type"],
                    chunk_index,
                    content,
                ],
                ensure_ascii=False,
            )
            chunk_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()

            chunk: Chunk = {
                "chunk_id": chunk_id,
                "document_id": document["document_id"],
                "block_id": block["block_id"],
                "type": block["type"],
                "chunk_index": chunk_index,
                "content": content,
                "source_path": document["source_path"],
                "metadata": deepcopy(document["metadata"]),
                "source": deepcopy(block.get("source", {})),
                "attributes": deepcopy(block.get("attributes", {})),
            }
            chunks.append(chunk)

    return chunks
