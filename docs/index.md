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

| 문서 | 확인할 내용 |
| --- | --- |
| [RAG와 에이전트 실험 목록](experiments/index.md) | 버전별 변경 내용, 비교 기준, 노트북, 기존 파일명 |
| [버전별 성능 추이](experiments/version_comparison.md) | 독립 질문과 연속 대화의 검색·답변 지표, 질답 토큰 비교 |
| [실험 버전과 파일명 규칙](guides/experiment_naming.md) | 버전 부여, 인덱스 이름, 실행 기록 등록 방법 |
| [hwp 파서 비교 실험](experiments/parser_comparison.md) | olefile과 kordoc의 추출 품질, 처리 시간과 한계 |

## 파싱 기록

| 문서 | 확인할 내용 |
| --- | --- |
| [별지·붙임·별첨의 절 제목 인식 규칙](parsing/attachment_headings.md) | 제목 판별 규칙과 HWP·PDF 14건의 검증 결과 |
| [llm 절 제목 판별 흐름도 설계안](parsing/heading_pipeline_brief.md) | 2026년 12월의 설계안과 규칙 방식 비교 절차 |

현재 파싱 구현은 [주요 알고리즘](../src/parsing/ALGORITHMS.md)에서 확인한다.
