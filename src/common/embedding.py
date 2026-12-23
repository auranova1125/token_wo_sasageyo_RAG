from math import isfinite

from openai import OpenAI

MAX_INPUT_TOKENS = 8192


def embed_texts(
    texts: list[str],
    *,
    client: OpenAI,
    model: str,
) -> list[list[float]]:
    """문자열 목록을 한 번 요청하고 입력 순서대로 정상 벡터를 반환한다.

    클라이언트 생성·종료, 입력 구성·배치, 실패 로그와 재시도 정책은 호출자가 담당한다.
    문서 청크와 질문에 같은 모델·응답 검증을 사용할 수 있다.
    """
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
