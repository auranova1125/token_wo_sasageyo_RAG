# evaluation 모듈 가이드

같은 질문·원본으로 RAG 개선 전후를 비교하는 공통 평가 모듈이다. 검색과 답변 평가, RAG 실행과 채점을 분리한다. 베이스라인의 현재 동작에 정답 기준을 맞추지 않는다.

실행 진입점은 `notebooks/evaluation.ipynb`다. 질답용 main.py와 독립적이며 API를 쓰는 인덱스 준비·실험 실행·자동 채점은 각각 명시적으로 켠다. 기본 노트북 실행은 질문·기대 답변을 검토하고 기존 실험 목록을 읽는다.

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
| `evaluation/datasets/` | Git으로 공유할 질문·기대 답변·정답 근거 |
| `evaluation/rubrics/answer.md` | 사람과 모델이 함께 사용하는 답변 기준 |
| `artifacts/evaluation/` | Git에서 제외하는 실제 실행·채점 결과 |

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

합성 질문의 인덱스는 `configs/evaluation_data_pipeline.yaml`로 준비하고 `configs/evaluation_rag.yaml`로 검색한다. 두 설정은 `data/synthetic_examples/vector_store/`를 함께 사용한다.

경로는 프로젝트 기준 상대 경로다. 설정 로더는 DB·API를 열지 않는다. 초기 데이터는 F000·F001 합성 문서와 S001~S010 질문이며 기존 질답 예시 문자열 목록과 혼용하지 않는다.

## 실행과 함수 연결

```text
notebooks/evaluation.ipynb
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
| `load_runs(directory)` | 실패·중단을 포함한 질문별 실행 DataFrame |
| `inspect_case(directory, question_id)` | question·gold_evidence·run dict. 당시 원본과 실행을 함께 조회 |
| `load_answer_scores(evaluation_directory)` | 질문×평가 항목의 점수·이유·근거·오류 DataFrame |
| `list_experiments(output_directory)` / `list_evaluations(directory)` | 기존 결과 목록 DataFrame. 최신 결과를 임의로 선택하지 않음 |
| `compare_retrieval(evaluation_directories)` | 같은 데이터의 k별 지표 평균·유효 표본·실행 실패 수 |
| `compare_reviews(human_directory, automatic_directory)` | 같은 실험 답변의 사람·자동 점수 차이·판정 이유·미적용 일치 여부 |
| `compare_answer_experiments(evaluation_directories)` | 공통으로 채점한 질문의 항목별 평균·표본 수 |

선택한 질문 ID가 없으면 오류로 알린다. 사람 평가는 각 질문의 다섯 항목·동일 observed_behavior·이유를 검증한다. 전부 비어 있는 질문은 미검토로 남기며, 일부 항목만 채운 질문은 완료 평가로 저장하지 않는다. null 점수에도 판단 불가 이유가 필요하다.

## 결과 저장과 재현

```text
artifacts/evaluation/{실험 ID}/
  manifest.json                 실행 조건·생성 프롬프트·내용 식별값·상태
  questions.json                당시 질문·기대 답변·정답 근거
  documents/{document_id}.json  당시 파싱 JSON
  images/{document_id}/         존재하는 원본 이미지 사본
  runs/0001.json                질문별 검색·실제 컨텍스트·답변·이벤트·사용량
  evaluations/
    retrieval_{ID}/             manifest.json, cases.json, groups.json
    human_{ID}/                 manifest.json, cases.json
    automatic_{ID}/             manifest.json, cases.json
```

실험·재채점마다 고유 폴더를 만들고 이전 결과를 덮어쓰지 않는다. 질문 ID를 파일명으로 사용하지 않는다. 질문별 결과는 실행 직후 저장한다. 문서·질문·이미지 스냅샷이 바뀌면 재채점을 거부한다.

runs의 주요 필드는 question_id·question·run_id·status·elapsed_seconds·input_tokens·output_tokens·total_tokens·token_usage_complete·retrieved_chunks·context·answer·error·events다. 검색 행은 원래 rank·distance·chunk_id·document_id·block_id·content·embedding_text를 유지하며 두 문자열의 글자 수도 저장한다. 원본 검색 단위와 모델 입력 단위를 구분해 볼 수 있다.

context는 실제 RagContext.content와 sources다. 이미지 입력 바이트도 포함해 당시 입력을 보존한다. 노트북에서는 Base64 문자열 대신 이미지를 표시한다. 결과에는 원문과 실제 이미지가 있으므로 비공개 데이터 관리 기준을 따른다.

새 실험의 ID에 포함된 날짜·시각과 `manifest.json`의 `created_at`은 한국 시각을 사용한다. 실험 목록은 기존 UTC 기록도 한국 시각으로 변환해 생성 순서대로 표시한다.

실험 ID는 여러 질문을 묶는 폴더 식별자이고 run_id는 기존 RAG가 만드는 질문별 8자리 식별자다. 실험 조건에는 당시 설정과 생성 프롬프트를, 자동 채점에는 채점 모델·프롬프트 버전·기준·지시문을 보관한다. API 키·환경변수는 저장하지 않는다.

## 검색과 답변 평가

질문의 evidence_groups는 모두 필요하며 각 alternatives에서는 하나를 온전히 충족하면 된다. 청크 ID를 정답으로 고정하지 않는다. 검색 지표는 Hit@k·MRR@k·필수 근거 커버리지이며 메타데이터 문서 확보와 실제 컨텍스트 전달을 구분한다. 상세 정의는 [METRICS_GUIDE.md](../../evaluation/METRICS_GUIDE.md)를 참고한다.

답변은 accuracy·completeness·faithfulness·citations·behavior를 0·1·2 또는 null로 평가한다. 이유·관련 구절/인용·오류 유형을 남기며 가중 총점을 임의로 만들지 않는다. 정확성·완전성은 정답 원본, 근거 충실성은 실제 컨텍스트가 기준이다. 같은 의미의 재서술은 허용하고 부정 조건·수치·대상 혼동은 검사한다. 기준은 [answer.md](../../evaluation/rubrics/answer.md)다.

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
uv run ruff check src/evaluation notebooks/evaluation.ipynb tests
```

자동 검증은 가짜 API 응답과 실제 임시 Chroma DB로 수행한다. 실제 모델 답변의 품질 수치는 별도 실험에서 얻는다. 초기 합성 질문 10개는 평가 기능 점검용이며 실제 RFP 전체의 품질을 대표하지 않는다. 원본 이미지가 없는 합성 예시에는 시각 정답 질문을 추가하지 않았으며 이미지 전달·채점 연결은 별도 합성 이미지 테스트로 확인한다.
