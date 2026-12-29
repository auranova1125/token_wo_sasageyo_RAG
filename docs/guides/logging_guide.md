# 실행 로그 조회와 분석

CLI와 노트북은 같은 처리 모듈의 로그를 파일에 누적한다. 질문에 어떤 근거가 검색됐고, 모델에 무엇을 전달했으며, 어느 단계에서 실패했는지 확인하는 방법을 정리한다. 조회 예제는 API를 호출하거나 DB를 갱신하지 않는다.

로그 함수와 저장 형식은 [common 모듈 가이드](../../src/common/MODULE_GUIDE.md), 질의응답 구조는 [rag 가이드](../../src/rag/MODULE_GUIDE.md), 적재 구조는 [data_pipeline 가이드](../../src/data_pipeline/MODULE_GUIDE.md)를 참고한다.

## 파일과 공통 필드

| 파일 | 대상 |
| --- | --- |
| `artifacts/logs/rag.jsonl` | CLI·노트북의 검색·컨텍스트·답변 생성 |
| `artifacts/logs/data_pipeline.jsonl` | 입력 검증·청킹·임베딩·문서별 저장 |
| `artifacts/logs/parsing.jsonl` | 원본 탐색·문서 파싱·검증·저장·캐시·API 사용량 |

파일은 이어쓰기 방식이다. 기존 로그를 지우거나 덮어쓰지 않으며 `artifacts/`는 Git 추적에서 제외한다. JSONL은 한 줄에 JSON 객체 하나를 저장한다. 긴 본문과 traceback의 줄바꿈은 문자열 안에 보존된다.

| 필드 | 읽는 방법 |
| --- | --- |
| `run_id` | RAG 질문 한 건 또는 파싱 실행 한 번의 ID. 현재는 8자리 16진수. 실행 바깥의 초기화·데이터 적재 이벤트는 `null` |
| `timestamp` | 한국 시각(Asia/Seoul). 새 기록은 `2026-12-24T12:20:11+09:00`처럼 초까지 표시 |
| `module`, `event` | 발생 모듈과 처리 단계·상태 |
| `level` | 정상 진행 `INFO`, 주의 `WARNING`, 실패 `ERROR` |
| `document_id`, `block_id`, `chunk_id` | 문제가 생긴 데이터나 검색 근거의 식별자 |
| `reason`, `exception` | 사유와 기록된 경우의 traceback |
| `elapsed_seconds` | 실행 종료 시점의 소요 시간 |

정상 실행에는 `INFO`가 대부분이다. 개별 이미지·청크의 `ERROR`가 있어도 나머지 근거로 답변에 성공할 수 있으므로, 질문 전체의 종료 이벤트도 함께 확인한다. 이전의 긴 실행 ID·소수점 시각 기록도 그대로 읽을 수 있다. 짧은 실행 ID는 영구적인 전역 고유 식별자를 뜻하지 않는다.

## 파싱 실행 확인

`notebooks/baseline/parsing.ipynb`은 실행 직전의 로그 파일 위치부터 읽는다. 이전 실행은 같은 `read_logs()`로 조회한다.

```python
from src.common.logging_utils import read_logs

events = read_logs("artifacts/logs/parsing.jsonl", run_id="실행ID")
failures = events.loc[events["event"] == "parsing_document_failed"]
```

`parsing_summary`에서 성공·실패·중복 건너뜀 수를 확인하고, 실패 행의 `document_id`, `source_path`, `stage`, `reason`을 본다. 단계는 `discovery`, `parsing`, `validation`, `saving`이다. 문서별 실패 뒤에도 전체 순회가 끝나면 `parsing_run_completed`가 있으므로 문서 실패 수를 함께 확인한다. API를 새로 호출한 경우만 `token_usage`로 기록하고 캐시 재사용은 `parsing_llm_cache_hit`로 구분한다.

이미지 변환 결과는 `parsing_image_converted`와 `parsing_image_conversion_failed`, 중복 제거는 `parsing_image_duplicate`, 빈 파일은 `parsing_image_empty`로 확인한다. 캡션 생성은 `parsing_image_caption_completed`의 `result`로 검색용 설명(`caption`)과 의도적인 제외(`empty`)를 구분한다. 실패한 블록은 `parsing_image_caption_failed`에서 찾는다. 병렬 요청의 토큰도 같은 실행 ID로 합산한다.

## 최근 실행 이벤트 확인

프로젝트 루트에서 다음 명령으로 최근 행이나 추가되는 이벤트를 볼 수 있다. 원본 파일은 변경하지 않는다.

```bash
tail -n 20 artifacts/logs/rag.jsonl
tail -f artifacts/logs/rag.jsonl
```

`tail -f`는 Ctrl+C로 종료한다. 긴 컨텍스트가 포함된 행은 아래의 DataFrame 조회나 노트북으로 필요한 필드만 보는 편이 편하다.

## 노트북에서 질문 선택

[notebooks/baseline/rag.ipynb](../../notebooks/baseline/rag.ipynb)의 **저장된 실행 선택** 셀을 사용한다.

1. 실행 환경·로그 경로를 준비한다. 저장 로그 분석만 할 때는 모델 준비·직접 질답·예시 질문 실행 셀을 건너뛸 수 있다.
2. 저장된 실행 선택 셀을 실행해 질문과 실행 ID 목록을 확인한다.
3. 확인할 ID를 `selected_run_id`에 넣고 같은 셀을 다시 실행한다.
4. 답변과 출처·검색 순위와 거리·모델에 전달한 컨텍스트 셀을 확인한다.

이 경로는 CLI로 실행했던 질문도 확인하며 API를 다시 호출하지 않는다. `selected_run_id=None`이면 직전 실행 결과를 유지한다. 실패·중단한 실행에는 답변이 없을 수 있다. 이미지 표시는 로그에 기록된 경로의 현재 파일을 다시 읽는다. 폴더를 옮겼거나 파일을 바꾼 경우 당시 이미지가 그대로 표시된다고 보장하지 않는다.

## python으로 실행 목록과 질문 기록 조회

다음 예제는 프로젝트 루트를 작업 디렉터리로 둔 노트북이나 같은 Python 세션에서 순서대로 실행한다. 터미널에서 Python을 열려면 `uv run --locked python`을 사용한다.

```python
import pandas as pd

from src.common.logging_utils import read_logs

log_path = "artifacts/logs/rag.jsonl"
logs = read_logs(log_path)
starts = logs.reindex(columns=["run_id", "timestamp", "event", "question"])
runs = starts.loc[starts["event"].eq("rag_run_started") & starts["run_id"].notna()]
print(runs.drop(columns="event").tail(10).to_string(index=False))
```

파일이 없거나 기록된 질문이 없으면 빈 목록이다. 확인할 ID를 넣어 조회한다. 과거의 32자리 ID도 동일하게 사용할 수 있다.

```python
run_id = "확인할 실행 ID"
run = read_logs(log_path, run_id=run_id)
print(
    run.reindex(
        columns=["timestamp", "module", "event", "level", "stage", "reason", "elapsed_seconds"]
    ).to_string(index=False)
)
```

`run`이 비어 있으면 ID와 로그 파일 경로를 확인한다. 실행 ID 도입 전 기록은 ID로 묶을 수 없으므로 시각·행 범위와 질문 내용으로 찾는다. 손상된 JSONL 행은 자동으로 건너뛰지 않고 파싱 예외를 알린다.

`read_logs()`는 이전 UTC 기록(`Z`, `+00:00`)도 한국 시각으로 표시한다. 변환은 조회 결과에만 적용한다. 아래 코드는 날짜별 집계에 사용할 시각 열을 만든다.

```python
local_time = pd.to_datetime(run["timestamp"], format="ISO8601", utc=True).dt.tz_convert("Asia/Seoul")
print(local_time)
```

## 검색 결과부터 답변까지 추적

| 순서 | 이벤트 | 확인할 내용 |
| --- | --- | --- |
| 시작 | `rag_run_started` | 실제 입력된 `question` |
| 검색 | `retrieval_started`, `retrieval_hit`, `retrieval_completed` | 검색 조건, 순위·거리·식별자, 반환 건수 |
| 컨텍스트 | `context_built` | `text_blocks`, `sources`, `image_paths`, 근거·이미지 개수 |
| 생성 | `generation_started`, `generation_completed` | 모델·프롬프트 버전, `model_used` |
| 결과 | `rag_answer` | 답변 전문과 제공한 전체 출처 |
| 종료 | `rag_run_completed` | 질문 처리 완료·소요 시간·해당 실행의 토큰 합계 |

검색은 다음처럼 순위와 원본 연결을 먼저 확인한다.

```python
hits = run.loc[run["event"].eq("retrieval_hit")]
print(
    hits.reindex(
        columns=["rank", "distance", "document_id", "block_id", "chunk_id", "type"]
    ).to_string(index=False)
)
```

기준 cosine 거리에서는 `distance = 1 - cosine_similarity`이며 작을수록 가깝다. 값이 작다고 정답 근거임이 보장되지는 않는다. 상위 5개 청크가 어떤 문서와 섹션에서 왔는지 살펴본다. 잘못된 레코드가 제외되면 원래 순위에 빈 번호가 생길 수 있다.

모델에 제공한 텍스트와 답변은 다음처럼 확인한다.

```python
contexts = run.loc[run["event"].eq("context_built")]
if not contexts.empty:
    context = contexts.iloc[-1]
    for block in context.get("text_blocks", []):
        print(block["text"], "\n")
    print("이미지 참조:", context.get("image_paths", []))

answers = run.loc[run["event"].eq("rag_answer")]
if not answers.empty:
    answer = answers.iloc[-1]
    print(answer["answer"])
    print(pd.DataFrame(answer["sources"]).to_string(index=False))
```

`rfp-rag-baseline-v4`부터 문서 메타데이터는 `D1`, `D2`로, 검색 청크는 순위에 맞춰 `C1`, `C2`로 표시한다. 이전 로그의 인용 ID는 같은 실행의 `sources`와 대조한다. `sources`는 모델에 제공한 전체 근거를 담는다.

`model_used=False`는 근거 없음 분기로 API 호출 없이 안내했다는 의미다. `True`는 모델을 거쳐 정상 반환한 경우이며, 실제 요청 횟수나 재시도 횟수 계측값은 아니다. 이미지 Base64와 임베딩 벡터는 로그에 기록하지 않는다.

## 토큰 사용량 확인

`token_usage` 이벤트는 로컬 추정치 대신 API 응답의 사용량을 기록한다. 질문 임베딩과 답변 생성은 같은 `run_id`로 묶이며, [RAG 노트북](../../notebooks/baseline/rag.ipynb)의 **토큰 사용량** 셀에서 선택한 질문의 상세값과 API·모델별 합계를 확인한다. 데이터 적재의 임베딩 사용량은 `data_pipeline.jsonl`에 배치별로 기록한다.

질문 전체의 합계만 보려면 `rag_run_completed`의 `input_tokens`, `output_tokens`, `total_tokens`를 확인한다. 질문 임베딩 12토큰, 생성 입력 100토큰·출력 30토큰이면 완료 이벤트에 입력 112·출력 30·합계 142가 기록된다. `token_usage_complete=True`는 기록된 모든 사용량 응답을 합산했다는 뜻이다. 일부 응답의 사용량이 누락되면 확인된 값만 합산하고 `False`로 표시하며, 모두 누락되면 합계는 `null`이다. 사용량 이벤트가 없는 실행은 0이다. 실패·중단 실행은 개별 사용량 이벤트에서 확인한다.

완료 이벤트는 개별 `token_usage`를 요약한 값이므로 둘을 다시 더하지 않는다. `token_usage_complete`도 SDK 내부 재시도처럼 관측하지 못한 요청의 사용량까지 보장하지 않는다.

CLI와 노트북의 질문 실행 끝에는 `소요 시간: 1.23초 | 사용 토큰: 1,234` 형식으로 표시한다. 일부 응답의 사용량이 누락되면 `(확인된 사용량만)`을 붙이며, 실패·중단·과거 로그 등으로 합계가 없으면 `사용 토큰: 확인 불가`로 표시한다. 현재 질문 이후의 로그만 읽으므로 이전 질문의 합계를 재사용하지 않는다.

| 필드 | 의미 |
| --- | --- |
| `api` | 질문·문서 임베딩 `embeddings`, 답변 생성 `responses` |
| `model` | 사용한 모델. 생성은 응답에 보고된 모델명 |
| `usage_source` | API가 사용량을 제공하면 `api`, 제공하지 않으면 `unavailable` |
| `usage.input_tokens` | 임베딩 입력 또는 답변 생성의 전체 입력 토큰 수. 생성은 시스템 프롬프트·질문·컨텍스트·이미지 입력 등을 포함 |
| `usage.output_tokens` | 답변 생성 출력 토큰 수. 임베딩은 0 |
| `usage.total_tokens` | 입력과 출력의 합계 |
| `usage.input_token_details.cache_read` | 생성 응답에서 제공된 캐시 입력 토큰 수. 입력 합계에 이미 포함 |
| `usage.output_token_details.reasoning` | 생성 응답에서 제공된 추론 토큰 수. 출력 합계에 이미 포함 |
| `input_count` | 임베딩 배치의 입력 문자열 개수. 생성 이벤트에는 없음 |

생성의 토큰 상세값은 LangChain이 정규화한 `usage_metadata`를 그대로 보존한다. 제공되지 않은 상세값은 생략될 수 있다. 추론 토큰은 화면에 보이는 답변 외에도 발생하므로 답변 글자 수로 출력 토큰을 판단하지 않는다. 캐시·추론 토큰은 합계에 다시 더하지 않는다. 관련 정의는 [OpenAI 추론 토큰 안내](https://developers.openai.com/api/docs/guides/reasoning#monitoring-and-managing-token-usage)를 참고한다.

앞에서 읽은 질문 한 건의 `run`으로 사용량을 조회한다.

```python
usage_events = run.loc[run["event"].eq("token_usage")]
if usage_events.empty:
    print("기록된 토큰 사용량이 없습니다.")
else:
    usage_table = pd.concat(
        [
            usage_events.reindex(columns=["api", "model", "usage_source"]).reset_index(drop=True),
            pd.json_normalize(usage_events["usage"].tolist()),
        ],
        axis=1,
    )
    print(usage_table.to_string(index=False))
    known_usage = usage_table.loc[usage_table["usage_source"].eq("api")]
    if not known_usage.empty:
        print(
            known_usage.groupby(["api", "model"], dropna=False)[
                ["input_tokens", "output_tokens", "total_tokens"]
            ].sum(min_count=1)
        )
```

사용량을 얻지 못한 응답은 `usage=null`로 저장하므로 불명확한 값을 0으로 집계하지 않는다. 일부 응답의 사용량이 없으면 합계는 확인된 응답만 포함한다.

API를 호출하지 않은 분기에는 사용량 이벤트도 없다. 사용량 기록 전에 생성한 과거 로그에서는 토큰 수를 복원하지 않는다. 응답 후 벡터·답변 검증에 실패해도 받은 사용량은 남지만, 응답을 받지 못한 요청이나 SDK 내부 재시도까지 모두 포괄하는 청구 내역은 아니다. 금액으로 환산하지 않으며 `show-chunk`의 로컬 토큰 추정치와도 구분한다.

## 실패 원인 찾기

```python
issues = run.reindex(columns=["level", "event", "stage", "document_id", "block_id", "chunk_id", "reason", "exception"])
print(issues.loc[issues["level"].isin(["WARNING", "ERROR"])].to_string(index=False))
```

- `rag_run_failed`: 질문 전체 실패. `question`, `reason`, `exception`에서 입력과 원인을 확인한다.
- `rag_run_interrupted`: KeyboardInterrupt로 중단. 정상 완료와 구분한다.
- `retrieval_failed`: `stage`가 `question`, `embedding`, `search`, `parse_result` 중 어디인지 확인한다.
- `retrieval_chunk_skipped`: 형식이 잘못된 개별 검색 레코드다. 해당 ID와 순위를 확인한다.
- `context_image_failed`: 이미지 경로·파일 존재 여부·지원 형식을 확인한다. 다른 근거로 진행할 수 있다.
- `generation_failed`: API 오류나 빈 응답 등 답변 생성 실패다. 최종 `rag_run_failed`에서 전체 traceback을 확인한다.

시작만 있고 종료 이벤트가 없으면 실행 중이거나 프로세스 강제 종료 등으로 종료 기록이 남지 않은 상태일 수 있다. 로그만으로 원인을 단정하지 않는다. 초기화 실패는 `run_id=null`일 수 있으므로 전체 로그에서도 `ERROR`를 찾아본다.

## 검색된 청크 원문 조회

`retrieval_hit`의 `chunk_id`를 복사해 다음 명령을 실행한다.

```bash
uv run --locked python -m src.data_pipeline show-chunk <청크ID>
```

`configs/data_pipeline.yaml`의 `storage`가 검색에 사용한 RAG DB·컬렉션과 같아야 한다. 조회는 API 키 없이 원문·임베딩 입력·위치·문서 메타데이터·부가 정보를 출력한다. 이미지 청크에서는 원문이 파일명이고 임베딩 입력이 생성 캡션이다. DB를 재적재했다면 과거 로그의 청크 ID가 현재 DB에 없을 수 있다.

청크 ID는 SHA-256의 앞 16자리다. 기존 64자리 ID를 새 형식으로 이관한 DB에서는 앞 16자리로 조회한다. 원래 내용이 교체·삭제된 경우에는 ID를 줄여도 찾을 수 없다. 과거 로그 자체는 변경하지 않는다.

조회 출력에는 공백·줄바꿈을 포함한 원문·임베딩 입력의 글자 수와 저장된 모델 기준 임베딩 토큰 수가 나온다. 두 본문이 같으면 한 번만 표시한다. 긴 표의 토큰 수는 분할 전 본문 기준이다. 요청별 입력 한도는 아래의 구간별 토큰 수로 확인한다.

## 데이터 파이프라인 로그

기본 데이터 적재는 `pipeline_started`부터 `pipeline_completed` 또는 `pipeline_failed`까지를 실행 범위로 본다. `log_run()`으로 감싼 실행은 `read_logs(path, run_id=...)`로 조회할 수 있다. 최근 실행은 다음처럼 읽는다.

```python
data_logs = read_logs("artifacts/logs/data_pipeline.jsonl").reset_index(drop=True)
events = data_logs.reindex(columns=["event"])["event"]
starts = data_logs.index[events.eq("pipeline_started")]
if len(starts):
    latest = data_logs.loc[starts[-1]:]
    ends = latest.index[latest["event"].isin(["pipeline_completed", "pipeline_failed"])]
    if len(ends):
        latest = latest.loc[:ends[0]]
    print(latest.reindex(columns=["event", "stage", "document_id", "chunk_id", "reason", "chunk_count", "failed_chunk_count"]).to_string(index=False))
else:
    print("파이프라인 실행 기록이 없습니다.")
```

`embedding_table_split`은 긴 표의 분할 전 토큰 수(`token_count`)와 구간별 토큰 수(`segment_token_counts`)를 순서대로 기록한다. API 요청이 실패하면 `embedding_failed`의 `segment_index`(0부터 시작), `token_count`, `reason`으로 실패 구간을 확인한다.

`document_load_failed`는 문제가 있는 JSON의 경로를, `embedding_failed`는 실패한 청크와 사유를 기록한다. `storage_document_saved`는 저장 완료, `storage_document_deferred`는 불완전한 임베딩 등으로 교체 보류, `storage_document_restored`는 쓰기 실패 후 기존 저장본 복구다. `pipeline_completed`가 있어도 모든 문서가 저장됐다는 뜻은 아니므로 문서별 저장 이벤트를 확인한다.

[데이터 파이프라인 노트북](../../notebooks/baseline/data_pipeline.ipynb)은 실행 전 파일 크기를 `offset`으로 저장해 이번 실행 이후의 로그만 읽는다. `offset`은 문자 수가 아닌 바이트 위치이며 완전한 행 경계에서 지정한다.

## 로그 백업

기존 로그는 새 형식으로 일괄 수정할 필요가 없다. 별도 사본이 필요하면 실행을 마친 뒤 복사한다.

```bash
cp artifacts/logs/rag.jsonl "artifacts/logs/rag_backup_$(date +%Y%m%d_%H%M%S).jsonl"
```

조회용으로 가공한 표와 원본 JSONL을 구분해 보관한다. 시각·실행 ID·출처·원본 이미지의 당시 파일을 함께 남기면 검색 문제와 답변 해석 문제를 나눠 확인하기 쉽다.
