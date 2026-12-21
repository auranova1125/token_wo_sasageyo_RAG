import json
import logging

import tiktoken
from openai import APIError, OpenAI

from .config import EmbeddingConfig
from .schemas import Chunk

logger = logging.getLogger(__name__)

MAX_INPUT_TOKENS = 8192
MAX_REQUEST_TOKENS = 300_000
MAX_REQUEST_INPUTS = 2048


def build_embedding_text(chunk: Chunk) -> str:
    """검색용 임베딩 문자열을 반환한다."""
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
    chunk: Chunk,
    *,
    model: str,
    reason: str,
    token_count: int | None = None,
) -> None:
    """실패한 청크를 나중에 찾을 수 있도록 정보를 기록한다."""
    logger.error(
        json.dumps(
            {
                "event": "embedding_failed",
                "document_id": chunk["document_id"],
                "block_id": chunk["block_id"],
                "chunk_id": chunk["chunk_id"],
                "sequence_in_block": chunk["sequence_in_block"],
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
    """문자열 목록을 한 번 요청하고 입력 순서대로 벡터를 반환한다."""
    if not texts:
        return []

    response = client.embeddings.create(model=model, input=texts, encoding_format="float")
    ordered_embeddings = sorted(response.data, key=lambda item: item.index)

    if [item.index for item in ordered_embeddings] != list(range(len(texts))):
        raise ValueError("임베딩 응답의 개수 또는 인덱스가 입력과 일치하지 않습니다.")

    return [item.embedding for item in ordered_embeddings]


def embed_chunks(
    chunks: list[Chunk],
    config: EmbeddingConfig,
) -> dict[str, list[float]]:
    """오류 청크는 기록하고, 성공한 청크의 벡터를 반환한다."""
    if not chunks:
        return {}

    encoding = tiktoken.encoding_for_model(config.model)
    embeddings_by_chunk_id: dict[str, list[float]] = {}

    batches: list[list[tuple[Chunk, str]]] = []
    batch: list[tuple[Chunk, str]] = []
    batch_tokens = 0

    # batch 단위로 chunks 묶기
    for chunk in chunks:
        try:
            text = build_embedding_text(chunk)
        except ValueError as error:
            _log_chunk_error(chunk, model=config.model, reason=str(error))
            continue

        token_count = len(encoding.encode(text, disallowed_special=()))

        if token_count > MAX_INPUT_TOKENS:
            _log_chunk_error(chunk, model=config.model, reason="input_token_limit_exceeded", token_count=token_count)
            continue

        if batch and (
            len(batch) >= config.batch_size
            or len(batch) >= MAX_REQUEST_INPUTS
            or batch_tokens + token_count > MAX_REQUEST_TOKENS
        ):
            batches.append(batch)
            batch = []
            batch_tokens = 0

        batch.append((chunk, text))
        batch_tokens += token_count

    if batch:
        batches.append(batch)

    if not batches:
        return {}

    # embedding
    with OpenAI(timeout=60.0, max_retries=2) as client:
        for batch in batches:
            try:
                vectors = embed_texts([text for _, text in batch], client=client, model=config.model)
            except (APIError, ValueError) as error:
                for chunk, _ in batch:
                    _log_chunk_error(chunk, model=config.model, reason=f"{type(error).__name__}: {error}")
                continue

            embeddings_by_chunk_id.update((chunk["chunk_id"], vector) for (chunk, _), vector in zip(batch, vectors, strict=True))

    return embeddings_by_chunk_id
