# evaluation 모듈 가이드

[평가 노트북](../../notebooks/baseline/evaluation.ipynb)에서 질문을 RAG에 보내 **실험**을 실행하고, 저장한 답변으로 **평가**를 실행한다. 검색과 컨텍스트는 코드로 계산하고, 답변과 응답 행동은 평가 모델이 판정한다. 평가를 반복해도 RAG를 다시 실행하지 않는다.

## 노트북 사용법

프로젝트 루트 또는 `notebooks/baseline/`에서 노트북을 연다. 기본 실행은 질문·기대 답변·근거를 검토하고 실험 목록을 읽는다. API를 쓰는 단계는 프로젝트 루트의 `.env` 또는 실행 환경에서 `OPENAI_API_KEY`를 읽는다.

| 하려는 작업 | 노트북 설정 | API 호출 |
| --- | --- | --- |
| 질문 확인 | `selected_question_id = "Q01"` | 없음 |
| 새 인덱스 준비 | DB가 없거나 원본이 바뀌었을 때 `PREPARE_INDEX = True` | 문서 임베딩 |
| 새 실험 실행 | `RUN_EXPERIMENT = True` | 질문 임베딩·답변 생성 |
| 기존 실험 열기 | `RUN_EXPERIMENT = False`, `existing_experiment_id` 지정 | 없음 |
| 평가 실행 | `RUN_EVALUATION = True`, `evaluation_question_ids = None` | 완료된 답변마다 평가 모델 호출 |
| 기존 평가 열기 | `RUN_EVALUATION = False`, `existing_evaluation_id` 지정 | 없음 |

1. **질문 세트 실행 또는 기존 실험 선택**에서 전체 질문을 실행한다. `selected_question_id`는 조회용이다. 원본과 DB의 문서 목록·해시가 일치할 때만 실험이 시작된다.
2. **답변 현황**에서 상단 문항 ID를 눌러 기대 답변과 실제 답변, 기대 근거의 검색·전달 여부를 확인한다. 새 실험의 D는 문서 메타데이터, C는 청크 순위다. 이전 실험은 저장된 출처표를 기준으로 읽는다. 메타데이터와 블록 유형, 검색 순위, 섹션·페이지, 미리보기를 출처표에서 확인한다. `selected_chunk_id`로 원문과 임베딩 입력을 비교하고 `SHOW_CONTEXT = True`로 실제 전달한 본문과 이미지를 확인한다.
3. **실험 평가**에서 `evaluation_question_ids`를 `["Q01", "Q05", "Q09"]`처럼 지정하면 해당 문항만 평가한다. `None`이면 전체를 평가한다. 다시 실행하면 같은 실험에 새 평가 ID가 발급된다.
4. **평가 현황**의 주요 사례 링크에서 보류·근거 누락·감점 문항을 찾는다. 판정 이유의 인용 ID를 누르면 답변 보고서의 해당 출처로 이동한다. **문항별 판정 확인**에서 핵심 점수·근거 그룹·k별 검색 순위·판정 이유를 함께 본다. **실험 비교**에서는 `comparison_ids`에 `(실험 ID, 평가 ID)` 쌍을 넣는다.

[베이스라인 분석 노트북](../../notebooks/baseline/rag-v1_0-baseline.ipynb)은 명시한 실험·평가 ID의 기록을 읽는다. 핵심 지표와 태그별 성능, 보류 원인과 문항별 판정 이유를 분석한다.

## 입력과 실행 흐름

`configs/evaluation.yaml`은 `evaluation/questions.json`의 [30문항](../../evaluation/questions.md), `data/parsed/`의 실제 원본, `configs/rag.yaml`을 사용한다. 결과는 `artifacts/experiments/`에 저장한다. 경로는 프로젝트 기준 상대 경로다. 기본 답변·평가 모델은 모두 `gpt-6-luna`다.

| 모듈 | 역할 |
| --- | --- |
| `config.py`, `dataset.py`, `schemas.py` | 설정, 질문, 원본 근거, 평가 응답 형식 검증 |
| `pipeline.py` | 실험과 평가의 진입점 |
| `execution.py` | 인덱스 검사, RAG 호출, 실제 컨텍스트·사용량 기록 |
| `results.py` | 원본 스냅샷 검증, 실험·평가 ID 발급, JSON 저장 |
| `retrieval.py` | 문항별 컨텍스트와 k별 검색 지표 계산 |
| `answer.py`, `prompts.py` | 평가 입력 구성, 모델 호출, 행동 일치 판정, 답변 평가 프롬프트 |
| `reports.py` | 답변과 평가 Markdown 갱신 |
| `analysis.py` | 문항별 결과 조회와 실험 비교 |

```text
run_experiment(config)
  ├ load_questions() → inspect_index() → create_experiment()
  └ run_cases() → answers.json, answers.md

evaluate_experiment(experiment_directory)
  ├ load_snapshot() → evaluate_retrieval()
  ├ create_evaluation() → 검색·컨텍스트 결과 저장
  └ judge_answer() → evaluations.json, evaluations.md
```

| 함수 | 반환값 |
| --- | --- |
| `run_experiment(config, *, progress=None)` | 새 실험 경로 |
| `evaluate_experiment(directory, *, ks=None, model=None, question_ids=None, questions_path=None, progress=None)` | 새 평가 경로 |
| `rebuild_reports(directory)` | 기존 실험·평가 JSON으로 Markdown만 다시 생성하고 파일 경로 목록 반환 |
| `load_answers(directory)` | 실패·중단을 포함한 문항별 실행 DataFrame |
| `load_snapshot(directory)` | 실험 manifest, 질문, 답변, 원본 문서 |
| `list_experiments(output_directory)`, `list_evaluations(directory)` | ID·상태·모델·경로 목록 |
| `inspect_case(directory, question_id)` | 질문·기대 답변·원본 근거·검색 청크·컨텍스트·답변 |
| `load_evaluations(evaluation_directory)` | 문항별 핵심 지표와 응답 행동 |
| `load_answer_scores(evaluation_directory)` | 문항×항목별 점수·판정 이유·근거·오류 |
| `compare_evaluations(evaluation_directories)` | 공통 문항의 핵심 지표별 평균·유효 표본 수 |
| `compare_retrieval(evaluation_directories)` | k별 검색 지표와 유효 표본 수 |

## 저장 구조와 재현

```text
artifacts/experiments/{실험 ID}/
  manifest.json                 설정·생성 프롬프트·원본 해시·실행 상태
  questions.json                당시 질문·기대 답변·정답 근거
  documents/{document_id}.json  파싱 원본
  images/{document_id}/         존재하는 원본 이미지 사본
  answers/
    answers.json                질문별 실행 기록
    answers.md                  답변 현황과 전달한 출처
  evaluations/{평가 ID}/
    manifest.json               대상 문항·모델·프롬프트 버전·평가 기준·상태
    questions.json              수정 정답지를 지정했을 때만 저장하는 평가용 사본
    evaluations.json            문항별 검색·컨텍스트·응답 행동·답변 점수
    evaluations.md              핵심 지표·판정 이유·누락 근거·검색 상세
```

실험 ID는 한국 시각과 8자리 난수, 평가 ID는 8자리 난수다. `run_id`는 문항별 로그를 조회할 때 쓰는 식별자다. JSON과 Markdown은 문항마다 임시 파일을 교체하는 방식으로 갱신한다.

기대 답변이나 정답 근거를 수정했다면 `evaluate_experiment(directory, questions_path="evaluation/questions.json")`으로 저장된 답변을 재채점할 수 있다. 질문 ID와 문구가 모두 동일해야 한다. 수정한 근거는 실험 당시의 원본에서 검사한다. 평가 manifest의 `source_dataset_sha256`은 최초 질문 세트, `dataset_sha256`은 채점에 사용한 정답지를 가리킨다. 평가 비교에는 같은 정답지와 원본을 사용한 결과를 선택한다.

`answers.json`에는 검색 청크·순위·거리·원문과 임베딩 입력, 실제 `context.content`와 `sources`, 답변, 이벤트, 사용량이 있다. 이미지 입력은 Base64로 보존한다. 결과는 원문과 이미지를 포함하므로 비공개 데이터 관리 기준을 따른다. `load_snapshot()`은 질문·문서·이미지 해시와 실행 기록의 질문 ID·원문을 검사한다.

`evaluations.json`은 대상 문항당 한 행이다. `retrieval`에는 k별 지표와 근거 그룹, 최상위 `evidence_groups`에는 실제 컨텍스트에서의 그룹별 충족 여부와 관련 출처 ID가 들어 있다. `judgment`는 응답 행동·판정 이유·답변 항목별 점수와 오류 유형을 기록한다.

## 평가 기준

| 핵심 지표 | 기준 |
| --- | --- |
| 컨텍스트 리콜 | 실제 전달된 필수 근거 그룹의 비율 |
| 컨텍스트 프리시전 | 전달한 출처 중 정답 근거를 포함한 출처의 비율 |
| 필수 근거 전체 확보율 | 필수 근거를 모두 전달한 문항의 비율 |
| 응답 행동 정확도 | 실제 행동이 `expected_behaviors`에 포함되는 문항의 비율 |
| 답변 정확성 | 제시한 사실·수치·대상·조건의 정확성 |
| 답변 완전성 | 요청한 사실과 절차의 충족 여부 |
| 주장 근거 충실성 | 실제 컨텍스트 전체가 답변의 주장을 뒷받침하는지 여부 |
| 인용 정확도 | 연결한 출처가 해당 주장 전체를 뒷받침하는지 여부 |

답변 네 항목은 0·1·2점이다. 미적용 항목은 평균에서 제외한다. 답변이 필요한데 보류하면 행동 불일치, 정확성 미적용, 완전성 0점으로 기록한다. 보고서에서 보류 문항을 근거 없음·일부 확보·전체 확보로 나눠 검색과 모델 판단을 점검한다.

[검색·컨텍스트 지표](../../evaluation/METRICS_GUIDE.md)와 [답변 평가 기준](../../evaluation/rubrics.md)에 계산 방식과 예시가 있다. 평가 모델에는 원본 이미지와 실제 모델 입력 이미지를 별도 표기로 전달한다.

**Q23 판정 예시** 한영대학교 학사정보시스템 사업의 제안서 방문 접수는 16시, 입찰 참여는 17시에 마감된다. 아래는 모델에 입찰 마감이 적힌 문서 메타데이터 `[D1]`과 방문 접수 시간이 적힌 1위 본문 `[C1]`가 전달됐다고 가정한 예시다.

| 답변 | 판정할 때 볼 부분 |
| --- | --- |
| 방문 접수는 16시까지입니다. [C1] | 답한 시각과 인용은 정확하다. 입찰 마감이 빠져 완전성이 낮다. |
| 방문 접수는 17시, 입찰 참여는 16시까지입니다. [C1] [D1] | 두 항목을 모두 답했지만 시각을 뒤바꿨다. 근거를 확인할 때는 시각과 해당 절차를 함께 대조한다. |
| 방문 접수는 16시까지입니다. [D1] 입찰 참여는 17시까지입니다. [D1] | 두 시각 모두 전체 컨텍스트에서 확인돼 근거 충실성은 높다. 방문 접수에 입찰 마감 출처를 달아 인용이 부정확하다. |

같은 질문에서 `[D1]`만 전달됐는데 방문 접수도 16시라고 답했다면 시각 자체는 정확하지만, 실제 입력에서 방문 접수의 근거를 확인할 수 없다. 이때는 검색 결과와 최종 컨텍스트를 차례로 비교해 근거가 어느 단계에서 빠졌는지 확인한다.

## 실패와 비교

- 실험에 실패한 문항도 완료된 검색·컨텍스트 단계는 평가한다. 답변이 없으면 모델 평가를 건너뛴다.
- 평가 모델 오류는 해당 문항에 이유를 남기고 다음 문항으로 진행한다. 검색·컨텍스트 점수는 모델 호출 전에 저장한다.
- 중단되면 현재 문항까지 기록하고 이후 평가 대상은 미실행으로 표시한다. 로그는 `artifacts/logs/evaluation.jsonl`과 `rag.jsonl`에 누적한다.
- 질문·원본 해시가 같은 실험만 비교한다. 평가 버전·모델·유효 표본 수를 함께 확인한다. 검색 성능을 비교할 때는 같은 질문 범위를 선택한다.


## 버전별 실험 비교

[종합 노트북](../../notebooks/experiments/version_comparison.ipynb)은 [실험 목록](../../evaluation/experiment_versions.yaml)에서 대표 실험·평가 ID를 읽고 저장된 결과로 그래프와 표를 만든다. 정답 세트별로 구간을 나누고 출처 조회 6턴을 대화 21턴과 분리한다. [버전과 파일명 규칙](../../docs/guides/experiment_naming.md) · [성능 추이](../../docs/experiments/version_comparison.md)

## 대화형 에이전트 평가

[에이전트 노트북](../../notebooks/experiments/agent/agent-v1_1-rag-v2_2-guided-retry.ipynb)은 독립 질문 30개와 8개 대화 시나리오의 21턴을 읽는다. `run_agent_experiment()`에 대화 질문 파일을 지정하면 시나리오별로 스레드를 공유한다. 기본 실행은 각 문항에 새 스레드를 부여한다. 저장한 `searches`의 방식과 순위는 회차별로 확인한다. `evaluation/agent_questions_v2.json`은 기존 21턴에 출처 조회 시나리오 6턴을 추가한다. 평가에는 내부 답변을 쓰고, `answers.json`의 `display_answer`, `display_sources`, `citation_map`으로 실제 표시를 확인한다. 컨텍스트 리콜은 질문에 누적된 근거를 기준으로 계산한다.
