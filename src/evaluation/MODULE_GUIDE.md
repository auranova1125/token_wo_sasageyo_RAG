# evaluation 모듈 가이드

**답변 자동 평가는 LLM-as-a-Judge로 구현되어 있다.** [평가 노트북](../../notebooks/baseline/evaluation.ipynb)의 **자동 답변 평가**에서 실행한다. [answer.py](answer.py)의 `evaluate_answers()`가 저장된 답변을 채점하고, [prompts.py](prompts.py)의 지시문과 [답변 평가 기준](../../evaluation/rubrics.md)을 함께 사용한다. 현재 답변 생성과 채점 모델은 모두 `gpt-6-luna`다.

## 노트북 사용법

프로젝트 루트 또는 `notebooks/baseline/`에서 [evaluation.ipynb](../../notebooks/baseline/evaluation.ipynb)를 연다. 아래 표에서 **실험**은 질문을 RAG에 보내 저장한 결과이고, **평가**는 그 결과를 채점한 기록이다. 한 실험에 검색·사람·자동 평가를 여러 번 저장할 수 있다.

| 하려는 작업 | 노트북에서 설정할 값 | API 호출 |
| --- | --- | --- |
| 질문과 정답 확인 | 기본값으로 실행하고 `selected_question_id`에 확인할 ID 지정 | 없음 |
| 새 인덱스 준비 | DB가 없거나 파싱 결과가 바뀌었을 때만 `PREPARE_INDEX = True` | 문서 임베딩 |
| 새 실험 실행 | `RUN_EXPERIMENT = True` | 질문 임베딩·답변 생성 |
| 기존 실험 열기 | `RUN_EXPERIMENT = False`, `existing_experiment_directory`에 실험 경로 지정 | 없음 |
| 검색·컨텍스트 채점 | `RUN_RETRIEVAL_EVALUATION = True` | 없음 |
| 사람 답변 평가 저장 | `human_reviews` 작성 후 `reviewer`와 `SAVE_HUMAN_REVIEWS = True` 설정 | 없음 |
| LLM-as-a-Judge 실행 | `RUN_AUTOMATIC_EVALUATION = True`, `automatic_question_ids` 지정 | 채점 모델 |
| 기존 채점 결과 열기 | 해당 실행 플래그를 `False`로 두고 평가 디렉터리 지정 | 없음 |

기본 실행은 질문·기대 답변을 검토하고 실험 목록을 읽는다. API를 사용하는 단계는 프로젝트 루트의 `.env` 또는 실행 환경에서 `OPENAI_API_KEY`를 읽는다. 실행 플래그를 켠 셀을 다시 실행하면 새 결과가 저장된다.

### 1. 실험 실행 또는 선택

1. **실행 환경과 질문 검토**에서 `Q01`~`Q30`의 질문, 태그, 기대 답변 및 근거를 확인한다. 질문 검토에는 `data/parsed/`의 참조 문서가 필요하다.
2. **인덱스 준비**에서 기존 `data/vector_store/`를 사용하려면 `PREPARE_INDEX = False`로 둔다. 새 실험을 시작하면 평가기가 전체 문서 목록과 해시를 DB와 대조한다. 불일치하면 해당 문서를 다시 적재한 뒤 실험을 시작한다.
3. **질문 세트 실행 또는 기존 실험 선택**에서 `RUN_EXPERIMENT = True`로 실행하면 설정에 지정된 질문 전체를 처리한다. `selected_question_id`는 조회용이다. 실행 후 출력되는 실험 경로와 질문별 상태·소요 시간·토큰 수를 확인한다.
4. 기존 결과를 사용할 때는 `RUN_EXPERIMENT = False`로 두고 실험 목록의 `directory` 값을 `existing_experiment_directory`에 지정한다. 예전 합성 실험은 해당 실험의 `questions.json`에서 `S001` 같은 ID를 골라 `selected_question_id`와 채점 대상에 사용한다.

### 2. 검색 결과와 답변 확인

실험을 실행하거나 저장된 실험을 선택하면 노트북에 `answers.md`가 표시된다. 문항별 상태·소요 시간·토큰 수를 확인하고 문항 ID를 펼쳐 기대 답변과 실제 답변, 모델에 전달한 출처를 비교할 수 있다.

**질문별 답변·검색 청크·실제 컨텍스트 확인**에서 기대 답변과 실제 답변을 비교한다. 검색표의 `rank`는 순위이고, `C1` 같은 인용 ID는 답변에 전달한 출처 번호다. `selected_chunk_id`를 입력하면 해당 청크의 원문과 임베딩 입력을 볼 수 있다. `SHOW_CONTEXT = True`이면 모델이 받은 본문과 이미지도 표시한다.

**검색·컨텍스트 채점**에서 `RUN_RETRIEVAL_EVALUATION = True`로 실행한다. 기본 검색 설정은 `top_k = 5`이며 저장된 순위를 기준으로 k=1·3·5를 평가한다. `retrieval_scores`에서 질문별 점수를 보고, `evidence_scores`에서 선택한 질문의 근거 그룹별 충족 여부를 확인한다.

예를 들어 Q25에서 두 문서 중 하나만 검색되면 `hit_at_k`는 참이고 `evidence_coverage_at_k`는 0.5다. `missing_retrieval_groups`에는 빠진 문서의 근거가 표시된다. 검색에 성공했는데 `context_covered`가 거짓이면 실제 전달 내용을 확인한다.

### 3. LLM-as-a-Judge로 답변 채점

**자동 답변 평가**에서 실험을 선택한 뒤 아래 값을 설정해 실행한다. 사람 평가보다 먼저 실행해도 된다.

```python
RUN_AUTOMATIC_EVALUATION = True
automatic_question_ids = ["Q01", "Q05", "Q09"]  # None이면 실험의 모든 질문
```

채점 모델은 `configs/evaluation.yaml`의 `judge_model`에서 선택한다. 완료된 답변마다 질문·기대 답변·허용 응답 행동·정답 원본·실제 컨텍스트·생성 답변을 한 번에 보내 다섯 항목을 채점한다. 이미지 정답과 실제로 전달한 이미지는 구분해 첨부한다. 답변 생성에 실패한 질문은 `skipped`로 기록한다.

출력 표에서 `score`와 `reason`을 함께 읽고 `evidence`와 `issues`로 판단 근거와 오류 유형을 확인한다. `automatic_cases`에는 문항별 실행 상태·오류·소요 시간·채점 토큰 수가 있다. `automatic_evaluation_directory`가 이번 채점 결과의 경로다.

자동 평가 셀은 선택한 문항의 `automatic.md`를 바로 표시한다. 요약 표에서 기대 행동과 관찰 행동, 다섯 항목의 점수를 비교하고 문항 ID를 펼쳐 실제 답변과 항목별 판정 이유를 확인한다.

**이미 저장한 점수만 확인할 때**는 `RUN_AUTOMATIC_EVALUATION = False`로 두고 실험의 평가 목록에서 `kind`가 `automatic`인 행의 `directory`를 `automatic_evaluation_directory`에 넣는다. 검색 평가도 같은 방식으로 `retrieval_evaluation_directory`를 지정한다.

### 4. 사람 평가와 자동 판정 비교

1. **사람 답변 평가**에서 `human_question_ids`를 자동 채점과 같은 질문으로 지정한다. `None`이면 완료된 답변 전체를 검토한다. 실제 답변·정답 원본·실제 전달 컨텍스트를 확인한다.
2. `human_reviews`에서 질문별 다섯 행에 `score`와 `reason`을 입력한다. `observed_behavior`는 같은 질문의 모든 행에 같은 값(`answer`, `abstain`, `clarify`, `other`)을 쓴다. 판단할 자료가 없으면 점수를 `None`으로 두고 이유를 적는다. `evidence`와 `issues`는 목록으로 입력한다.
3. 저장 셀에 `reviewer`를 입력하고 `SAVE_HUMAN_REVIEWS = True`로 실행한다. 기존 사람 평가를 열 때는 `False`로 두고 `human_evaluation_directory`를 지정한다.
4. **판정 대조와 실험 비교**에서 같은 실험의 사람·자동 평가 경로가 모두 지정되면 `review_comparison`이 표시된다. `score_difference`는 자동 점수에서 사람 점수를 뺀 값이다. 차이가 난 행에서 두 판정 이유를 비교한다.

다른 실험까지 비교할 때는 `other_retrieval_evaluations` 또는 `other_answer_evaluations`에 `(실험 ID, 평가 폴더명)` 쌍을 추가한다. 같은 질문·원본 스냅샷으로 실행한 결과끼리 비교하며 답변 점수는 공통으로 채점된 질문만 집계한다.

## 위치와 책임

| 위치 | 역할 |
| --- | --- |
| `src/evaluation/config.py` | 평가 경로·채점 모델을 읽어 `EvaluationConfig` 반환 |
| `schemas.py` | 질문·근거와 사람/자동 답변 평가 형식 |
| `dataset.py` | 질문 규격과 원본 블록·구절·메타데이터 검증 |
| `pipeline.py` | 실험 실행과 검색 채점의 큰 단계 연결 |
| `execution.py` | DB 사전 확인, 기존 RAG 실행, 질문별 중간값·오류 수집 |
| `results.py` | 실험 생성, 스냅샷·실행·채점 결과 저장과 읽기 |
| `retrieval.py` | 원문 구절 기준 검색 지표와 실제 컨텍스트 근거 포함 검사 |
| `answer.py` | 사람 평가 입력표·저장, 저장 답변의 명시적 API 채점 |
| `prompts.py` | 자동 채점 지시문과 프롬프트 버전, 공통 기준 읽기 |
| `analysis.py` | 사례 조회, 실험 비교, 사람·자동 판정 대조 |
| `evaluation/questions.json` | 평가기가 읽는 질문·기대 답변·정답 근거 |
| `evaluation/questions.md` | 문항별 질문·기대 답변·근거를 읽는 문서 |
| `evaluation/rubrics.md` | 사람과 모델이 함께 사용하는 답변 기준 |
| `artifacts/experiments/` | Git에서 제외하는 실제 실행·채점 결과 |

모듈별 config를 유지한다. RAG 설정은 `src.rag.config`로 읽으며 검색·생성 구현을 평가 모듈에 복제하지 않는다. 공통 로깅·이벤트 수집·사용량 집계는 `src.common.logging_utils`를 사용한다.

## 설정

`configs/evaluation.yaml`은 프로젝트 루트의 configs 바로 아래에 둔다.

| 필드 | 역할 |
| --- | --- |
| questions_path | 평가 질문 JSON |
| documents_directory | 평가 대상 파싱 JSON 전체 폴더 |
| rag_config_path | 평가 대상 RAG YAML |
| output_directory | 실험별 결과 상위 폴더 |
| judge_model | 자동 채점 모델. 기본 gpt-6-luna |

기본 평가 질문은 `evaluation/questions.json`의 Q01~Q30이다. `data/parsed/`의 전체 문서를 `configs/data_pipeline.yaml`로 적재하고, `configs/rag.yaml`의 `data/vector_store/`와 `data/images/`를 사용한다.

경로는 프로젝트 기준 상대 경로다. 설정 로더는 DB·API를 열지 않는다. 평가 질문에는 정답과 근거가 포함되며, 질답용 예시 문자열 배열과 별도로 관리한다.

## 실행과 함수 연결

```text
notebooks/baseline/evaluation.ipynb
  ├ load_config() → load_questions()                 질문·정답 근거 검토
  ├ run_experiment(config)                           기존 RAG 실행·기록
  ├ evaluate_experiment(experiment_directory)         저장 검색·컨텍스트 채점
  ├ create_human_reviews() → save_human_reviews()     사람 답변 평가
  ├ evaluate_answers()                               저장 답변의 API 채점
  └ inspect_case() / compare_*()                     사례·실험·판정 대조
```

`run_experiment()` 내부는 다음 순서다.

```text
load_questions() → load_rag_config() → load_corpus()
  → inspect_index() → create_experiment() → run_cases()
  → 실행 상태·성공/실패 수 저장 → 실험 경로 반환
```

DB는 미리 적재되어 있어야 한다. `inspect_index()`는 기존 RAG의 컬렉션 검증을 사용하고 문서 목록·canonical JSON 해시를 비교한다. 예전 규격으로 적재한 DB나 다른 문서가 섞인 DB로 잘못 평가하지 않도록 불일치는 재적재를 안내한다. 준비 단계에서 기존 DB를 변경하지 않는다.

`run_cases()`는 `open_rag_chain(..., capture=...)`를 한 번 열고 `run_rag()`에 질문 원문만 전달한다. 기대 답변·정답 근거는 생성 모델에 주지 않는다. 질문 사이에 상태·대화 이력을 공유하지 않고 중간값 수집 객체를 매번 비운다. 검색·컨텍스트·답변은 완료한 단계까지만 수집한다.

## 주요 입출력 계약

| 함수 | 반환·부작용 |
| --- | --- |
| `load_questions(path, *, documents_directory)` | 질문 한 건이 한 행인 DataFrame. 참조 문서·블록·원문 구절·메타데이터 값도 검증 |
| `run_experiment(config, *, progress=None)` | 새 실험 디렉터리 Path. DB를 읽고 질문별 임베딩·생성 API 사용 |
| `evaluate_experiment(directory, *, ks=None)` | 새 검색 평가 디렉터리 Path. API·DB 재호출 없음 |
| `create_human_reviews(directory, *, question_ids=None)` | 완료 답변의 질문×5항목 DataFrame. 빈 score·reason은 미검토 |
| `save_human_reviews(directory, reviews, *, reviewer)` | 검토한 질문을 검증해 새 사람 평가 디렉터리에 저장하고 Path 반환 |
| `evaluate_answers(directory, *, model=None, question_ids=None, progress=None)` | 명시적 모델 채점 후 새 자동 평가 디렉터리 Path. RAG 재실행 없음 |
| `load_answers(directory)` | 실패·중단을 포함한 질문별 실행 DataFrame |
| `inspect_case(directory, question_id)` | question·gold_evidence·run dict. 당시 원본과 실행을 함께 조회 |
| `load_answer_scores(evaluation_directory)` | 질문×평가 항목의 점수·이유·근거·오류 DataFrame |
| `list_experiments(output_directory)` / `list_evaluations(directory)` | 기존 결과 목록 DataFrame. 최신 결과를 임의로 선택하지 않음 |
| `compare_retrieval(evaluation_directories)` | 같은 데이터의 k별 지표 평균·유효 표본·실행 실패 수 |
| `compare_reviews(human_directory, automatic_directory)` | 같은 실험 답변의 사람·자동 점수 차이·판정 이유·미적용 일치 여부 |
| `compare_answer_experiments(evaluation_directories)` | 공통으로 채점한 질문의 항목별 평균·표본 수 |

선택한 질문 ID가 없으면 오류로 알린다. 사람 평가는 각 질문의 다섯 항목·동일 observed_behavior·이유를 검증한다. 전부 비어 있는 질문은 미검토로 남기며, 일부 항목만 채운 질문은 완료 평가로 저장하지 않는다. null 점수에도 판단 불가 이유가 필요하다.

## 결과 저장과 재현

```text
artifacts/experiments/{실험 ID}/
  manifest.json                 실행 조건·생성 프롬프트·내용 식별값·상태
  questions.json                당시 질문·기대 답변·정답 근거
  answers/answers.md            문항별 답변·출처·실행 상태
  documents/{document_id}.json  당시 파싱 JSON
  images/{document_id}/         존재하는 원본 이미지 사본
  answers/answers.json          질문별 검색·실제 컨텍스트·답변·이벤트·사용량
  evaluations/
    retrieval_{ID}/             manifest.json, cases.json, groups.json
    human_{ID}/                 manifest.json, cases.json
    automatic_{ID}/             manifest.json, cases.json, automatic.md
```

두 Markdown 보고서는 문항별 결과를 저장할 때마다 갱신한다. 중간에 멈추면 처리한 문항의 결과와 남은 문항의 미실행 상태를 파일에서 확인할 수 있다.

실험·재채점마다 고유 폴더를 만들고 이전 결과를 덮어쓰지 않는다. 질문 ID를 파일명으로 사용하지 않는다. 질문별 결과는 실행 직후 저장한다. 문서·질문·이미지 스냅샷이 바뀌면 재채점을 거부한다.

answers.json의 주요 필드는 question_id·question·run_id·status·elapsed_seconds·input_tokens·output_tokens·total_tokens·token_usage_complete·retrieved_chunks·context·answer·error·events다. 검색 행은 원래 rank·distance·chunk_id·document_id·block_id·content·embedding_text를 유지하며 두 문자열의 글자 수도 저장한다. 원본 검색 단위와 모델 입력 단위를 구분해 볼 수 있다.

context는 실제 RagContext.content와 sources다. 이미지 입력 바이트도 포함해 당시 입력을 보존한다. 노트북에서는 Base64 문자열 대신 이미지를 표시한다. 결과에는 원문과 실제 이미지가 있으므로 비공개 데이터 관리 기준을 따른다.

새 실험의 ID에 포함된 날짜·시각과 `manifest.json`의 `created_at`은 한국 시각을 사용한다. 실험 목록은 기존 UTC 기록도 한국 시각으로 변환해 생성 순서대로 표시한다.

실험 ID는 여러 질문을 묶는 폴더 식별자이고 run_id는 기존 RAG가 만드는 질문별 8자리 식별자다. 실험 조건에는 당시 설정과 생성 프롬프트를, 자동 채점에는 채점 모델·프롬프트 버전·기준·지시문을 보관한다. API 키·환경변수는 저장하지 않는다.

## 검색과 답변 평가

질문의 evidence_groups는 모두 필요하며 각 alternatives에서는 하나를 온전히 충족하면 된다. 청크 ID를 정답으로 고정하지 않는다. 검색 지표는 Hit@k·MRR@k·필수 근거 커버리지이며 메타데이터 문서 확보와 실제 컨텍스트 전달을 구분한다. 상세 정의는 [METRICS_GUIDE.md](../../evaluation/METRICS_GUIDE.md)를 참고한다.

### 답변 평가 항목 구분

사람과 자동 채점 모델은 [답변 평가 기준](../../evaluation/rubrics.md)에 따라 각 항목에 0·1·2점 또는 `null`을 기록한다. 항목별 판정 이유, 근거 구절이나 인용 ID, 오류 유형을 함께 남긴다.

| 항목 | 확인할 내용 | 비교 대상 |
| --- | --- | --- |
| 정확성 `accuracy` | 답변에 적은 사실·수치·조건이 맞는가? | 기대 답변과 정답 원본 |
| 완전성 `completeness` | 질문에서 요구한 내용을 모두 답했는가? | 질문의 요구사항과 기대 답변 |
| 근거 충실성 `faithfulness` | 답변의 각 주장을 모델에 실제로 전달한 자료에서 확인할 수 있는가? | 전체 입력 컨텍스트 |
| 인용 `citations` | 독자가 답변에 표시된 인용 ID를 따라가면 해당 주장의 근거를 확인할 수 있는가? | 답변에 인용된 출처와 그 내용 |
| 응답 행동 `behavior` | 근거와 질문의 명확성에 맞게 답변·보류·확인 질문 중 적절한 행동을 선택했는가? | 질문의 `expected_behaviors`와 실제 응답 |

**Q23 판정 예시** 한영대학교 학사정보시스템 사업의 제안서 방문 접수는 16시, 입찰 참여는 17시에 마감된다. 아래는 모델에 입찰 마감이 적힌 문서 메타데이터 `[C1]`과 방문 접수 시간이 적힌 본문 `[C2]`가 전달됐다고 가정한 예시다.

| 답변 | 판정할 때 볼 부분 |
| --- | --- |
| 방문 접수는 16시까지입니다. [C2] | 답한 시각과 인용은 정확하다. 입찰 마감이 빠져 완전성이 낮다. |
| 방문 접수는 17시, 입찰 참여는 16시까지입니다. [C2] [C1] | 두 항목을 모두 답했지만 시각을 뒤바꿨다. 근거를 확인할 때는 시각과 해당 절차를 함께 대조한다. |
| 방문 접수는 16시까지입니다. [C1] 입찰 참여는 17시까지입니다. [C1] | 두 시각 모두 전체 컨텍스트에서 확인돼 근거 충실성은 높다. 방문 접수에 입찰 마감 출처를 달아 인용이 부정확하다. |

같은 질문에서 `[C1]`만 전달됐는데 방문 접수도 16시라고 답했다면 시각 자체는 정확하지만, 실제 입력에서 방문 접수의 근거를 확인할 수 없다. 이때는 검색 결과와 최종 컨텍스트를 차례로 비교해 근거가 어느 단계에서 빠졌는지 확인한다.

자동 평가는 저장된 기대 답변·정답 원본·실제 컨텍스트·답변을 사용한다. 실제 전달 이미지와 정답 이미지는 별도 표기로 모델에 전달하며 생성 캡션을 정답으로 대체하지 않는다. 자동 판정이 객관적 정답이라는 보장은 없으므로 소수 사례의 사람 평가와 먼저 대조한다.

## 실패·미적용·로그

- 질문별 실행·자동 채점 실패는 error와 이유를 저장하고 다음 질문을 처리한다. 초기화 실패는 실험/평가 상태에 기록하고 예외를 전달한다.
- KeyboardInterrupt는 현재 질문의 부분 결과를 저장한 뒤 클라이언트를 닫고 중단한다.
- 검색 실행 후 빈 결과는 0점, 검색 실패·미실행·정답 근거 없음은 해당 지표 null이다. 생성 실패여도 앞 단계가 끝났다면 검색은 채점할 수 있다.
- 채점 모델 오류를 0점으로 만들지 않는다. 답변 없는 질문은 자동 채점을 건너뛴다.
- 확인된 토큰만 합산한다. 실패·중단으로 확인하지 못한 사용량은 token_usage_complete=false이며 무응답을 사용량 0으로 단정하지 않는다.
- 기존 로그 파일은 유지한다. 공통 capture_events는 임시 수집 핸들러만 추가·제거하고 LCEL 스레드 이벤트를 포함한다. 노트북 실행 시 evaluation.jsonl·rag.jsonl에 누적한다.
- retrieval_missing·context_missing·execution_error와 답변의 wrong_fact·missing_condition·unsupported_claim 등으로 사례를 조사한다.

## 비교와 현재 검증 범위

질문·원본 스냅샷이 다른 실험은 같은 성능 기준으로 비교하지 않는다. 답변 평균은 공통으로 채점 완료한 질문만 사용한다. null을 평균에서 제외하고 유효 표본 수를 함께 본다. 일부 사례만 사람 평가했을 때 전체 자동 평가 평균과 그대로 비교하지 않는다.

```bash
uv run python -m pytest -q
uv run ruff check src/evaluation notebooks/baseline/evaluation.ipynb tests
```

자동 검증은 `tests/fixtures/evaluation/questions.json`의 합성 질문, 가짜 API 응답과 실제 임시 Chroma DB를 사용한다. 실제 문서의 30문항은 [질문 세트 규격](../../evaluation/DATASET_GUIDE.md)에 따라 검증하고 별도 실험에서 답변 품질을 측정한다.
