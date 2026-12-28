# evaluation 모듈 가이드

고정 질문 세트로 RAG를 실행하고, 검색 결과와 생성 답변을 각각 평가하는 모듈이다.
질문 세트·실행 결과·채점 결과를 구분하여 저장하고, 같은 실행 결과를 다시 채점할 수 있게 한다.
질답용 루트 `main.py`와 분리하고 `notebooks/evaluation.ipynb`를 독립 진입점으로 사용한다.

평가 코드는 `src/evaluation/`, 질문·정답 근거는 `evaluation/datasets/`,
채점 기준은 `evaluation/rubrics/`, 생성 결과는 `artifacts/evaluation/`로 구분한다.
합성 원본 문서는 `data/synthetic_examples/`에 유지한다.

## 현재 제공하는 기능

1. 평가 질문·원본 근거를 검증해 DataFrame으로 읽는다.
2. DB와 평가 원본의 문서 목록·내용 해시를 확인한다.
3. 기존 RAG 체인을 한 번 열어 질문을 독립 실행하고 결과를 즉시 저장한다.
4. 검색 청크·순위·거리·글자 수, 실제 텍스트·이미지 컨텍스트, 답변·오류·시간·토큰·실행 ID를 보관한다.
5. 설정·질문·원본·이미지·생성 프롬프트 사본을 실험별로 보관한다.

실험 실행은 `run_experiment()`에서 명시적으로 호출한다. 기본 노트북의
`RUN_EXPERIMENT = False`에서는 API·DB를 열거나 결과를 생성하지 않는다.
저장 결과의 검색·컨텍스트 채점은 `evaluate_experiment()`로 별도 실행한다. 답변 평가는 별도 단계다.

## 설정

`configs/evaluation.yaml`은 프로젝트 루트의 `configs/` 바로 아래에 둔다.
파일 안의 경로는 프로젝트 기준 상대 경로로 작성한다.

| 필드 | 역할 |
| --- | --- |
| `questions_path` | 평가 질문·기대 답변·정답 근거를 담을 JSON |
| `documents_directory` | 정답 근거를 대조할 문서별 파싱 JSON 폴더 |
| `rag_config_path` | 평가 대상 RAG의 설정 파일 |
| `output_directory` | 실험별 실행·평가 결과를 보관할 상위 폴더 |

설정 로더는 경로의 위치와 형식을 검사한다. 질문 파일의 존재·내용과 RAG 설정은
해당 처리 단계의 로더가 검사한다. 초기 질문 세트는 `evaluation/datasets/synthetic_questions.json`이다.
기존 질답용 `data/synthetic_examples/questions.json`의 문자열 목록과 혼용하지 않는다.

## 함수 연결

```text
notebooks/evaluation.ipynb
  → config.load_config(...)
  → dataset.load_questions(...)                 # 질문 목록·정답 근거 검토
  → pipeline.run_experiment(config)              # 기존 RAG 실행·기록
  → pipeline.evaluate_experiment(experiment_dir) # 저장 결과의 검색·컨텍스트 채점
```

두 진입점은 별도로 호출한다. 채점을 다시 할 때 RAG를 재실행하지 않는다.
사람 평가와 모델을 호출하는 자동 답변 평가는 별도 단계에서 연결한다.
`run_experiment()`에서 RAG를 준비·실행하는 실제 처리는 `execution.py`가 담당하도록 한다.

## 질문 형식과 로딩

`schemas.py`의 `EvaluationQuestion`은 질문 ID·본문·유형 태그·허용 응답 행동·기대 답변·근거 그룹을 정의한다.
블록 근거는 문서·블록 ID와 원문 구절, 메타데이터 근거는 문서 ID와 필드명으로 표현한다.
이미지 근거 형식도 정의하지만 시각적 정답은 원본 이미지 검수가 필요하다.

`validate_questions(data)`는 필수 필드·타입·중복 ID·근거 그룹을 검사한다.
알 수 없는 필드와 자동 형 변환은 허용하지 않는다. `answer`를 허용한 질문은 근거가 필요하다.
`load_questions()`는 참조된 문서를 기존 `data_pipeline.document_input.load_documents()`로 읽고,
블록·원문 구절·메타데이터 값의 존재 여부까지 검사한다. 값 0은 유효하며 `null`은 근거로 사용하지 않는다.
파일·규격·근거 오류는 로그를 남기고 예외로 알린다.

반환 DataFrame은 질문 한 건이 한 행이다. 컬럼은 `EvaluationQuestion`의 필드와 같고
`tags`, `expected_behaviors`, `evidence_groups`는 중첩 목록을 유지한다.
그룹은 모두 필요하고, 그룹 안의 대안은 하나면 된다. 근거 없는 질문의 검색 지표는 0점이 아닌 미적용 대상이다.
상세 필드와 사례 목록은 `evaluation/DATASET_GUIDE.md`에 정리한다.

정답 근거의 원본 검증은 DB 적재를 뜻하지 않는다. 실제 실험 전에 RAG의 DB가 평가 대상 문서와
일치하는지 확인해야 한다. 기대 답변과 정답 근거는 생성 모델에 주지 않고 평가에만 사용한다.

## 후속 모듈

다음 모듈은 담당 단계에서 작성한다. 첫 단계에서는 빈 파일을 미리 만들지 않는다.

| 모듈 | 담당 기능 |
| --- | --- |
| `execution.py` | 기존 RAG 실행, 검색·컨텍스트·답변·실패 정보 수집 |
| `results.py` | 실험 생성, 질문별 저장, 실행·평가 결과 조회 |
| `retrieval.py` | Hit·MRR·필수 근거와 실제 컨텍스트 포함 여부 계산 |
| `answer.py`, `prompts.py` | 답변 채점과 자동 평가 프롬프트 |

실행·채점 결과 형식은 다음 단계에서 구체화한다. 함수별 입출력과 연결은
각 단계의 구현에 맞춰 이 가이드에 반영한다.

## 실행 결과

`run_experiment(config)`는 질문 검증과 인덱스 사전 검사를 마친 뒤 고유 디렉터리를 만들고 그 경로를 반환한다. 원본 폴더와 DB가 다르거나 예전 원본의 해시가 남아 있으면 재적재를 안내한다. 실행 중 문서·DB를 변경하지 않는다.

```text
artifacts/evaluation/{실험 ID}/
  manifest.json       # 실행 조건·프롬프트·데이터 해시·상태
  questions.json      # 당시 질문·기대 답변·정답 근거
  documents/          # 당시 파싱 JSON
  images/             # 존재하는 원본 이미지 사본
  runs/0001.json      # 질문별 검색·컨텍스트·답변·이벤트·사용량
```

실험을 반복해도 이전 결과를 덮어쓰지 않는다. 질문별 실패는 error 행으로 저장하고 다음 질문을 처리한다. 중단에는 현재 질문의 부분 결과와 interrupted 상태를 남긴다. 누락 사용량은 0으로 추정하지 않으며 `token_usage_complete`로 구분한다.

중간값 수집에는 RAG의 선택적 `capture`를 사용한다. 검색·컨텍스트·생성 구현은 기존 모듈을 사용하며 정답 정보는 RAG 입력에 전달하지 않는다. 공통 `capture_events()`는 기존 로그 파일 핸들러를 유지하고 LCEL 스레드 이벤트를 포함해 수집한다.

질문 세트와 평가 기준은 Git으로 공유하고 생성 결과는 artifacts 아래에 보관한다. 노트북 출력은 결과의 유일한 저장 수단으로 사용하지 않는다.

## 검색 채점

`evaluate_experiment(directory, ks=None)`는 당시 질문·원본의 내용 식별값을 확인한 뒤 새 `evaluations/retrieval_.../` 디렉터리에 cases.json·groups.json·평가 조건을 저장한다. 재채점은 이전 결과를 덮어쓰지 않는다. 기본 k는 1·3·실제 검색 개수 중 가능한 값이며 실제 top_k를 넘겨 평가하지 않는다.

메타데이터 문서 확보와 본문 검색 성공, 실제 컨텍스트 포함을 구분한다. 근거 구절의 일부 포함과 필수 근거 전체 확보도 별도 지표다. 실패·미적용은 null로 남긴다. 정의와 진단 방법은 `evaluation/METRICS_GUIDE.md`를 참고한다.
