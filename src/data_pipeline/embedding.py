import json
import logging
from collections.abc import Iterator
from contextlib import nullcontext
from dataclasses import dataclass
from importlib.metadata import version
from itertools import groupby
from operator import attrgetter
from platform import python_version

import numpy as np
import pandas as pd
import tiktoken
from openai import APIError, OpenAI

from src.common import kure
from src.common.embedding import MAX_INPUT_TOKENS, embed_texts
from src.common.logging_utils import log_event

from .config import EmbeddingConfig
from .document_input import validate_image_filename

MAX_REQUEST_TOKENS = 300_000
MAX_REQUEST_INPUTS = 2048
SECTION_TYPES = ("table", "schedule", "diagram")


@dataclass
class _EmbeddingInput:
    """배치 경계를 넘어도 원래 청크와 연결되는 API 입력 한 건."""

    row_index: int
    segment_index: int
    text: str
    token_count: int
    vector: list[float] | None = None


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


def _token_count(text: str, encoding: tiktoken.Encoding | None) -> int:
    if encoding is None:
        return kure.token_count(text)
    return len(encoding.encode(text, disallowed_special=()))


def _split_table(text: str, encoding: tiktoken.Encoding | None) -> list[str]:
    """행을 순서대로 묶고 한 행이 한도를 넘을 때만 문자 경계에서 나눈다."""
    segments = []
    current = ""
    for row in text.splitlines(keepends=True):
        if current and _token_count(current + row, encoding) > MAX_INPUT_TOKENS:
            segments.append(current)
            current = ""

        # 토큰을 직접 잘라 디코딩하면 한글이나 이모지의 바이트가 끊길 수 있다.
        while _token_count(row, encoding) > MAX_INPUT_TOKENS:
            low, high = 0, len(row)
            while high - low > 1:
                middle = (low + high) // 2
                if _token_count(row[:middle], encoding) <= MAX_INPUT_TOKENS:
                    low = middle
                else:
                    high = middle
            if low == 0:
                raise ValueError("한 문자도 임베딩 입력 한도에 담을 수 없습니다.")
            segments.append(row[:low])
            row = row[low:]
        current += row
    if current:
        segments.append(current)
    return segments


def _prepare_inputs(
    chunks: pd.DataFrame, model: str, encoding: tiktoken.Encoding | None
) -> list[_EmbeddingInput]:
    """청크의 전체 임베딩 본문을 보존하고 API에 보낼 구간만 별도로 구성한다."""
    inputs = []
    for row_index, chunk in chunks.iterrows():
        try:
            text = build_embedding_text(chunk)
            chunks.at[row_index, "embedding_text"] = text
            token_count = _token_count(text, encoding)
            if token_count <= MAX_INPUT_TOKENS:
                inputs.append(_EmbeddingInput(row_index, 0, text, token_count))
                continue
            if chunk["type"] != "table":
                log_event(
                    __name__,
                    "embedding_failed",
                    level=logging.ERROR,
                    context=chunk,
                    model=model,
                    reason="input_token_limit_exceeded",
                    token_count=token_count,
                )
                continue
            segments = _split_table(text, encoding)
        except ValueError as error:
            log_event(
                __name__,
                "embedding_failed",
                level=logging.ERROR,
                context=chunk,
                model=model,
                reason=str(error),
            )
            continue

        counts = [_token_count(segment, encoding) for segment in segments]
        log_event(
            __name__,
            "embedding_table_split",
            context=chunk,
            model=model,
            token_count=token_count,
            segment_token_counts=counts,
        )
        for index, (segment, count) in enumerate(zip(segments, counts, strict=True)):
            inputs.append(_EmbeddingInput(row_index, index, segment, count))
    return inputs


def _batches(
    inputs: list[_EmbeddingInput], batch_size: int
) -> Iterator[list[_EmbeddingInput]]:
    """청크 수 대신 실제 요청 구간 수와 토큰 합계로 배치를 나눈다."""
    batch = []
    batch_tokens = 0
    for item in inputs:
        if batch and (
            len(batch) >= min(batch_size, MAX_REQUEST_INPUTS)
            or batch_tokens + item.token_count > MAX_REQUEST_TOKENS
        ):
            yield batch
            batch = []
            batch_tokens = 0
        batch.append(item)
        batch_tokens += item.token_count
    if batch:
        yield batch


def _combine_vectors(segments: list[_EmbeddingInput]) -> list[float] | None:
    """모든 구간이 성공한 표만 토큰 수로 가중 평균한 뒤 단위 벡터로 변환한다."""
    if len(segments) == 1:
        return segments[0].vector
    if any(segment.vector is None for segment in segments):
        return None
    average = np.average(
        [segment.vector for segment in segments],
        axis=0,
        weights=[segment.token_count for segment in segments],
    )
    norm = np.linalg.norm(average)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("표의 가중 평균 벡터를 정규화할 수 없습니다.")
    return (average / norm).tolist()


def _section_text(chunk: pd.Series) -> str:
    """섹션 벡터를 섞을 청크의 섹션 경로. 대상이 아니거나 섹션이 없으면 빈 문자열이다."""
    if chunk["type"] not in SECTION_TYPES:
        return ""
    return (chunk["position"].get("section") or "").strip()


def _mix_vectors(
    content: list[float], section: list[float], weight: float
) -> list[float]:
    """길이를 1로 맞춘 두 벡터를 1:weight로 더하고 다시 길이를 1로 맞춘다."""
    mixed = np.zeros(len(content))
    for vector, ratio in ((content, 1.0), (section, weight)):
        mixed += ratio * np.asarray(vector) / np.linalg.norm(vector)
    norm = np.linalg.norm(mixed)
    if not np.isfinite(norm) or norm <= 1e-8:
        raise ValueError("섹션 벡터를 섞은 결과를 정규화할 수 없습니다.")
    return (mixed / norm).tolist()


def embed_chunks(chunks: pd.DataFrame, config: EmbeddingConfig) -> pd.DataFrame:
    """청크당 한 행과 한 벡터를 유지하며 긴 표만 나눠 임베딩한다.

    section_weight가 0보다 크면 표·일정표·도식의 벡터에 섹션 경로의 벡터를 섞는다.
    일부 구간이라도 실패하면 해당 청크의 embedding은 None으로 남기고 다음 배치를 처리한다.
    """
    chunks = chunks.copy().reset_index(drop=True)
    chunks["embedding_text"] = None
    chunks["embedding"] = None
    chunks["embedding_model"] = config.model
    chunks["library_versions"] = _library_versions()
    if config.section_weight > 0:
        chunks["section_weight"] = float(config.section_weight)
    if chunks.empty:
        return chunks

    local = config.model == kure.KURE_MODEL
    if local:
        chunks["library_versions"] = json.dumps(
            {
                **json.loads(chunks["library_versions"].iloc[0]),
                **{
                    name: version(name)
                    for name in ("sentence-transformers", "transformers", "torch")
                },
            },
            sort_keys=True,
        )
        chunks["embedding_revision"] = kure.KURE_REVISION
    encoding = None if local else tiktoken.encoding_for_model(config.model)
    inputs = _prepare_inputs(chunks, config.model, encoding)
    if not inputs:
        return chunks

    # 같은 섹션 경로는 한 번만 요청한다. 청크 입력과 구분하도록 행 번호를 -1로 둔다.
    sections: dict[str, _EmbeddingInput] = {}
    section_texts = pd.Series("", index=chunks.index, dtype=object)
    if config.section_weight > 0:
        section_texts = chunks.apply(_section_text, axis=1)
        for text in sorted(set(section_texts) - {""}):
            count = _token_count(text, encoding)
            sections[text] = _EmbeddingInput(-1, 0, text, count)

    dimensions = None
    requests = [*inputs, *sections.values()]
    if local:
        # 길이가 비슷한 입력끼리 묶어 패딩을 줄인다. 구간 결합에는 원래 순서를 쓴다.
        requests.sort(key=attrgetter("token_count"))
    session = nullcontext() if local else OpenAI(timeout=60.0, max_retries=2)
    with session as client:
        for batch in _batches(requests, config.batch_size):
            try:
                vectors = embed_texts(
                    [item.text for item in batch],
                    client=client,
                    model=config.model,
                    device=config.device,
                    log_module=__name__,
                )
                if dimensions is None:
                    dimensions = len(vectors[0])
                if any(len(vector) != dimensions for vector in vectors):
                    raise ValueError("이전 요청과 벡터 차원이 일치하지 않습니다.")
            except (APIError, ValueError, RuntimeError) as error:
                for item in batch:
                    if item.row_index < 0:  # 아래에서 이 섹션의 청크마다 기록한다.
                        continue
                    log_event(
                        __name__,
                        "embedding_failed",
                        level=logging.ERROR,
                        context=chunks.loc[item.row_index],
                        model=config.model,
                        segment_index=item.segment_index,
                        token_count=item.token_count,
                        reason=f"{type(error).__name__}: {error}",
                    )
                continue

            for item, vector in zip(batch, vectors, strict=True):
                item.vector = vector

    for row_index, group in groupby(inputs, key=attrgetter("row_index")):
        try:
            vector = _combine_vectors(list(group))
            section = section_texts.at[row_index]
            if vector is not None and section:
                if sections[section].vector is None:
                    raise ValueError("섹션 경로를 임베딩하지 못했습니다.")
                vector = _mix_vectors(
                    vector, sections[section].vector, config.section_weight
                )
            chunks.at[row_index, "embedding"] = vector
        except ValueError as error:
            log_event(
                __name__,
                "embedding_failed",
                level=logging.ERROR,
                context=chunks.loc[row_index],
                model=config.model,
                reason=str(error),
            )

    return chunks
