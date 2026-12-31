# 프로젝트 문서

설치와 실행 명령은 [프로젝트 README](../README.md)에서 확인한다. 모듈별 함수와 입출력은 [파싱](../src/parsing/MODULE_GUIDE.md) · [데이터 준비](../src/data_pipeline/MODULE_GUIDE.md) · [RAG](../src/rag/MODULE_GUIDE.md) · [에이전트](../src/agent/MODULE_GUIDE.md) · [평가](../src/evaluation/MODULE_GUIDE.md) · [공통 기능](../src/common/MODULE_GUIDE.md)에 정리했다.

## 실행 가이드

| 문서 | 확인할 내용 |
| --- | --- |
| [데이터 경로와 파일 규격](guides/data_layout.md) | 원본, 파싱 JSON, 이미지, 벡터 DB의 위치와 공유 범위 |
| [rag 베이스라인 설계](guides/rag_baseline.md) | 검색 설정, 컨텍스트 구성, 답변과 인용 규칙 |
| [대화형 rag 에이전트 알고리즘](guides/conversational_rag_algorithm.md) | 대화 상태 복원, 사업 범위 결정, 검색 도구 호출, 재검색과 답변 분기 |
| [실행 로그 조회와 분석](guides/logging_guide.md) | 실행 ID로 검색 결과, 답변, 토큰 사용량과 실패 원인 추적 |

## 실험 보고서

RAG 실험은 [평가 질문 30개](../evaluation/questions.md)와 [채점 기준](../evaluation/rubrics.md)을 사용한다. 각 보고서에 실험 조건, 결과와 재현 방법을 기록했다.

| 문서 | 확인할 내용 |
| --- | --- |
| [rag 베이스라인 평가](experiments/rag_baseline_evaluation.md) | k=5의 검색·답변 성능과 문항별 실패 사례 |
| [rag 검색 개수 비교 실험](experiments/rag_top_k_evaluation.md) | k=5·10·20의 성능과 토큰 사용량, k=10을 선택한 근거 |
| [rag 텍스트 청크 크기별 DB 구축](../notebooks/experiments/topk_chunk/chunk_size_index.ipynb) | [후보 선정 EDA](../notebooks/experiments/topk_chunk/chunk_size_eda.ipynb)와 1,500·500·150·100·80·50자 조건의 파이프라인 실행 및 검증 |
| [rag 텍스트 청크 크기 비교](experiments/rag_chunk_size_evaluation.md) | [평가 노트북](../notebooks/experiments/topk_chunk/chunk_size_evaluation.ipynb)에서 비교한 여섯 조건과 500자·중첩 50자·k=10 선택 근거 |
| [rag 1차 통합 평가](experiments/rag_integration_v1.md) | [통합 노트북](../notebooks/experiments/rag_integration/integration_v1.ipynb)에서 500자 단일 검색과 필터·멀티쿼리·RRF의 결합 결과 비교 |
| [rag 2차 통합 평가](experiments/rag_integration_v2.md) | [평가 노트북](../notebooks/experiments/rag_integration/integration_v2.ipynb)에서 단독 검색과 통합 성능을 비교하고 유형별 보강·리랭킹의 효과와 토큰 사용량을 분석 |
| [rag 2차 통합 최종 평가](experiments/rag_integration_final.md) | [최종 노트북](../notebooks/experiments/rag_integration/integration_final.ipynb)에서 기본 검색·표 분할·인용 검수를 함께 실행한 결과 확인 |
| [대화형 rag 에이전트 평가](experiments/agent_evaluation.md) | [평가 노트북](../notebooks/experiments/agent/agent_evaluation.ipynb)에서 독립 30문항과 대화 21턴의 재검색, 범위 변경, 응답 행동 분석 |
| [대화형 rag 통합 평가](experiments/agent_v2.md) | [검증 노트북](../notebooks/experiments/agent/agent_v2.ipynb)에서 상황별 재검색, 30개 독립 질문, 21개 대화 턴과 후보 보존 재검증 결과 확인 |
| [agent v2 · 첫 질문 검색과 대화별 출처 관리](experiments/agent_v2_planning.md) | [평가 노트북](../notebooks/experiments/agent/agent_v2_planning.ipynb)에서 RAG V2·Agent V1·Agent V2 비교와 출처 조회 6턴 확인 |
| [agent v3 · 사업명 재확인과 일정 근거 검증](experiments/agent_v3.md) | [평가 노트북](../notebooks/experiments/agent/agent_v3.ipynb)에서 V2·V3 성능, 재검색별 근거, 출처 표시 오류 확인 |
| [agent v4 · 모델 입력 중복 제거](experiments/agent_v4.md) | [평가 노트북](../notebooks/experiments/agent/agent_v4.ipynb)에서 V3·V4 토큰 사용량, 답변 품질, 출처 조회 결과 비교 |
| [hwp 파서 비교 실험](experiments/parser_comparison.md) | olefile과 kordoc의 추출 품질, 처리 시간과 한계 |

## 파싱 기록

| 문서 | 확인할 내용 |
| --- | --- |
| [별지·붙임·별첨의 절 제목 인식 규칙](parsing/attachment_headings.md) | 제목 판별 규칙과 HWP·PDF 14건의 검증 결과 |
| [llm 절 제목 판별 흐름도 설계안](parsing/heading_pipeline_brief.md) | 2026년 12월의 설계안과 규칙 방식 비교 절차 |

현재 파싱 구현은 [주요 알고리즘](../src/parsing/ALGORITHMS.md)에서 확인한다.
