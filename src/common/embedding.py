from math import isfinite

from openai import OpenAI

from . import kure
from .logging_utils import log_event

MAX_INPUT_TOKENS = 8192


def embed_texts(
    texts: list[str],
    *,
    client: OpenAI | None,
    model: str,
    log_module: str | None = None,
    device: str = "cpu",
) -> list[list[float]]:
    """문자열 목록을 한 번 요청하고 입력 순서대로 정상 벡터를 반환한다.

    클라이언트 생성·종료, 입력 구성·배치, 실패 로그와 재시도 정책은 호출자가 담당한다.
    문서 청크와 질문에 같은 모델·응답 검증을 사용할 수 있다.
    log_module을 지정하면 해당 로거에 API 응답의 토큰 사용량을 기록한다.
    """
    if not texts:
        return []

    if model == kure.KURE_MODEL:
        return kure.embed_kure(texts, device=device, log_module=log_module or __name__)
    if client is None:
        raise ValueError("OpenAI 임베딩에는 API 클라이언트가 필요합니다.")

    response = client.embeddings.create(
        model=model, input=texts, encoding_format="float"
    )
    if log_module is not None:
        api_usage = getattr(response, "usage", None)
        usage = None
        if api_usage is not None:
            usage = {
                "input_tokens": api_usage.prompt_tokens,
                "output_tokens": 0,
                "total_tokens": api_usage.total_tokens,
            }
        log_event(
            log_module,
            "token_usage",
            api="embeddings",
            model=model,
            input_count=len(texts),
            usage_source="api" if usage is not None else "unavailable",
            usage=usage,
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
