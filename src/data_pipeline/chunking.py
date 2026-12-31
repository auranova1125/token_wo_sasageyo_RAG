import hashlib
import json
import logging
from copy import deepcopy

import pandas as pd
from langchain_text_splitters import RecursiveCharacterTextSplitter

from src.common.logging_utils import log_event
from src.common.schemas import ParsedDocument

from .schemas import Chunk
from .table_chunking import MAX_CHARS, table_segments


def document_fingerprint(document: ParsedDocument) -> str:
    """파싱 문서와 색인에 저장된 문서가 같은지 비교할 수 있는 해시를 반환한다."""
    document_json = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(document_json.encode("utf-8")).hexdigest()


def chunk_document(
    document: ParsedDocument,
    *,
    chunk_size: int,
    chunk_overlap: int,
    table_max_chars: int | None = MAX_CHARS,
) -> pd.DataFrame:
    """검증된 ParsedDocument를 Chunk 행의 DataFrame으로 변환한다.

    텍스트는 중첩해 나누고 긴 일반 표는 행과 병합 범위를 고려해 나눈다.
    표지·목차와 빈 텍스트, 캡션이 빈 문자열인 이미지는 제외하며 빈 결과에도 Chunk 컬럼을 유지한다.
    """
    if table_max_chars is not None and (
        type(table_max_chars) is not int or table_max_chars <= 0
    ):
        raise ValueError("table_max_chars는 양수 또는 null이어야 합니다.")
    if chunk_size <= 0 or not 0 <= chunk_overlap < chunk_size:
        log_event(
            __name__,
            "chunking_failed",
            level=logging.ERROR,
            context=document,
            reason="invalid_chunking_settings",
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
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
    document_sha256 = document_fingerprint(document)

    for block in document["blocks"]:
        # 표지·목차는 원본에 보존하되 검색용 청크에서는 제외한다.
        if block["type"] in ("cover", "toc"):
            continue

        if block["type"] == "text":
            if not block["content"].strip():
                log_event(
                    __name__,
                    "chunk_skipped",
                    level=logging.WARNING,
                    context=block,
                    document_id=document["document_id"],
                    reason="empty_text_content",
                )
                continue
            # 긴 본문 끝의 공백만 별도 조각으로 남을 수 있다.
            segments = splitter.split_text(block["content"])
            content_segments = [segment for segment in segments if segment.strip()]
            if len(content_segments) != len(segments):
                log_event(
                    __name__,
                    "chunk_skipped",
                    context=block,
                    document_id=document["document_id"],
                    reason="empty_text_segment",
                    skipped_count=len(segments) - len(content_segments),
                )
        elif (
            block["type"] == "image"
            and block.get("attributes", {}).get("generated_image_caption") == ""
        ):
            # 점·빈 여백·로고는 캡션 단계에서 일부러 비운다. 캡션 누락은 임베딩 단계의 오류로 남긴다.
            log_event(
                __name__,
                "chunk_skipped",
                context=block,
                document_id=document["document_id"],
                reason="empty_image_caption",
            )
            continue
        else:
            content_segments = [block["content"]]

        split = (
            block["type"] == "table"
            and table_max_chars is not None
            and len(block["content"]) > table_max_chars
        )
        if split:
            segments = table_segments(block, table_max_chars)
        else:
            segments = (
                (text, block.get("attributes", {})) for text in content_segments
            )
        for sequence_in_block, (content, attributes) in enumerate(segments):
            # 분할 표는 실험 DB와 동일한 직렬화 규칙을 사용해 기존 벡터를 재사용한다.
            identity = json.dumps(
                [
                    document["document_id"],
                    block["block_id"],
                    *([] if split else [block["type"]]),
                    sequence_in_block,
                    content,
                ],
                ensure_ascii=False,
                separators=(",", ":") if split else None,
            )
            chunk_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]

            chunk: Chunk = {
                "chunk_id": chunk_id,
                "document_id": document["document_id"],
                "block_id": block["block_id"],
                "type": block["type"],
                "sequence_in_block": sequence_in_block,
                "content": content,
                "source_path": document["source_path"],
                "metadata": deepcopy(document["metadata"]),
                "position": deepcopy(block.get("position", {})),
                "attributes": deepcopy(attributes),
                "parsed_document_sha256": document_sha256,
                "chunk_size": chunk_size,
                "chunk_overlap": chunk_overlap,
            }
            chunks.append(chunk)

    log_event(
        __name__,
        "document_chunked",
        context=document,
        block_count=len(document["blocks"]),
        chunk_count=len(chunks),
    )
    return pd.DataFrame(chunks, columns=list(Chunk.__annotations__))
