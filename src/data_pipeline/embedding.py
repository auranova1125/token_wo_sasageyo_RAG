import json
import logging
from importlib.metadata import version
from math import isfinite
from platform import python_version

import pandas as pd
import tiktoken
from openai import APIError, OpenAI

from .config import EmbeddingConfig

logger = logging.getLogger(__name__)

MAX_INPUT_TOKENS = 8192
MAX_REQUEST_TOKENS = 300_000
MAX_REQUEST_INPUTS = 2048


def _library_versions() -> str:
    versions = {"python": python_version()}
    for package in (
        "pandas",
        "numpy",
        "langchain-text-splitters",
        "tiktoken",
        "openai",
        "chromadb",
    ):
        versions[package] = version(package)
    return json.dumps(versions, ensure_ascii=False, sort_keys=True)


def build_embedding_text(chunk: pd.Series) -> str:
    """청크 한 행에서 검색용 임베딩 문자열을 반환한다."""
    if chunk["type"] == "image":
        if not chunk["content"].strip():
            raise ValueError("이미지 블록에 파일명 또는 경로가 없습니다.")
        caption = chunk["attributes"].get("generated_image_caption")
        if not isinstance(caption, str) or not caption.strip():
            raise ValueError("이미지 블록에 유효한 generated_image_caption이 없습니다.")
        return caption.strip()

    content = chunk["content"].strip()
    if not content:
        raise ValueError("임베딩할 콘텐츠가 비어 있습니다.")
    return content


def _log_chunk_error(
    chunk: pd.Series,
    *,
    model: str,
    reason: str,
    token_count: int | None = None,
) -> None:
    """실패한 행의 식별 정보와 사유를 기록한다."""
    logger.error(
        json.dumps(
            {
                "event": "embedding_failed",
                "document_id": chunk["document_id"],
                "block_id": chunk["block_id"],
                "chunk_id": chunk["chunk_id"],
                "sequence_in_block": int(chunk["sequence_in_block"]),
                "type": chunk["type"],
                "model": model,
                "reason": reason,
                "token_count": token_count,
            },
            ensure_ascii=False,
        )
    )


def embed_texts(
    texts: list[str],
    *,
    client: OpenAI,
    model: str,
) -> list[list[float]]:
    """문자열 목록을 한 번 요청하고 입력 순서대로 정상 벡터를 반환한다."""
    if not texts:
        return []

    response = client.embeddings.create(
        model=model, input=texts, encoding_format="float"
    )
    ordered = sorted(response.data, key=lambda item: item.index)
    if [item.index for item in ordered] != list(range(len(texts))):
        raise ValueError("임베딩 응답의 개수 또는 인덱스가 입력과 일치하지 않습니다.")

    vectors = [item.embedding for item in ordered]
    for vector in vectors:
        if not isinstance(vector, list) or not vector:
            raise ValueError("임베딩 응답은 비어 있지 않은 숫자 목록이어야 합니다.")
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not isfinite(value)
            for value in vector
        ):
            raise ValueError("임베딩 응답에 유효하지 않은 숫자가 있습니다.")
    if len({len(vector) for vector in vectors}) > 1:
        raise ValueError("임베딩 응답의 벡터 차원이 서로 다릅니다.")
    return vectors


def embed_chunks(chunks: pd.DataFrame, config: EmbeddingConfig) -> pd.DataFrame:
    """같은 청크 행에 API 입력과 벡터를 채운다. 실패한 행은 벡터를 None으로 유지한다."""
    chunks = chunks.copy().reset_index(drop=True)
    chunks["embedding_text"] = None
    chunks["embedding"] = None
    chunks["embedding_model"] = config.model
    chunks["library_versions"] = _library_versions()
    if chunks.empty:
        return chunks

    encoding = tiktoken.encoding_for_model(config.model)
    batches: list[list[int]] = []
    batch: list[int] = []
    batch_tokens = 0

    for row_index, chunk in chunks.iterrows():
        try:
            text = build_embedding_text(chunk)
        except ValueError as error:
            _log_chunk_error(chunk, model=config.model, reason=str(error))
            continue

        chunks.at[row_index, "embedding_text"] = text
        token_count = len(encoding.encode(text, disallowed_special=()))
        if token_count > MAX_INPUT_TOKENS:
            _log_chunk_error(
                chunk,
                model=config.model,
                reason="input_token_limit_exceeded",
                token_count=token_count,
            )
            continue

        if batch and (
            len(batch) >= config.batch_size
            or len(batch) >= MAX_REQUEST_INPUTS
            or batch_tokens + token_count > MAX_REQUEST_TOKENS
        ):
            batches.append(batch)
            batch = []
            batch_tokens = 0
        batch.append(row_index)
        batch_tokens += token_count

    if batch:
        batches.append(batch)
    if not batches:
        return chunks

    dimensions = None
    with OpenAI(timeout=60.0, max_retries=2) as client:
        for batch in batches:
            try:
                vectors = embed_texts(
                    chunks.loc[batch, "embedding_text"].tolist(),
                    client=client,
                    model=config.model,
                )
                if dimensions is None:
                    dimensions = len(vectors[0])
                if any(len(vector) != dimensions for vector in vectors):
                    raise ValueError("이전 요청과 벡터 차원이 일치하지 않습니다.")
            except (APIError, ValueError) as error:
                for row_index in batch:
                    _log_chunk_error(
                        chunks.loc[row_index],
                        model=config.model,
                        reason=f"{type(error).__name__}: {error}",
                    )
                continue

            for row_index, vector in zip(batch, vectors, strict=True):
                chunks.at[row_index, "embedding"] = vector

    return chunks
