"""KURE-v1의 고정 리비전과 로컬 추론. 문서와 질문에 같은 입력 규칙을 쓴다."""

from functools import lru_cache
from time import perf_counter

from .logging_utils import log_event

KURE_MODEL = "nlpai-lab/KURE-v1"
KURE_REVISION = "713cb98d202144a8b153da9fe023a4304a7fd097"
KURE_LIMIT = 8192
KURE_DIMENSIONS = 1024
KURE_METADATA = {
    "embedding_revision": KURE_REVISION,
    "embedding_input_format": "plain_text",
    "embedding_normalized": True,
    "embedding_max_tokens": KURE_LIMIT,
    "embedding_special_tokens": 2,
}


@lru_cache(maxsize=1)
def tokenizer():
    """고정한 토크나이저를 불러오고 시작·종료 토큰까지 포함한 한도를 확인한다."""
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(
        KURE_MODEL, revision=KURE_REVISION, local_files_only=True
    )
    if (
        tokenizer.model_max_length != KURE_LIMIT
        or tokenizer.num_special_tokens_to_add(pair=False)
        != KURE_METADATA["embedding_special_tokens"]
    ):
        raise ValueError("KURE 토크나이저의 입력 한도가 예상과 다릅니다.")
    return tokenizer


def token_count(text: str) -> int:
    """특수 토큰을 포함한 길이를 잘림 없이 센다."""
    return len(
        tokenizer().encode(
            text, add_special_tokens=True, truncation=False, verbose=False
        )
    )


@lru_cache(maxsize=1)
def encoder(device: str):
    """프로세스에서 같은 장치의 모델을 재사용한다."""
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(
        KURE_MODEL, revision=KURE_REVISION, device=device, local_files_only=True
    )
    if (
        model.max_seq_length != KURE_LIMIT
        or model.get_sentence_embedding_dimension() != KURE_DIMENSIONS
    ):
        raise ValueError("KURE 모델의 최대 입력 길이 또는 벡터 차원이 다릅니다.")
    return model


def embed_kure(texts: list[str], *, device: str, log_module: str) -> list[list[float]]:
    """문서는 지정한 장치에서, 질문은 기본값인 CPU에서 정규화한 벡터로 변환한다."""
    import numpy as np
    import psutil

    started = perf_counter()
    counts = [token_count(text) for text in texts]
    if max(counts) > KURE_LIMIT:
        raise ValueError(f"KURE 입력이 {KURE_LIMIT}토큰을 초과했습니다.")
    model = encoder(device)
    vectors = model.encode(
        texts, batch_size=len(texts), normalize_embeddings=True, show_progress_bar=False
    )
    if vectors.shape != (len(texts), KURE_DIMENSIONS) or not np.allclose(
        np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5
    ):
        raise ValueError("KURE 임베딩의 차원 또는 정규화 결과가 올바르지 않습니다.")
    log_event(
        log_module,
        "local_embedding_completed",
        model=KURE_MODEL,
        revision=KURE_REVISION,
        device=device,
        input_count=len(texts),
        input_tokens=sum(counts),
        elapsed_seconds=perf_counter() - started,
        rss_bytes=psutil.Process().memory_info().rss,
    )
    return vectors.tolist()
