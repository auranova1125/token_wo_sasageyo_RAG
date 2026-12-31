# common 모듈 가이드

파싱·데이터 준비·RAG가 공유하는 문서 형식, 임베딩 요청, 로깅 기능이다. 청크 구성·검색·답변 정책은 각 처리 모듈이 담당한다.

## 공유 문서 형식

`schemas.py`의 `BlockType`, `PositionInfo`, `ParsedBlock`, `DocumentMetadata`, `ParsedDocument`를 세 모듈이 같은 정의로 사용한다. 문서 JSON의 필드·자료형은 유지하며 타입 정의 위치만 공유한다. `TypedDict`는 계약을 표현하고, 실제 값 검증과 실패 정책은 각 처리 모듈이 담당한다.

청크·적재 결과는 `data_pipeline/schemas.py`, 검색·답변 결과는 `rag/schemas.py`, 파싱 내부 입력·실행 결과는 `parsing/schemas.py`에서 정의한다.

## 모델과 메시지

`model.create_model(model_name, *, client)`은 호출자가 관리하는 클라이언트로 모델을 준비한다. `build_messages()`는 질문·텍스트·이미지·시스템 프롬프트를 결합하고, `generate_text()`는 토큰 사용량을 기록한 뒤 답변 텍스트를 검증한다. 단일 질문과 대화형 에이전트의 프롬프트는 각각의 `generation.py`에 둔다.

## 임베딩

`embedding.embed_texts(texts, *, client, model, log_module=None) -> list[list[float]]`는 문자열 목록을 한 번 요청해 입력 순서대로 벡터를 반환한다. 빈 입력은 API 호출 없이 빈 목록을 반환한다.

응답 인덱스·개수·유한한 숫자·벡터 차원을 확인하고 잘못된 응답은 `ValueError`로 알린다. API 예외도 호출자에게 전달한다. 클라이언트 생성·종료·재시도·입력 길이·배치·실패 로그는 호출자 책임이다. 단일 입력 토큰 한도 `MAX_INPUT_TOKENS=8192`를 공유한다.

데이터 준비는 이 함수를 배치별로 호출하며 행별 실패를 유지한다. RAG는 질문 한 개를 임베딩하고 컬렉션 차원과 비교한다.

두 호출자는 `log_module=__name__`을 전달해 각 패키지의 로그 파일에 `token_usage` 이벤트를 기록한다. `api="embeddings"`, `model`, `input_count`와 API 응답의 입력·합계 토큰 수를 보존한다. 임베딩의 출력 토큰은 0이다. 벡터 검증 전에 기록하므로 응답이 검증에 실패해도 받은 사용량은 남는다. 응답에 사용량이 없으면 `usage_source="unavailable"`, `usage=null`로 기록한다. `log_module`을 생략하면 사용량 이벤트를 기록하지 않는다.

## 로그 함수

| 함수 | 역할 |
| --- | --- |
| `configure_logging(log_path, *, logger_name)` | 지정한 패키지 아래의 로그를 UTF-8 JSONL에 누적하고 경고 이상을 콘솔에 짧게 출력 |
| `log_event(module_name, event, *, level=INFO, context=None, exc_info=False, **details)` | 이벤트와 필요한 식별정보·상세값을 기록 |
| `log_run(module_name, event_prefix, *, run_id=None, **details)` | `with` 범위에 지정한 실행 ID 또는 새 ID를 부여하고 시작·완료·실패·중단 및 소요 시간을 기록. 정상 완료에 토큰 합계 추가 |
| `read_logs(log_path, *, offset=0, run_id=None)` | 바이트 위치 이후의 로그를 DataFrame으로 읽고 선택한 실행 ID로 필터링 |
| `format_run_summary(summary, *, elapsed_seconds=None)` | 종료 로그의 시간·사용 토큰 합계를 한 줄로 변환. 시간 기록이 없으면 전달받은 측정값 사용 |

파일에는 INFO 이상, 콘솔에는 WARNING 이상을 기록한다. 설정을 다시 호출하면 이 모듈이 설치한 핸들러만 교체하며 루트 로거와 다른 패키지의 출력 설정은 유지한다. 일반 Python 로거의 메시지도 JSONL의 `message` 이벤트로 기록할 수 있다.

`context`에 문서·블록 딕셔너리 또는 청크 Series를 전달하면 `document_id`, `block_id`, `chunk_id`, `sequence_in_block`, `type`만 추출한다. 본문·벡터를 자동 복사하지 않는다. 추가로 필요한 값은 키워드 인자로 넘긴다. 내부 이벤트는 딕셔너리로 유지하고 파일 출력 때 한 번 JSON으로 직렬화한다.

## 기록 구조와 실행 경계

한 줄은 JSON 객체 한 개다. 긴 문자열과 traceback의 줄바꿈도 JSON 문자열 안에 보존한다. 빈 구분선이나 여러 줄로 펼친 JSON을 파일 사이에 끼워 넣지 않는다.

| 공통 필드 | 의미 |
| --- | --- |
| `run_id` | 실행 범위에서 자동 부여한 8자리 16진수 ID. 범위 밖 이벤트는 `null` |
| `timestamp` | 초 단위 한국 시각. 예: `2026-12-24T12:20:11+09:00` |
| `level` | INFO·WARNING·ERROR 등 |
| `module` | 이벤트가 발생한 모듈 로거 |
| `event` | 처리 단계·상태를 식별하는 이름 |

저장 순서는 `run_id` → `timestamp` → `module` → `event` → `level` → `stage` → 문서·블록·청크 ID → 타입·블록 내 순번·검색 순위 → 상세값이다. 없는 선택 필드는 생략한다. 긴 질문·답변·컨텍스트·출처와 traceback은 뒤에 배치한다.

`level`은 심각도다. 정상 시작·검색·완료는 `INFO`, 처리 가능한 주의 사항은 `WARNING`, 실패는 `ERROR`로 기록한다. 정상 실행에서는 `INFO`가 대부분이다. `exc_info=True`이면 `exception`에 traceback을 보존한다. 콘솔에는 경고·오류의 이벤트와 이유를 짧게 보여준다.

`log_run()`은 UUID의 앞 8자리로 만든 짧은 실행 ID를 `ContextVar`에 보관하고 종료 시 이전 문맥을 복원한다. 같은 실행의 LCEL 작업 스레드도 ID를 공유한다. 별도로 만든 작업 스레드에 문맥이 자동 전달되는 것은 아니다. 에이전트 실행은 `thread_id`를 함께 기록한다. 짧은 ID는 로그 조회용이며 전역적으로 유일한 영구 식별자는 아니다.

파일은 이어쓰기 모드로 열므로 기존 행을 변경하지 않는다. 이전의 긴 실행 ID와 초 미만 정밀도도 보존한다. `read_logs()`는 기존 UTC 시각을 한국 시각으로 변환해 보여 준다.

```text
{event_prefix}_started
  하위 처리 이벤트
{event_prefix}_completed / _failed / _interrupted
```

종료 이벤트에는 `elapsed_seconds`가 있다. 일반 예외는 이유·traceback을 기록하고 다시 전달하며 `KeyboardInterrupt`는 중단으로 기록하고 다시 전달한다.

정상 완료 이벤트에는 같은 범위에서 기록한 `token_usage`의 `input_tokens`, `output_tokens`, `total_tokens` 합계와 `token_usage_complete`를 추가한다. 사용량 목록은 `ContextVar`로 실행마다 분리하며 LCEL 작업 스레드에서도 공유한다. 중첩 실행은 별도로 집계하고 종료 시 바깥 문맥을 복원한다. 기록된 응답 중 사용량이 누락되면 확인된 값만 합산하고 `token_usage_complete=False`로 표시한다. 모두 누락되면 합계는 `null`, 사용량 이벤트 자체가 없으면 0이다. 이 표시는 SDK 내부 재시도 등 관측하지 못한 요청의 청구 내역까지 보장하지 않는다.

RAG는 `run_rag()`를 이 범위로 감싸 `rag_run_*` 이벤트를 기록한다. 질문은 시작 및 최종 실패에, 답변은 `rag_answer`에 기록하므로 하위 이벤트에서 반복하지 않는다. 초기화 이벤트와 현재 데이터 파이프라인의 이벤트는 실행 ID가 없으며, 문서·단계 식별정보와 바이트 위치로 조사할 수 있다.

## 조회 예제

실행 선택부터 검색 결과·컨텍스트·답변·오류·청크 원문 확인까지의 사용 절차는 [로그 조회·분석 가이드](../../docs/guides/logging_guide.md)에 정리한다.

프로젝트 루트에서 기존 로그를 읽는다. 조회는 모델을 호출하지 않는다.

```python
from src.common.logging_utils import read_logs

path = "artifacts/logs/rag.jsonl"
logs = read_logs(path)
runs = logs.loc[logs["event"].eq("rag_run_started")]
print(runs.reindex(columns=["run_id", "timestamp", "question"]))
```

확인할 ID를 선택해 검색 순위와 오류를 조사한다.

```python
run_id = runs.iloc[-1]["run_id"]
run = read_logs(path, run_id=run_id)
hits = run.loc[run["event"].eq("retrieval_hit")]
print(hits.reindex(columns=["rank", "distance", "document_id", "block_id", "chunk_id"]))
print(run.reindex(columns=["event", "stage", "reason", "elapsed_seconds"]))
```

`runs`가 비어 있으면 실행 ID 도입 후 기록된 질문이 없는 상태다. 로그 파일이 없거나 해당 ID가 없으면 `read_logs()`는 빈 DataFrame을 반환한다. 조회할 때는 빈 결과를 먼저 확인한다. 실행 ID가 없는 이전 행도 필터 없이 읽을 수 있다. 손상된 JSONL 행은 자동으로 건너뛰지 않고 파싱 예외를 전달한다.

노트북은 실행 전 파일 크기를 저장해 `offset` 이후의 이번 실행 로그를 읽거나, 저장된 ID를 선택한다. `offset`은 문자 수가 아닌 바이트 위치이며 완전한 JSON 행 경계에서 지정한다. 로그 파일은 `artifacts/` 아래에 두고 Git으로 추적하지 않는다.

## 평가 실행에서의 재사용

`capture_events(logger_name="src")`는 with 블록 안의 이벤트 사본 목록을 반환한다. 기존 파일 핸들러를 유지하며 LCEL 스레드 로그도 포함한다. 종료·예외 시 임시 핸들러와 로그 수준을 복원한다. `summarize_token_usage(usages)`는 확인된 API 사용량을 합산하고 누락 여부를 반환한다. 평가 모듈이 질문별 실행·채점 결과를 저장할 때 사용한다.
