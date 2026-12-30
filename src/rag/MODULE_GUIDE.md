# rag 모듈 가이드

기존 Chroma DB에서 단일 질문과 관련된 청크를 검색하고, 원문·문서 메타데이터·원본 이미지로 답변을 생성한다. 반환값은 `RagResult(answer, sources)`다. 문서 청킹·적재와 캡션 생성은 선행 작업으로 둔다.

실행 명령은 [프로젝트 안내](../../README.md), 선택한 기준과 실험 변인은 [RAG 베이스라인](../../docs/guides/rag_baseline.md), 파일 위치는 [데이터 경로 규격](../../docs/guides/data_layout.md)을 따른다.

## 함수 연결

| 모듈 | 함수·정의 | 입력 → 출력 / 책임 |
| --- | --- | --- |
| `config.py` | `load_config(path, *, project_root)` | YAML → 검증된 `RagConfig`. DB·API는 열지 않음 |
| `schemas.py` | `RetrievedChunk`, `RagContext`, `SourceReference`, `RagResult`, `RagState` | 행·메시지·출처·반환값·내부 상태의 형식 |
| `metadata_filter.py` | `MetadataFilter(config, *, client).select(question)` | 질문 → `DocumentSelection`. LLM이 뽑은 조건으로 검색할 문서를 고르거나, 고르지 못하면 안내 문구를 반환 |
| `retrieval.py` | `open_collection(config)` | `RetrievalConfig` → 호환성을 확인한 기존 Chroma 컬렉션 |
| `retrieval.py` | `retrieve_chunks(question, *, config, collection, client, document_ids=None)` | 질문·기존 리소스 → 검색 순서의 청크 DataFrame. `document_ids`를 주면 그 문서 안에서만 검색 |
| `retrieval.py` | `search_vector(vector, *, collection, top_k, document_ids=None, preferred_types=(), bonus=0.0, contains=())` | 벡터 하나로 검색. 선호 타입의 점수에 가산점을 더해 정렬한 청크 DataFrame |
| `multi_query.py` | `retrieve_multi_query_chunks(question, *, config, collection, client, model, document_ids=None)` | 같은 문서 범위에서 원본·재표현 질문을 검색해 합친 순위의 청크 DataFrame을 반환 |
| `guided_search.py` | `retrieve_guided_chunks(question, *, config, collection, client, model, document_ids=None)` | 멀티쿼리와 같은 입출력. 타입 가산점, 사업명을 뺀 검색어, 문서별 검색어, 요구사항 번호 우선을 적용한 청크 DataFrame을 반환 |
| `guided_search.py` | `check_section_vectors(collection)` | 섹션 벡터를 섞어 만든 DB가 아니면 `ValueError` |
| `type_aware_rrf.py` | `augment_rrf_candidates(...)` | 원본 질문에서 유형을 감지하고 선택된 문서 안에서 유형별 유사도 1위 청크를 중복 없이 추가 |
| `reranking.py` | `rerank_chunks(question, candidates, *, model)` | 원본 질문과 RRF에서 전달받은 후보 전체(최소 10개)를 함께 비교해 최종 순위 1~10을 부여한 청크 DataFrame을 반환 |
| `context.py` | `build_context(chunks, config, *, project_root)` | 검색 DataFrame → `RagContext(content, sources)` |
| `generation.py` | `create_model(config, *, client)` | 생성 설정·호출자 소유 OpenAI 클라이언트 → 재사용할 `ChatOpenAI` |
| `generation.py` | `build_messages(question, context)` | 질문·컨텍스트 → 시스템·사용자 메시지 목록 |
| `generation.py` | `generate_answer(question, context, *, model, prompt_version)` | 질문·컨텍스트·모델 → 답변 문자열. 근거 없음 분기와 호출·검증 담당 |
| `citation_review.py` | `review_citations(question, context, draft, *, model)` | 인용 묶음별 판정과 원문 근거를 확인한 뒤 번호만 교체 |
| `generation.py` | `validate_answer(answer)` | 비어 있지 않은 답변 → 원래 문자열. 빈 답변은 `ValueError` |
| `prompts.py` | `SYSTEM_PROMPT`, `PROMPT_VERSION` | 근거 해석·답변 지시와 로그에 기록할 프롬프트 버전 |
| `pipeline.py` | `open_rag_chain(config)` | 설정 → `with` 구문 안에서 사용하는 재사용 체인 |
| `pipeline.py` | `run_rag(question, chain)` | 독립 질문 → `RagResult`. 질문별 실행 로그의 경계 |

```text
open_rag_chain(config): 컬렉션·동기 API 클라이언트·모델 준비
  run_rag(question, chain)
    question
      → assign(selection = MetadataFilter.select(...))  # 필터를 끄면 None. 안내 문구가 있으면 검색·답변 모델 호출을 건너뜀
      → assign(chunks = retrieve_guided_chunks(...))  # guided_search를 끄면 retrieve_multi_query_chunks(), 단일 검색은 retrieve_chunks()
        → augment_rrf_candidates(...)  # rerank_types에 설정한 유형만 보강
        → rerank_chunks(...)  # retrieval.rerank가 켜진 경우에만 실행
      → assign(context = build_context(...))
      → assign(answer = generate_answer(...))
        → review_citations(...)  # 검수를 켜고 출처가 있을 때만 수행
      → RagResult(answer, context.sources)
with 종료: 소유한 API 클라이언트 닫기
```

`RagState`는 위 연결 안에서만 사용한다. 처리 함수에는 질문·DataFrame·컨텍스트 등 필요한 값을 직접 전달한다. `generate_answer()`는 근거 유무를 `if`로 판단하며, 근거가 있으면 다음 LCEL 체인을 실행한다.

```text
질문 → build_messages(질문, 현재 컨텍스트) | 모델 | _log_token_usage | StrOutputParser | validate_answer
```

## 준비와 리소스 수명

```python
from pathlib import Path
from src.common.logging_utils import configure_logging
from src.rag.config import load_config
from src.rag.pipeline import open_rag_chain, run_rag

root = Path.cwd().resolve()  # 이 예제는 프로젝트 루트에서 실행
configure_logging(root / "artifacts/logs/rag.jsonl", logger_name="src.rag")
config = load_config(root / "configs/rag.yaml", project_root=root)
with open_rag_chain(config) as chain:
    result = run_rag("제출 방식은 무엇인가요?", chain)
    print(result.answer)
```

환경변수 `OPENAI_API_KEY`를 준비한 뒤 실행한다. CLI와 노트북은 루트 `.env`를 읽는다. 예제의 `run_rag()`는 실제 API를 호출한다.

`open_rag_chain()`은 기존 DB를 먼저 검사하고, 동기 OpenAI 클라이언트 한 개를 질문 임베딩과 답변 생성에서 함께 사용한다. 타임아웃은 60초, 최대 재시도는 2회다. 이 범위를 벗어나면 정상 종료·예외·중단 모두 클라이언트를 닫는다. `create_model()`과 `generate_answer()`는 전달받은 클라이언트를 닫지 않는다.

CLI는 `ExitStack`으로 전체 질문 루프의 연결 수명을 관리한다. 노트북은 준비 셀에서 `ExitStack`을 유지하고, 준비 셀 재실행 또는 연결 정리 셀에서 닫는다. 닫은 뒤 다시 질문하려면 준비 셀부터 실행한다. 실행은 동기 `invoke()`를 기준으로 한다.

## 설정과 데이터 계약

설정 파일은 프로젝트 루트의 `configs/` 바로 아래에 둔다. `RagConfig`는 프로젝트 루트와 아래 설정으로 구성한다. `metadata_filter`는 선택 설정이며, 없으면 필터를 쓰지 않는다.

| 설정 | 항목 |
| --- | --- |
| `RetrievalConfig` | `persist_directory`, `collection_name`, `embedding_model`, `top_k`, `distance_metric`, `multi_query`, `rerank`, `guided_search`, `rerank_types` |
| `ContextConfig` | `metadata_fields`, 프로젝트 기준 상대 `image_directory` |
| `GenerationConfig` | `model` |
| `MetadataFilterConfig` | `enabled`, `model`, `documents_directory`(파싱 문서 위치) |

DB 상대 경로는 프로젝트 루트에서 해석한다. 이미지 루트는 절대 경로·프로젝트 밖 경로를 허용하지 않는다. 설정 로딩은 DB를 만들지 않는다. DB를 열 때 컬렉션의 모델·차원·실제 HNSW 거리 기준을 검증한다. 저장 단계와 검색 단계의 설정이 맞아야 한다.

검색·컨텍스트·답변의 타입은 [schemas.py](schemas.py)에 정의한다. 블록 타입·문서 메타데이터·위치 정보는 [공유 문서 형식](../common/schemas.py)을 사용한다. `TypedDict`와 데이터 클래스는 계약을 표현하며 자동으로 입력을 검증하지 않는다. 검색 응답은 `TypeAdapter`로 검증한다.

| 전달 값 | 필드와 의미 |
| --- | --- |
| `RetrievedChunk` 행 | `rank`, `distance`, 식별정보, `content`, `embedding_text`, `source_path`, `parsed_document_file`, `metadata`, `position`, `attributes` |
| `RagContext.content` | 모델에 전달할 LangChain 표준 텍스트·이미지 블록 목록 |
| `RagContext.sources` | 모델에 제공한 근거를 원본과 연결하는 출처 목록 |
| `RagResult` | `answer: str`, `sources: list[SourceReference]` |

검색 결과의 `metadata`, `position`, `attributes`는 딕셔너리다. 저장 조회 `read_chunks()`와 같은 디코더를 사용한다. `rank`는 Chroma 검색 순서이며 1부터 시작한다. 손상된 행이 제외돼도 원래 순위를 유지한다. 빈 결과에도 `RetrievedChunk` 컬럼을 유지한다.

검색은 공통 `embed_texts()`로 질문을 임베딩해 `collection.query()`에 직접 전달한다. 기준 검색은 전체 타입 통합·`top_k=10`·cosine 거리이며 `distance = 1 - cosine_similarity`다. 작은 값이 가까우며 거리만으로 답변 정확성을 판단하지 않는다. 빈 컬렉션은 임베딩 API를 호출하지 않는다.

`retrieval.multi_query: true`, `guided_search: false`인 기준 멀티쿼리는 원본 질문과 재표현 3개를 같은 문서 범위에서 검색한다. 리랭킹을 켜면 각 검색에서 최대 30개를 가져와 `fuse_rankings()`로 합친 뒤 상위 30개를 전달한다. 리랭킹을 끄면 검색별 상위 10개를 합쳐 10개를 전달한다. RRF 상수는 60이다. `metadata_filter.enabled`는 원본 질문에서 검색 범위를 한 번 결정한다. 안내 문구가 있으면 재표현과 검색·답변 생성을 건너뛴다.

### 타입 가산점과 문서별 검색어 (C 개선안)

`configs/rag.yaml`의 `retrieval.guided_search: true`로 켜며 현재 기본값이다. `multi_query: true`일 때만 적용하고 거리 기준은 `cosine`이어야 한다. 섹션 벡터를 섞은 `data/vector_store_500_section_table3000/` DB를 사용한다. 기본 설정에서는 검색어별 상위 30개를 합쳐 후보 30개를 구성한 뒤 유형별 후보 보강과 리랭킹을 실행한다. 리랭킹을 끄면 후보 수는 10개다.

1. 원본 질문과 생성한 검색어 3개를 쓴다. 검색어마다 근거가 있을 법한 자료 그룹을 고르고, 그 타입의 cosine 점수에 0.1을 더한다. 그룹이 둘이면 0.05씩이다. 원본 질문에는 더하지 않는다. 본문과 이미지는 한 그룹이라 항상 같은 값을 받는다.
2. 검색할 문서가 정해졌으면 생성한 검색어에서 사업명과 기관명을 뺀다.
3. 문서가 2개 이상이고 후보 수(기본 30개) 이하이면 문서마다 검색어 3개를 따로 만들고 같은 순위끼리 번갈아 가져온다. 이 검색에는 가산점을 주지 않는다. 문서가 후보 수보다 많으면 함께 검색한다.
4. 문서가 정해졌고 질문에 `PSR-002` 같은 요구사항 번호가 있으면, 그 번호가 적힌 청크를 최대 3개까지 맨 앞에 둔다.

문서가 정해지지 않으면 1번만 적용한다. 가산점은 순위에만 쓰고 `distance`에는 원래 거리를 남기므로 `rank`와 거리순이 다를 수 있다. 검색어 응답의 형식이 틀리면 한 번 다시 요청하고, 다시 틀리면 예외를 전달한다. 검색어, 고른 그룹, 최종 순위는 `multi_query_details` 로그에 남는다. 비교 결과와 한계는 [실험 보고서](../../docs/experiments/rag_multi_field_embedding.md)에 있다.

### Type-aware RRF 2절 (프로젝트 기본값)

`retrieval.rerank: true`, `multi_query: true`, `top_k: 10`에서 `retrieval.rerank_types`로 보강할 자료 유형을 고른다.

- `[]` 또는 생략: 기존 v4 2절 기준군. 유형 감지·추가 검색을 생략한다.
- `[schedule, diagram]`: 실험 1절. 일정과 다이어그램을 보강한다.
- `[schedule, diagram, table]`: 실험 2절. 표까지 보강한다. 프로젝트 기본 설정이다.

생성 모델이 원본 질문 한 건에서 필요한 자료 유형을 한 번에 판단한다. 감지된 유형 중 설정에 포함된 것만 일정 → 다이어그램 → 표 순으로 검색한다. 사용할 유형이 있으면 원본 질문을 한 번 더 임베딩해 유형별 검색에 공유한다. 문서 필터의 범위 안에서 각 유형의 유사도 1위만 찾는다. 필터가 전체 문서를 허용하면 전체가 대상이다.

기본 RRF 후보와 순서를 보존한다. 유형별 1위 청크를 뒤에 붙이고, 같은 `chunk_id`가 이미 있으면 2위로 대체하지 않는다. 유형별 검색 결과가 없으면 건너뛴다. 기본 30개라면 1절은 30~32개, 2절은 30~33개를 리랭커에 전달한다. `type_aware_rrf_completed` 이벤트에서 감지 유형, 보강 전후 후보 수, 유형별 처리 내역(`added`, `duplicate`, `no_hit`)을 확인한다. 유형 감지·검색 호출 오류는 기존 체인의 오류 처리 경로로 전달한다.

### v4 2절 기본 목록형 리랭킹

프로젝트 기본 설정은 `retrieval.rerank: true`, `multi_query: true`, `top_k: 10`이다. 유형별 보강을 마친 후보 전체와 원본 질문을 생성 모델에 한 번에 전달한다. 후보에는 임시 번호와 문서 ID, 타입, 메타데이터, 위치, 본문, 부가 정보가 포함된다. 이미지는 이 단계에서 캡션 등 텍스트만 사용한다.

`rank_basic_v4`는 1부터 시작하는 서로 다른 후보 번호 10개를 JSON 정수 배열로 받는다. 예를 들어 첫 번호가 7이면 RRF 7위 청크를 최종 1위(C1)로 사용한다. 후보 부족, 잘못된 응답, 모델 호출 실패는 호출자에게 전달하고 답변 생성을 건너뛴다. `multi_query_details.fused`에 보강 전 순위가, `type_aware_rrf_completed.trace`에 추가 후보가, `reranking_completed.number_order`에 최종 선택 번호가 남는다. 평가와 컨텍스트 구성에는 재정렬된 10개만 전달한다.

1차 통합 검색을 재현하려면 `persist_directory: data/vector_store_500`, `guided_search: false`, `rerank_types: []`, `rerank: false`로 설정한다. 단일 검색 실험은 여기에 `multi_query: false`를 설정한다. `open_rag_chain(..., retriever=...)`에 저장 순위를 전달하면 필터·검색·리랭킹을 건너뛴다.

## 컨텍스트와 출처

문서 메타데이터를 문서당 한 번씩 먼저 제공하고, 검색 순서대로 블록 내용을 추가한다. 메타데이터는 설정된 필드 중 `None`이 아닌 값만 포함하며 `0`은 유지한다.

| 블록 타입 | 구성 |
| --- | --- |
| `text` | 검색된 청크의 원문 전체 |
| `table` | 표 콘텐츠 전체와 제공된 부가 정보 |
| `schedule` | 헤더·기간·`■` 표시를 포함한 일정표 콘텐츠 전체 |
| `diagram` | 조직도·흐름도를 표현하는 `flowchart TD` 콘텐츠 전체 |
| `image` | 원본 이미지 입력과 부가 정보의 생성 캡션 |

`cover`, `toc`는 데이터 준비에서 검색 청크를 생성하지 않는다. 주변 청크나 원본 JSON을 조회해 문맥을 확장하지 않는다.

이미지는 `{image_directory}/{document_id}/{content}`로 찾는다. `content`는 파일명이다. 실제 PNG·JPEG·WEBP·정적 GIF 바이트를 검증해 Base64와 MIME 타입으로 전달하며 원본 경로 문자열로 대체하지 않는다. `position.image_path`는 이미지 로딩에 쓰지 않는다.

`SourceReference.evidence_type`은 `metadata`, `content`, `image`다. 문서 메타데이터에는 처음 등장한 순서로 `D1`, `D2`를 부여한다. 청크는 실제 검색 순위를 사용해 `C1`, `C2`로 표시한다. 2위 이미지를 전달하지 못해도 3위 청크는 `C3`이다. 출처 목록에는 문서·원본 경로와 해당되는 청크·블록·위치·이미지 경로를 보존한다. 알 수 없는 페이지는 만들지 않는다.

답변 모델은 `context.content`와 질문을 읽는다. `sources` 목록을 별도로 전달하지 않지만, content의 텍스트에 인용 ID와 문서·블록·위치 정보가 포함된다. 계산한 이미지 경로는 출처·로그용이며 모델용 텍스트에는 넣지 않는다. 이미지 자체는 메시지에 포함한다.

`RagResult.sources`는 제공한 전체 근거다. 답변에서 실제 인용한 출처만 추린 결과가 아니며 별도 인용 ID 검증은 수행하지 않는다.

## 생성과 실패 정책

답변은 `gpt-6-luna`의 Responses API를 사용한다. `store=False`이며 temperature·출력 토큰 상한·reasoning 요청 옵션은 별도로 지정하지 않아 기존 모델 기본 동작을 유지한다. 메시지는 매 질문 새로 만들고 이전 질답은 추가하지 않는다.

프롬프트는 의미가 같은 표현·부정 조건·표와 도식의 관계·근거를 종합한 설명을 허용한다. 문서 고유의 금액·기한·의무를 추정해 채우지 않고, 실제 이미지와 생성 캡션의 역할을 구분한다. 버전은 `prompts.py`에서 관리한다.

`generation.prompt_version`의 기본값은 `rfp-rag-baseline-v4`다. `rfp-rag-v5-trial`은 요청 항목과 절차의 끝, 공통·추가 항목, 주장별 출처를 확인하도록 지시한다. `generation.citation_review`는 프로젝트 설정에서 `true`다. 옵션을 생략하면 기존 호출과 호환되도록 검수를 끈다.

검수를 켜면 초안과 동일한 참고자료를 한 번 더 전달한다. 인용 묶음에 R 번호를 매기고 모두 한 번씩 판정한다. 잘못된 인용은 새 출처의 원문에 근거 구절이 존재할 때만 바꾼다. 검수 모델은 주장과 근거의 의미를 판정하고 코드는 원문 일치와 출처 ID를 확인한다. 판정과 변경 내역은 `citation_review_completed`에 기록한다. 검수 호출이 실패하면 `citation_review_failed`를 기록하고 초안에서 확인되지 않는 출처 번호만 `[출처 확인 불가]`로 표시한다.

| 상황 | 처리 |
| --- | --- |
| 설정·DB·컬렉션 호환성 오류 | 초기화 중단. CLI 종료 코드 1 |
| 손상된 검색 레코드 | 식별정보와 원래 순위를 기록하고 해당 행 제외 |
| 이미지 누락·읽기 실패 | 오류·근거가 아닌 누락 안내를 남기고 다른 근거로 진행 |
| 유효한 이미지의 캡션 누락 | 경고 후 실제 이미지 전달 |
| 빈 비이미지 본문 | 경고 후 해당 청크 제외 |
| `context.sources` 없음 | 모델 호출 없이 확인 불가 안내 반환 |
| 질문·임베딩·DB 검색·모델 API·빈 응답 오류 | 단계 로그와 실행 실패 로그를 남기고 호출자에게 예외 전달 |
| `KeyboardInterrupt` | 실행 중단 로그 후 호출자에게 전달. CLI는 루프 종료 |

CLI·노트북 직접 질답은 질문 실패를 안내하고 다음 질문을 받는다. 노트북의 단일 예시 실행 셀은 로그를 읽은 뒤 예외를 전달한다.

## 로그와 결과 확인

`run_rag()`가 실행마다 `run_id`를 만들고 하위 LCEL 단계까지 공유한다. 같은 체인으로 다음 질문을 실행해도 다른 ID를 사용한다.

```text
rag_run_started: 질문
  retrieval_started → token_usage(질문 임베딩) → retrieval_hit → retrieval_completed
  context_built: 실제 텍스트·출처·이미지 참조
  generation_started: 모델·프롬프트 버전
  token_usage: 답변 생성의 입력·출력·합계와 제공된 캐시·추론 토큰 상세
  generation_completed: model_used
  rag_answer: 답변·출처
rag_run_completed: elapsed_seconds, input_tokens, output_tokens, total_tokens, token_usage_complete
```

실패하면 `rag_run_failed`, 중단하면 `rag_run_interrupted`로 끝난다. 질문 전문은 시작과 최종 실패, 답변 전문은 `rag_answer`에 기록한다. 질문 처리의 전체 traceback은 최종 실패에서 한 번 기록한다. `model_used`는 근거 없음 분기를 통과해 모델로 정상 생성했는지 나타내며 요청 횟수는 아니다.

`token_usage`는 API 응답에서 받은 사용량이다. 질문 임베딩은 `api="embeddings"`, 답변 생성은 `api="responses"`로 구분하며 같은 질문의 `run_id`를 공유한다. 생성 응답을 문자열로 변환하기 전에 `AIMessage.usage_metadata`를 기록하므로 빈 답변 검증에 실패해도 사용량은 남는다. 사용량이 없는 응답은 `usage=null`로 구분하며, 모델을 호출하지 않은 분기에서는 생성 사용량 이벤트도 없다. SDK 내부 재시도나 응답을 받지 못한 요청의 사용량까지 집계하는 것은 아니다.

`rag_run_completed`에는 해당 질문의 임베딩·답변 생성 토큰 합계도 기록한다. 일부 응답의 사용량이 없으면 확인된 값만 합산하고 `token_usage_complete=False`로 표시한다. 모든 응답의 사용량이 없으면 합계는 `null`, API 호출 없이 사용량 이벤트가 없으면 0이다. 실패·중단 시에는 기존 개별 `token_usage` 이벤트를 조회한다.

CLI와 노트북의 직접 질답·예시 질문 실행은 이번 실행 이후의 로그를 읽어 `소요 시간: 1.23초 | 사용 토큰: 1,234`처럼 요약한다. 일부 사용량이 누락되면 `(확인된 사용량만)`을 붙이고, 합계 기록이 없으면 `확인 불가`로 표시한다. 시간 기록이 없으면 진입점에서 측정한 시간을 사용한다.

`context_built`에는 실제 전달한 텍스트·출처·이미지 경로를 기록하며 이미지 Base64와 임베딩 벡터는 기록하지 않는다. 이미지 표시는 기록된 경로의 현재 파일을 다시 읽으므로 사후에 파일을 바꾸면 당시 이미지와 달라질 수 있다.

[RAG 노트북](../../notebooks/baseline/rag.ipynb)의 저장된 실행 선택 셀에서 `run_id`를 골라 CLI 실행도 분석한다. **토큰 사용량** 셀에서 선택한 실행의 API·모델별 사용량과 합계를 확인한다. 이전 로그는 그대로 읽되 사용량 기록 전의 로그에서는 토큰 수를 복원하지 않는다. 실행 ID 도입 전 기록은 ID로 묶을 수 없다. 공통 필드와 조회 예제는 [공통 모듈 가이드](../common/MODULE_GUIDE.md)를 참고한다.
질문 한 건의 검색·컨텍스트·답변·실패를 이어서 확인하는 방법은 [로그 조회·분석 가이드](../../docs/guides/logging_guide.md)에 정리한다.

## 평가용 중간값 수집

`open_rag_chain(config, capture=...)`에 선택적 dict를 전달하면 완료한 검색·컨텍스트·답변 단계의 값을 chunks·context·answer 키로 보관한다. 일반 질답에서는 생략한다. 평가 호출자는 질문마다 dict를 비워 이전 질문의 부분 결과가 섞이지 않게 한다. 기존 RagResult와 검색·생성 동작은 유지하며, 정답 정보는 RAG에 전달하지 않는다.
