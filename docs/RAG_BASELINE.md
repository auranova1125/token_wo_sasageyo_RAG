# 단일 질문 멀티모달 RAG 베이스라인

저장된 Chroma DB에서 관련 청크를 검색하고, 본문·문서 메타데이터·원본 이미지를 근거로 답변하는 베이스라인의 구현 기준이다.
기준 설정과 후속 실험 변인을 구분해 기록한다. 이 문서는 구현 완료나 검색·답변 품질 검증 결과를 뜻하지 않는다.

## 목적과 범위

- 단순한 단일 질문을 입력받아 답변과 출처를 반환한다.
- 데이터 파이프라인에서 생성한 DB를 사용하며, 질문마다 문서 청킹·임베딩·적재를 다시 실행하지 않는다.
- 데이터 준비는 `uv run python -m src.data_pipeline`으로 별도 실행한다. 루트 `main.py`는 RAG 진입점으로 둔다.
- 검색·컨텍스트 구성·답변 생성을 분리해 이후 연속 질문 에이전트에서도 재사용할 수 있게 한다.
- 이미지 캡션 생성은 별도 작업이다. RAG는 제공된 캡션으로 검색하고 실제 이미지 파일을 답변 모델에 전달한다.

데이터 위치와 원본 연결 규칙은 [데이터 경로 규격](DATA_LAYOUT.md)을,
저장된 청크의 형식은 [data_pipeline 모듈 가이드](../src/data_pipeline/MODULE_GUIDE.md)를 따른다.

## 기준 설정

| 항목 | 베이스라인 |
| --- | --- |
| 질문 | 대화 이력이 없는 단일 질문 |
| 문서 저장소 | 데이터 파이프라인이 생성한 Chroma 컬렉션 |
| 질문 임베딩 | `text-embedding-3-small`. 저장된 벡터의 모델·차원과 일치 |
| 문서 검색용 텍스트 | 저장된 `embedding_text`. 본문 또는 이미지 캡션을 사용 |
| 검색 방식 | 타입 구분 없는 밀집 벡터 검색. 키워드 검색·하이브리드 결합·재정렬 미적용 |
| 검색 인덱스·거리 기준 | Chroma HNSW, `distance_metric=cosine` |
| 반환 거리 | `distance = 1 - cosine_similarity`. 작을수록 가까움 |
| 제목·섹션 필터 | 사용하지 않음 |
| 검색 개수 | `top_k=5` |
| 거리 임계값 | 초기에는 사용하지 않으며 검색 순위와 거리값을 기록 |
| 답변 컨텍스트 | 검색된 청크 원문, 아래에 정한 메타데이터와 출처 정보 |
| 문맥 확장 | 주변 청크·원본 블록 전체로 확장하지 않음 |
| 이미지 입력 | 원본 이미지와 보조 캡션 |
| 답변 모델 | `gpt-6-luna` |
| 토큰 예산 | 상위 5개 청크와 기본 생성 설정으로 시작. 별도 예산 튜닝·요약·절단 최적화는 후속 작업 |
| 실행 환경 | CLI와 독립 노트북이 같은 RAG 처리 모듈을 호출 |
| 실행 조합 | LangChain LCEL의 Runnable과 `\|` 연산자로 단계 연결 |

현재 문서 벡터를 그대로 사용한다. 제목·절 정보를 답변에 제공하는 것만으로 이미 생성된 임베딩이나 검색 순위가 바뀌지는 않는다.

## 처리 흐름

```text
사용자 질문
  → 질문 임베딩
  → Chroma에서 상위 청크 검색
  → 청크 본문·메타데이터·출처 정리
  → 검색된 이미지 파일 읽기 및 이미지 입력 구성
  → 텍스트·이미지 컨텍스트와 질문을 답변 모델에 전달
  → 답변과 출처, 필요한 실패 안내 반환
```

검색은 답변 생성이나 대화 상태에 의존하지 않게 구성한다.
대명사 해소·질문 재작성·반복 검색·에이전트의 도구 선택은 후속 작업이다.

### LCEL 구성과 실행

`pipeline.py`가 검색·컨텍스트·생성 단계를 LCEL 체인으로 조합한다.
초기화 시 `build_rag_chain(config)`로 체인을 한 번 준비하고 질문마다 `run_rag(question, chain)`에서 `.invoke()`를 호출한다.
질문마다 체인·모델·검색 클라이언트를 새로 구성하지 않는다.
`build_rag_chain()`은 리소스를 준비하고 검색·컨텍스트 구성·답변 생성 단계와 최종 반환을 연결한다.
검색·컨텍스트 구성·답변 생성은 일반 Python 함수로 제공하고, 각 함수에 필요한 입력을 꺼내 전달하는 `RunnableLambda`는 파이프라인에서 구성한다.
답변 생성 내부의 메시지 구성·모델 호출·응답 파싱·검증, 근거 없음 분기와 생성 로그는 `generation.py`의 `generate_answer()`가 담당한다.

`RunnablePassthrough.assign()`으로 다음 값을 순서대로 보존·추가한다.

```text
question → question + chunks → question + chunks + context
         → question + chunks + context + answer → 최종 결과
```

검색 결과는 DataFrame으로 유지하고, 파일 읽기 등 일반 Python 함수는 `RunnableLambda`로 연결한다.
답변 생성은 멀티모달 메시지 구성·`ChatOpenAI`·출력 파서의 조합으로 구성한다.
모델의 답변을 파싱한 뒤에도 컨텍스트의 출처 정보가 최종 반환 결과에 연결되도록 보존한다.

LCEL 연결만으로 실패 처리 정책이 적용되지는 않는다.
부분 이미지 실패는 컨텍스트 단계에서 처리하고, 근거 없음 분기는 답변 생성 모듈에서 처리한다.
검색·생성 예외는 발생 모듈과 생성 단계의 로그에 남기고 호출자에게 전달한다. CLI는 질문 처리 실패를 안내하고 다음 질문을 받는다.
공식 구성 방식은 [RunnableSequence](https://reference.langchain.com/python/langchain-core/runnables/base/RunnableSequence)를 참고한다.

### 설정과 모듈 입출력

[configs/rag.yaml](../configs/rag.yaml)을 [config.py](../src/rag/config.py)의 `load_config()`로 읽는다.
설정 파일은 프로젝트 루트의 `configs/` 바로 아래에 두며, DB 상대 경로는 실행 위치와 무관하게 프로젝트 루트에서 해석한다.
설정을 읽는 동안 DB를 생성하거나 모델을 호출하지 않는다. 기존 DB의 존재·컬렉션·임베딩 호환성 검사는 검색 모듈에서 처리한다.
설정 로딩의 성공·실패는 `src.rag.config` 이름으로 공통 로그에 기록한다.

- `retrieval`: DB 경로, 컬렉션, 질문 임베딩 모델, 거리 기준 `distance_metric`, `top_k`.
- `context`: 프로젝트 기준 상대 경로인 `image_directory`와 답변에 제공할 문서 메타데이터 필드 목록. 기준값은 아래의 9개 필드다.
- `generation`: 답변 모델. 생성 옵션은 모델 연결 단계에서 확인한다.

[schemas.py](../src/rag/schemas.py)는 모듈 사이에서 전달할 형식을 정의한다.

| 전달 값 | 형식과 내용 |
| --- | --- |
| 검색 결과 | DataFrame. `RetrievedChunk`가 한 행의 순위·거리·청크 원문·검색용 텍스트·원본 연결 필드를 정의 |
| 답변 컨텍스트 | `RagContext(content, sources)`. `content`는 LangChain 표준 텍스트·이미지 입력 블록 목록 |
| 출처 | `SourceReference`. 인용 ID, 근거 유형, 문서 정보 및 제공된 블록·위치·이미지 경로 |
| 내부 연결 상태 | `RagState`. 질문에 `chunks`, `context`, `answer`를 순서대로 추가 |
| 최종 반환 | `RagResult(answer, sources)`. 답변과 모델에 제공한 근거의 출처 목록. 처리 통계는 로그로 기록 |

`TypedDict`와 데이터 클래스는 전달 형식을 설명하며, 그 자체가 런타임 데이터 검증을 수행하지는 않는다.
출처의 `evidence_type`은 `content`, `metadata`, `image`로 구분한다.
메타데이터 출처에는 무관한 블록·페이지를 붙이지 않고, 이미지 출처에는 실제 전달한 이미지 경로를 연결한다.
컨텍스트의 이미지 입력은 [LangChain 표준 콘텐츠 블록](https://docs.langchain.com/oss/python/langchain/messages#multimodal-content)을 사용한다.

### 공통 임베딩과 로그

`src/common/embedding.py`의 `embed_texts(texts, *, client, model)`은 문자열 목록을 요청하고 응답 인덱스를 기준으로
벡터를 입력 순서에 맞춘다. 개수·인덱스·유효한 숫자·응답 내 차원을 검사하며, 오류는 호출자에게 전달한다.
데이터 파이프라인의 청크 임베딩과 RAG의 질문 임베딩에서 재사용한다.
청크의 캡션 선택과 배치 구성은 데이터 파이프라인에 두고, 질문 처리·컬렉션 호환성 검사는 검색 모듈에 둔다.
LCEL은 이 공통 함수를 호출하는 검색 단계를 연결한다.

`src/common/logging_utils.py`는 로그 설정·이벤트 기록·조회 함수를 제공한다.
진입점에서 `configure_logging(log_path, logger_name="src.rag")`를 호출하면
`src.rag` 하위 모듈의 로그를 `artifacts/logs/rag.jsonl`에 기록할 수 있다.
데이터 준비는 같은 함수에 `logger_name="src.data_pipeline"`과 별도 파일 경로를 전달한다.
파일에는 `INFO` 이상, 터미널에는 `WARNING` 이상을 기록하며 같은 패키지의 출력을 재설정해도 중복되지 않는다.
`read_logs(log_path, *, offset=0)`로 해당 실행 이후의 로그를 DataFrame으로 확인한다.
루트 `main.py`는 로그·설정·체인을 준비한 뒤 질문 루프에서 `run_rag()`를 호출한다.
초기화에 실패하면 안내 후 종료 코드 1로 종료하며, 질문 처리 실패는 기록·안내하고 다음 질문을 받는다.
답변과 함께 컨텍스트에 제공한 전체 출처를 표시한다. 실제 답변에 인용된 출처만 추린 목록은 아니다.
`notebooks/rag.ipynb`는 같은 설정·파이프라인·로깅 함수를 사용하는 독립 진입점이다.
질문 실행 후 `read_logs()`로 이번 질문의 검색 순위·컨텍스트·오류를 확인하며, 확인 셀은 API를 다시 호출하지 않는다.

### 검색 모듈

`src/rag/retrieval.py`의 `open_collection(config.retrieval)`은 기존 컬렉션을 열어 반환한다.
초기화 시 한 번 호출하고 여러 질문에서 같은 컬렉션을 사용한다. 질문 임베딩 클라이언트와 답변 모델도 파이프라인 초기화 시 준비해 재사용한다.
DB 파일이 없거나 컬렉션·임베딩 모델·차원·거리 기준이 맞지 않으면 초기화 실패를 기록하고 예외를 전달한다.
DB나 컬렉션을 새로 만드는 함수는 호출하지 않는다.
거리 기준은 데이터 파이프라인의 `storage.distance_metric`으로 컬렉션 생성 시 지정한다.
RAG의 `retrieval.distance_metric`은 컬렉션의 실제 HNSW `space`와 비교할 기대값이며 두 설정은 일치해야 한다.
`cosine`, `l2`, `ip`를 허용하며 베이스라인은 두 설정 모두 `cosine`이다.

`retrieve_chunks(question, *, config, collection, client)`는 공통 `embed_texts()`로 질문을 임베딩하고, 컬렉션의 차원과 비교한 뒤
`query_embeddings`로 상위 청크를 검색한다. 컬렉션이 비어 있으면 임베딩 API를 호출하지 않는다.
검색 개수는 `top_k`와 저장된 청크 수 중 작은 값이다. 타입 필터·거리 임계값은 적용하지 않는다.
Chroma의 `documents`는 `embedding_text`로, 별도 저장한 `content`는 원문으로 복원한다.
`metadata`, `position`, `attributes`의 JSON 문자열은 객체로 복원한다.
이 응답 변환은 `_parse_query_result()`가 담당하며 원본 문서를 다시 읽는 과정은 아니다.
검색 모듈은 일반 Python 함수로 구성하고, LCEL Runnable 연결은 `pipeline.py`에서 담당한다.

로그에는 질문·순위·거리·문서·블록·청크 ID를 연결한다.
`retriever_ready`에는 컬렉션에서 확인한 거리 기준과 `search_method="dense"`를,
`retrieval_started`에는 적용할 검색 방식·거리 기준·검색 개수를 기록한다.
손상된 결과 행은 `retrieval_chunk_skipped`로 기록하고 제외하며, 나머지 행의 원래 검색 순위는 유지한다.
질문 검증·임베딩·DB 검색·응답 복원 중 전체 실패는 `retrieval_failed`에 발생 단계를 기록하고 예외를 전달한다.
상위 파이프라인의 사용자 안내·실패 분기는 전체 체인을 연결할 때 구현한다.
검색 API 동작은 [Chroma Query and Get](https://docs.trychroma.com/docs/querying-collections/query-and-get)을 따른다.
거리 기준과 반환값 정의는 [Chroma 컬렉션 설정](https://docs.trychroma.com/docs/collections/configure)을 따른다.
후속 하이브리드 검색은 `retrieve_chunks()`의 벡터 검색 구간에 키워드 후보 검색·결과 통합을 추가하는 작업이며,
거리 기준 변경과는 별개의 실험이다.
질문 입력 한도는 [OpenAI Embeddings API](https://developers.openai.com/api/reference/resources/embeddings/methods/create)의 8,192토큰을 사용한다.

### 컨텍스트 구성 모듈

`src/rag/context.py`의 `build_context(chunks, config.context, *, project_root)`는
검색 결과 DataFrame을 받아 `RagContext(content, sources)`를 반환하는 일반 Python 함수다.
검색·모델 API를 호출하지 않으며, LCEL 연결은 `pipeline.py`에서 담당한다.

- 문서 메타데이터는 검색 결과에 등장한 문서별로 한 번 제공하며 설정한 필드 중 `None`이 아닌 값만 포함한다.
- 본문·표·일정표·도식은 검색 순서대로 `content` 전체와 부가 정보 `attributes`를 제공한다. 표의 병합 범위 등도 유지한다.
- 출처마다 `[C1]` 형태의 ID를 붙인다. 메타데이터 출처에는 블록·페이지를 붙이지 않고, 본문·이미지에는 문서·청크·블록과 제공된 위치를 연결한다.
- 이미지의 `content`는 파일명이며 `image_directory / document_id / content`로 상대 경로를 조합한다. 파일을 읽어 실제 형식·읽기 가능 여부를 확인하고 PNG·JPEG·WEBP·정적 GIF를 원본 바이트 그대로 Base64와 MIME 형식의 표준 이미지 블록으로 제공한다.
- `attributes`는 필터링용 복사본 없이 한 번만 전달한다. 이미지에는 생성 캡션이 보조 설명이라는 표시를 붙인다. 캡션 누락 시에도 원본 이미지가 유효하면 전달하고 경고를 기록한다.
- 이미지 실패 시 해당 이미지와 캡션을 근거에서 제외하고 로그·자료 누락 안내를 남긴다. 다른 근거는 유지한다.

`context_built` 로그에는 실제 텍스트 블록·출처·이미지 경로를 기록하고 Base64 데이터는 기록하지 않는다.
조합한 이미지 경로는 `sources`와 로그에만 보관한다. 모델용 출처 텍스트에서는 `image_path`를 제외하며, `position.image_path`도 모델에 전달하거나 이미지 로딩에 사용하지 않는다.
모델에는 질문·지시문과 `content`를 전달하고, `sources`는 코드가 출처를 연결·표시하는 데 사용한다.
`[C1]` 같은 출처 ID와 문서·블록·제공된 페이지·절 정보는 `content`에도 포함해 모델이 인용할 수 있게 한다.
이미지 오류는 `context_image_failed`, 캡션 누락은 `context_image_caption_missing`, 빈 본문은 `context_chunk_skipped`로 기록한다.
자료 누락 안내만 있을 수도 있으므로 답변 생성 모듈의 근거 없음 판단은 `content`의 길이가 아니라 `sources`를 기준으로 한다.
모델 메시지 구성·호출과 근거 없음 분기는 답변 생성 함수에 구현되어 있다. CLI와 노트북 모두 같은 파이프라인으로 이 함수를 호출한다.

이미지 형식은 [OpenAI 이미지 입력 요구사항](https://developers.openai.com/api/docs/guides/images-vision#image-input-requirements)을,
입력 블록은 [LangChain 멀티모달 메시지](https://docs.langchain.com/oss/python/langchain/messages#multimodal-content)를 따른다.

### 프롬프트와 답변 생성 모듈

`src/rag/prompts.py`는 시스템 프롬프트와 `PROMPT_VERSION`을 정의한다.
제공된 자료에 근거한 한국어 답변, `[C1]` 형식의 인용, 메타데이터·본문 충돌 표시,
표·일정표·도식의 구조 확인, 원본 이미지와 보조 캡션 구분, 확인 불가 시 원본 참고 위치 안내를 지시한다.
인용 ID 정합성과 답변 사실의 정확성을 자동 검증하는 기능은 포함하지 않는다.

`src/rag/generation.py`의 `generate_answer(question, context, *, model)`은 답변 문자열을 반환하는 일반 Python 함수다.
`RagState`에 의존하지 않으며, 질문·컨텍스트와 미리 준비한 모델을 입력으로 받는다.
모델 준비와 메시지 구성·응답 검증은 다음 함수가 담당한다.

- `create_model(config.generation)`: 재사용할 ChatOpenAI 모델을 준비한다.
- `build_messages(question, context)`: 시스템 지시문과 질문·컨텍스트를 메시지로 구성한다.
- `validate_answer(answer)`: 빈 응답을 거부하고 유효한 답변 문자열을 반환한다.

`pipeline.py`는 초기화할 때 `create_model()`을 한 번 호출하고, `generate_answer()`를 `RunnableLambda`로 감싸 답변 생성 단계로 연결한다.
`generate_answer()`는 일반 `if`문으로 근거 유무를 판단하고, 근거가 있으면 다음 순서로 처리한다.
함수 내부에서는 메시지 구성 → 모델 → 출력 파서 → 답변 검증을 `|`로 연결한다.
메시지 구성 람다는 현재 컨텍스트를 참조하며, `answer_chain.invoke(question)`으로 질문을 입력하여 체인을 실행한다.

```text
question + context
  → build_messages: 시스템 지시문 + 질문·context.content
  → ChatOpenAI
  → StrOutputParser
  → 빈 답변 검사
  → answer: str
```

`sources`는 모델에 별도로 전달하지 않는다. 질문과 함께 `context.content`의 텍스트·이미지 블록만 메시지에 포함한다.
`context.sources`가 비어 있으면 모델 호출 없이 확인 불가 안내를 반환한다.
모델에 전달할 메시지는 매 질문마다 새로 구성하며 이전 질문·답변을 추가하지 않는다.

| 생성 항목 | 적용 값 |
| --- | --- |
| 모델 | `gpt-6-luna` (`generation.model`) |
| API | Responses API (`use_responses_api=True`) |
| 응답 저장 옵션 | `store=False` |
| 클라이언트 시간 제한·재시도 | 요청 시간 제한 60초, 최대 재시도 2회 |
| 생성 옵션 | temperature·출력 토큰 한도·reasoning 설정을 별도로 지정하지 않고 모델 기본값 사용 |

`gpt-6-luna`의 텍스트·이미지 입력과 Responses API 지원은 [OpenAI 모델 문서](https://developers.openai.com/api/docs/models/gpt-6-luna)를 따른다.
체인 구성은 [LangChain ChatOpenAI](https://docs.langchain.com/oss/python/integrations/chat/openai)를 따른다.

모델 초기화 로그인 `generation_ready`는 생성 모듈에서 모델·프롬프트 버전·요청 방식을 기록한다.
실행 로그는 `generate_answer()`에서 시작·정상 완료 시 직접 기록하며, 예외는 `try/except`에서 기록한 뒤 호출자에게 전달한다.
`generation_started`는 질문을, `generation_completed`는 답변과 모델 사용 여부인 `model_used`를 기록한다.
`model_used`는 근거 없음 분기에서는 `False`, 모델을 거쳐 정상 반환한 경우에는 `True`이며 API 전송 횟수 계측값은 아니다.
요청 실패나 빈 답변은 `generation_failed`로 기록하고 예외를 전달한다. 요청 메시지 전체나 이미지 Base64는 로그로 복사하지 않는다.
최종 반환은 파이프라인에서 `RagResult(answer, context.sources)`로 구성한다.
CLI는 검색·생성 실패를 기록하고 다음 질문을 받는다. 노트북은 실행 로그를 표시한 뒤 예외를 전달하며, 이전 답변이 현재 질문의 결과로 남지 않도록 실행 전에 결과를 비운다.

## 검색 결과와 답변 컨텍스트

검색 결과에는 순위·거리, 문서·블록·청크 ID, 타입, `content`, 메타데이터·위치·부가 정보를 연결한다.
답변 모델에는 본문과 해석·출처 확인에 필요한 정보만 제공한다. 벡터·라이브러리 버전·해시 전체를 프롬프트에 나열하지 않는다.

| 블록 타입 | 답변에 제공할 내용 |
| --- | --- |
| `text` | 검색된 청크의 `content`와 문서·절 정보 |
| `table` | 일반 표의 `content` 전체와 제목 등 부가 정보 |
| `schedule` | 업무·시간 헤더, `■` 표시와 기간 설명을 포함한 `content` 전체 |
| `diagram` | 조직도·흐름도의 관계를 표현한 `flowchart TD` 콘텐츠 전체 |
| `image` | 실제 이미지 파일을 모델의 이미지 입력으로 전달하고 캡션을 보조 설명으로 제공 |

`cover`와 `toc`는 데이터 파이프라인에서 검색 청크 생성 대상에서 제외된다.
일정표·다이어그램은 파서가 서식의 의미를 콘텐츠로 변환하므로 원시 셀 색·테두리 등을 필수로 전달하지 않는다.
표·일정표·다이어그램을 중간에서 잘라 전달하지 않는다.

### 문서 메타데이터

검색에 쓰는 정보와 답변 근거로 제공하는 정보는 구분한다.
본문으로 검색했더라도 검색된 문서의 다음 필드는 답변에 함께 제공한다.

| 구분 | 제공 필드 |
| --- | --- |
| 사업 정보 | `project_name`, `organization`, `budget` |
| 공고 정보 | `notice_id`, `notice_round`, `published_date` |
| 입찰 기간 | `bid_start_date`, `bid_end_date` |
| 원본 식별 | `file_name` |

값이 `null`인 필드는 생략하며 값을 추정해 채우지 않는다. `0`과 같은 유효한 값은 누락값으로 취급하지 않는다.
`summary`와 `file_format`은 기준 컨텍스트에서 제외하되 저장 데이터에서는 보존한다.
본문과 목록 메타데이터를 근거로 한 사실을 구분하고, 값이 충돌하면 불일치를 안내한다.

### 이미지의 역할

```text
검색: generated_image_caption → 문서 임베딩 → 관련 이미지 청크 검색
답변: 원본 이미지 → 모델의 이미지 입력
      generated_image_caption → 보조 설명
```

이미지 파일은 `context.image_directory`, 검색된 청크의 `document_id`, `content`의 파일명을 조합해 찾는다.
합성 예시는 `image_directory: data/examples/images`, 실제 데이터는 `image_directory: data/images`를 사용한다.
조합한 프로젝트 기준 상대 경로를 현재 프로젝트 루트에 연결해 읽고, 모델이 지원하는 이미지 입력 형태로 변환한다.
로컬 파일 경로 문자열만 전달하는 것으로 이미지 입력을 대신하지 않는다.

원본 이미지 전달은 베이스라인의 범위다. 캡션만 읽은 답변을 원본 이미지를 확인한 결과로 표현하지 않는다.
이미지 누락·읽기·변환 실패는 아래 실패 처리 원칙을 따른다.

## 답변과 출처

- 검색된 본문·제공된 메타데이터·실제로 전달된 이미지에서 확인할 수 있는 내용을 근거로 답변한다.
- 근거가 부족하면 확인 불가와 참고할 원본 정보를 안내한다.
- 문서명·문서 ID·블록 ID·절 정보로 원본을 연결하며, 페이지는 제공된 경우에만 표시한다.
- 목록 메타데이터를 근거로 한 정보는 해당 출처 유형을 구분하고, 무관한 본문 블록에서 확인한 것으로 표시하지 않는다.

모델의 인용 표시는 `[C1]`처럼 짧은 식별자로 연결할 수 있다.
코드는 그 식별자를 `SourceReference.citation_id`로 실제 검색 결과와 원본 위치에 대응시킨다.
`RagResult.sources`는 제공한 근거의 목록이며, 답변에서 실제 인용한 항목은 답변 내 식별자로 구분한다.

## 누락과 실패 처리

실패는 로그에 기록하고 처리 가능한 나머지 흐름을 계속 진행한다. 실패를 정상 처리로 표시하거나 근거 없는 답변으로 대체하지 않는다.

| 상황 | 처리 원칙 |
| --- | --- |
| 이미지 등 일부 자료 누락·읽기 실패 | 해당 자료의 실패를 기록하고 사용 가능한 다른 근거로 진행. 필요한 경우 확인하지 못한 자료를 안내 |
| 메타데이터·페이지 정보 누락 | 해당 값을 생략하고 제공된 원본 식별정보로 출처 연결 |
| 검색 결과가 없거나 답변에 필요한 근거가 없음 | 확인 불가와 가능한 참고 정보를 반환 |
| 질문 임베딩·DB 검색 실패 | 단계와 사유를 기록하고 검색 실패 안내 반환. 다음 질문 처리 가능 상태 유지 |
| 답변 모델 API 실패 | 단계와 사유를 기록하고 실패 안내 반환. 다음 질문 처리 가능 상태 유지 |

로그에는 실패 단계·사유와 관련 질문·문서·블록·청크·이미지 참조를 연결한다.
입력 한도 등 모델 API 제약에 걸린 경우도 실패 처리 대상이며, 초기 베이스라인에 별도 컨텍스트 최적화 기능을 추가하지 않는다.

## 후속 실험 변인

기준 설정을 보존하고 한 번에 한 축씩 변경해 비교한다.

| 실험 축 | 기준 | 비교 후보 | 임베딩·저장 데이터 영향 |
| --- | --- | --- | --- |
| 컨텍스트 범위 | 검색된 청크 | 주변 청크, 원본 블록 전체 | 임베딩 재생성 불필요. 원본 JSON 조회·중복 블록 처리 필요 |
| 임베딩 입력 구성 | 본문 또는 이미지 캡션 | 제목·섹션 등을 결합한 입력 | 변경한 입력으로 임베딩 재생성 필요 |
| 사전 필터링 | 제목·섹션 제한 없음 | 제목·섹션으로 범위를 좁힌 뒤 벡터 검색 | 필터용 메타데이터 보강 필요. 벡터 재생성과는 구분 |
| 타입별 검색 | 전체 타입 통합 | 타입 제한, 타입별 후보 확보 후 통합 | 저장된 `type` 사용. 임베딩 재생성 불필요 |
| 검색 개수 | `top_k=5` | 검색 개수 변경 | 임베딩 재생성 불필요 |

제목·섹션의 임베딩 포함과 메타데이터 필터링은 별도 실험이다.
현재 `position`과 `attributes`는 중첩 정보를 JSON 문자열로 저장하므로, 제목·섹션 필터는 검색 가능한 개별 필드로 보강해야 한다.
타입별 검색을 위해 타입마다 DB나 컬렉션을 분리할 필요는 없다.

비교할 때는 모델·프롬프트·데이터·질문 조건을 고정한다.
타입별 후보 확보처럼 후보 수가 달라지는 실험은 후보 수와 실제 전달 컨텍스트도 함께 기록한다.

## 실행과 실험 기록

| 기록 항목 | 내용 |
| --- | --- |
| 코드와 설정 | 코드 커밋, 실제 사용한 설정과 프롬프트 버전 |
| 데이터 | DB·대응 파싱 JSON·원본 이미지를 포함한 데이터 버전 또는 스냅샷 |
| 모델 | 질문 임베딩 모델, 답변 모델, 실제 사용한 요청 옵션 |
| 입력 | 질문과 사용한 검색 조건 |
| 검색 | 검색 순위·거리·청크 ID·문서 ID·블록 ID |
| 컨텍스트 | 실제 전달한 본문·메타데이터·이미지 참조와 실패로 제외한 자료 |
| 결과 | 답변·출처·누락·실패 내역 |
| 실험 | 변경한 축과 값, 기준 설정과의 차이 |

이미지는 경로뿐 아니라 실제 파일 내용도 동일한 데이터 버전으로 보관한다.
검색 성공 여부와 답변 정확성을 구분해 확인할 수 있도록 검색 결과와 모델에 전달한 근거를 연결한다.

## 구현 시 검증과 후속 작업

베이스라인 구현에서는 다음 동작을 검증한다.

- CLI와 독립 노트북에서 저장된 DB로 단일 질문을 처리한다.
- 질문 임베딩과 저장된 벡터의 모델·차원이 일치한다.
- 원본 이미지가 실제 모델 입력에 포함되고 캡션은 보조 설명으로 사용된다.
- 답변의 출처를 검색된 문서·블록 및 제공된 위치로 추적할 수 있다.
- 일부 자료 누락 시 사용 가능한 나머지 근거로 진행하고, 전체 근거·API 실패 시 실패 안내와 로그를 남긴다.

평가 질문 세트는 베이스라인 구축 후 LLM으로 초안을 생성하고 문서·이미지와 대조해 검수한다.
검색·답변 품질 비교, 위 실험 변인 적용, 연속 질문 에이전트는 후속 작업으로 진행한다.

모델·라이브러리 변경 시 이미지 입력과 생성 요청 옵션의 호환성을 확인하고 실제 사용 값을 기록한다.
사전 논의 없이 새로운 필터·문맥 확장·대화 상태·토큰 예산 튜닝을 기준 설정에 포함하지 않는다.
