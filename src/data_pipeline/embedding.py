import json
import logging
from importlib.metadata import version
from platform import python_version

import pandas as pd
import tiktoken
from openai import APIError, OpenAI

from src.common.embedding import MAX_INPUT_TOKENS, embed_texts
from src.common.logging_utils import log_event

from .config import EmbeddingConfig
from .document_input import validate_image_filename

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
    """청크 행에서 공백을 정리한 본문, 이미지라면 생성 캡션을 반환한다.

    빈 본문·잘못된 이미지 파일명·누락된 캡션은 ValueError로 알린다. 원본 행은 변경하지 않는다.
    """
    if chunk["type"] == "image":
        validate_image_filename(chunk["content"])
        caption = chunk["attributes"].get("generated_image_caption")
        if not isinstance(caption, str) or not caption.strip():
            raise ValueError("이미지 블록에 유효한 generated_image_caption이 없습니다.")
        return caption.strip()

    content = chunk["content"].strip()
    if not content:
        raise ValueError("임베딩할 콘텐츠가 비어 있습니다.")
    return content


def embed_chunks(chunks: pd.DataFrame, config: EmbeddingConfig) -> pd.DataFrame:
    """Chunk DataFrame의 복사본에 임베딩 입력·벡터·모델·라이브러리 정보를 추가한다.

    입력 길이·배치 한도를 검사하며 행 또는 API 배치 실패는 로그 후 계속한다.
    실패한 행의 embedding은 None이다. 클라이언트는 이 호출 안에서 열고 닫는다.
    """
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
            log_event(
                __name__,
                "embedding_failed",
                level=logging.ERROR,
                context=chunk,
                model=config.model,
                reason=str(error),
            )
            continue

        chunks.at[row_index, "embedding_text"] = text
        token_count = len(encoding.encode(text, disallowed_special=()))
        if token_count > MAX_INPUT_TOKENS:
            log_event(
                __name__,
                "embedding_failed",
                level=logging.ERROR,
                context=chunk,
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
                    log_module=__name__,
                )
                if dimensions is None:
                    dimensions = len(vectors[0])
                if any(len(vector) != dimensions for vector in vectors):
                    raise ValueError("이전 요청과 벡터 차원이 일치하지 않습니다.")
            except (APIError, ValueError) as error:
                for row_index in batch:
                    log_event(
                        __name__,
                        "embedding_failed",
                        level=logging.ERROR,
                        context=chunks.loc[row_index],
                        model=config.model,
                        reason=f"{type(error).__name__}: {error}",
                    )
                continue

            for row_index, vector in zip(batch, vectors, strict=True):
                chunks.at[row_index, "embedding"] = vector

    return chunks
