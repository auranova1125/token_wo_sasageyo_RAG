# 실험 버전과 파일명 규칙

[실험 목록](../experiments/index.md) · [성능 추이](../experiments/version_comparison.md) · [실행 기록](../../evaluation/experiment_versions.yaml)

## 버전 결정

RAG는 문서 검색, 근거 전달, 답변 생성과 인용 검수를 담당한다. 에이전트는 대화 상태, 검색 범위, 추가 도구 호출과 답변 행동을 결정한다. 바뀐 모듈의 버전만 올린다.

| 변경 | 번호 | 프로젝트 사례 |
| --- | --- | --- |
| 기본 실행 흐름이나 역할이 바뀜 | 주 버전을 올리고 부 버전을 0으로 초기화 | 단일 검색에서 필터·멀티쿼리·RRF 통합으로 전환한 RAG 2.0 |
| 같은 흐름에서 기능이나 입력을 개선해 채택 | 부 버전을 1 올림 | 일반 표와 리랭킹 입력을 줄여 RAG 2.3에서 2.4로 변경 |
| 두 모듈을 함께 변경 | 각 모듈에 같은 원칙 적용 | 사업 필터 재시도와 일정 판단을 함께 개선한 Agent 1.3 + RAG 2.3 |
| 새 방법을 시험하거나 조건을 비교 | 기준 버전에 영문 설명을 붙임 | `rag-v2_1-context-expansion` |
| 같은 조건으로 다시 실행하거나 채점 | 버전 유지, 실험 ID 또는 평가 ID 추가 | RAG 2.1 최초 평가와 재채점 |

주·부 버전은 각각 정수다. 2.9 다음은 2.10이다. 비교 실험이 채택되면 다음 버전의 통합 결과를 별도로 기록한다. 채택 여부와 변경 근거는 보고서에 남긴다.

## 파일 이름

- 단일 RAG는 `rag-v주_부-영문이름`을 사용한다. 예시 이름은 `rag-v2_2-table-citation`이다.
- 에이전트는 `agent-v주_부-rag-v주_부-영문이름`을 사용한다. 예시 이름은 `agent-v1_3-rag-v2_4-compact-inputs`다.
- 영문 이름은 변경한 기능을 소문자 두세 단어로 설명하고 하이픈으로 연결한다. 같은 실험의 보고서와 노트북은 확장자 앞까지 동일하게 쓴다.
- 제목과 그래프에는 `Agent 1.3 + RAG 2.4`처럼 점을 쓴다. 첫머리에 비교 기준, DB 이름, 변경 내용을 적는다.
- 프롬프트와 채점 기준은 각 실행의 manifest에 기록된 버전으로 표시한다. 예를 들어 `conversational-rag-v7`은 Agent 1.3에서 사용한 판단 프롬프트다.

## 벡터 DB

`data/vector_store_번호_설명/`을 사용한다. 번호는 두 자리이고 설명은 소문자와 밑줄로 구분한다. 인덱스를 공유할 때는 같은 폴더명으로 압축해 `.zip`을 붙인다.

| 현재 DB | 이전 이름 | 본문·중첩 | 섹션 가중치 | 일반 표 | 청크 수 |
| --- | --- | --- | --- | --- | ---: |
| `vector_store_01_baseline` | `vector_store` | 1,500·150자 | 0 | 블록 단위 | 56,312 |
| `vector_store_02_text500` | `vector_store_500` | 500·50자 | 0 | 블록 단위 | 56,605 |
| `vector_store_03_section` | `vector_store_500_section` | 500·50자 | 0.5 | 블록 단위 | 56,605 |
| `vector_store_04_split_tables` | `vector_store_500_section_table3000` | 500·50자 | 0.5 | 최대 3,000자 | 56,845 |

네 DB는 모두 실제 RFP 98건을 `text-embedding-3-small`로 임베딩한 `rfp_chunks` 컬렉션이다. 원본, 청킹, 임베딩 모델이나 벡터 구성이 바뀌면 새 번호를 쓴다. 생성 모델만 변경하면 기존 DB를 사용한다. 합성 예시 경로는 `data/synthetic_examples/vector_store/`다.

기존 DB를 받은 경우 표의 이전 이름을 현재 이름으로 바꾸고 `configs/rag.yaml`과 `configs/data_pipeline.yaml`의 경로를 맞춘다. 이전 실행 기록의 DB 경로는 [resolve_index_path](../../src/evaluation/results.py)로 읽는다. 예전 압축 파일은 내부 폴더명도 확인한다.

## 새 결과 등록

1. 실험을 실행하고 평가 ID를 확인한다. 같은 답변을 다시 평가하면 평가 ID만 바뀐다.
2. [실험 목록](../experiments/index.md)에 보고서와 노트북을 연결한다. 대표 결과는 [버전 목록](../../evaluation/experiment_versions.yaml)의 `versions`에 등록한다. `independent`와 `dialogue`에는 각각 실험 ID와 평가 ID를 순서대로 쓴다. 추가 재실행은 개별 보고서에 남긴다.
3. [종합 노트북](../../notebooks/experiments/version_comparison.ipynb)에서 평가 세트와 질문 범위, DB, 채점 기준을 확인한다. `write_report=True`로 그래프와 표를 내보내고 종합 보고서에 반영한다. 질문이나 정답 근거가 바뀌면 평가 세트를 나눠 표시한다.
