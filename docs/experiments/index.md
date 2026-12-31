# RAG와 에이전트 실험 목록

[성능 추이](version_comparison.md) · [종합 노트북](../../notebooks/experiments/version_comparison.ipynb) · [버전과 파일명 규칙](../guides/experiment_naming.md) · [실행 ID 목록](../../evaluation/experiment_versions.yaml)

현재 기본 검색은 **RAG 2.4**이고 대화 모드는 **Agent 1.3 + RAG 2.4**다. 단일 RAG와 에이전트 모두 `data/vector_store_04_split_tables/`를 사용한다. 표의 비교 기준은 변경의 출발점이고, 각 보고서에는 실제 대조군도 기록했다.

## 주요 실험

| 버전 | 비교 기준 | 변경 내용 | 보고서 | 노트북 |
| --- | --- | --- | --- | --- |
| RAG 1.0 | – | 단일 검색 베이스라인 | [보고서](rag-v1_0-baseline.md) | [노트북](../../notebooks/baseline/rag-v1_0-baseline.ipynb) |
| RAG 1.1 | RAG 1.0 | 검색 개수와 본문 청크 크기 | [보고서](rag-v1_1-topk-chunking.md) | [노트북](../../notebooks/experiments/topk_chunk/rag-v1_1-topk-chunking.ipynb) |
| RAG 2.0 | RAG 1.1 | 사업 필터와 멀티쿼리·RRF | [보고서](rag-v2_0-filtered-multi-query.md) | [노트북](../../notebooks/experiments/rag_integration/rag-v2_0-filtered-multi-query.ipynb) |
| Agent 1.0 + RAG 2.0 | RAG 2.0 | 대화 상태와 재검색 | [보고서](agent-v1_0-rag-v2_0-conversational.md) | [노트북](../../notebooks/experiments/agent/agent-v1_0-rag-v2_0-conversational.ipynb) |
| RAG 2.1 | RAG 2.0 | 섹션 벡터와 유형별 리랭킹 | [보고서](rag-v2_1-section-reranking.md) | [노트북](../../notebooks/experiments/rag_integration/rag-v2_1-section-reranking.ipynb) |
| RAG 2.2 | RAG 2.1 | 긴 표 분할과 인용 검수 통합 | [보고서](rag-v2_2-table-citation.md) | [노트북](../../notebooks/experiments/rag_integration/rag-v2_2-table-citation.ipynb) |
| Agent 1.1 + RAG 2.2 | Agent 1.0 + RAG 2.0 | 통합 검색 도구와 상황별 재검색 | [보고서](agent-v1_1-rag-v2_2-guided-retry.md) | [노트북](../../notebooks/experiments/agent/agent-v1_1-rag-v2_2-guided-retry.ipynb) |
| Agent 1.2 + RAG 2.2 | Agent 1.1 + RAG 2.2 | 첫 질문 처리와 대화별 출처 | [보고서](agent-v1_2-rag-v2_2-thread-sources.md) | [노트북](../../notebooks/experiments/agent/agent-v1_2-rag-v2_2-thread-sources.ipynb) |
| Agent 1.3 + RAG 2.3 | Agent 1.2 + RAG 2.2 | 사업명 재확인과 일정 근거 | [보고서](agent-v1_3-rag-v2_3-schedule-evidence.md) | [노트북](../../notebooks/experiments/agent/agent-v1_3-rag-v2_3-schedule-evidence.ipynb) |
| Agent 1.3 + RAG 2.4 | Agent 1.3 + RAG 2.3 | 리랭킹과 일반 표 입력 축소 | [보고서](agent-v1_3-rag-v2_4-compact-inputs.md) | [노트북](../../notebooks/experiments/agent/agent-v1_3-rag-v2_4-compact-inputs.ipynb) |

Agent 1.0은 RAG 2.0에서 분기했다. 단일 RAG는 섹션 검색과 표 분할을 거쳐 RAG 2.2까지 발전했고 Agent 1.1에서 이 검색 도구를 연결했다. 이후 Agent 1.2는 첫 질문과 출처 관리를, Agent 1.3과 RAG 2.3은 일정 판단과 사업명 필터를 함께 개선했다. 마지막 입력 축소 실험은 RAG만 갱신했다.

## 세부 실험

| 실험 이름 | 검증 내용 | 보고서 | 노트북 |
| --- | --- | --- | --- |
| rag-v1_1-topk | 검색 개수 비교 | [보고서](rag-v1_1-topk.md) | [노트북](../../notebooks/experiments/topk_chunk/rag-v1_1-topk.ipynb) |
| rag-v1_1-chunk-eda | 본문 청크 크기 후보 선정 | — | [노트북](../../notebooks/experiments/topk_chunk/rag-v1_1-chunk-eda.ipynb) |
| rag-v1_1-chunk-index | 크기별 벡터 DB 구축 | — | [노트북](../../notebooks/experiments/topk_chunk/rag-v1_1-chunk-index.ipynb) |
| rag-v2_0-metadata-filter | 사업 메타데이터 필터 | — | [노트북](../../notebooks/experiments/metadata_filter/rag-v2_0-metadata-filter.ipynb) |
| rag-v2_0-multi-query-rrf | 멀티쿼리와 RRF | — | [노트북](../../notebooks/experiments/RAG/rag-v2_0-multi-query-rrf.ipynb) |
| rag-v2_1-llm-reranking | LLM 리랭킹 비교 | — | [노트북](../../notebooks/experiments/RAG/rag-v2_1-llm-reranking.ipynb) |
| rag-v2_1-type-aware-rrf | 유형별 후보 보강 | — | [노트북](../../notebooks/experiments/RAG/rag-v2_1-type-aware-rrf.ipynb) |
| rag-v2_1-block-embedding | 블록 메타데이터 가중평균 | — | [노트북](../../notebooks/experiments/block_metadata/rag-v2_1-block-embedding.ipynb) |
| rag-v2_1-section-embedding | 섹션 벡터와 유형별 가산점 | [보고서](rag-v2_1-section-embedding.md) | [노트북](../../notebooks/experiments/block_metadata/rag-v2_1-section-embedding.ipynb) |
| rag-v2_1-context-expansion | 주변 텍스트 자동 확장 | [보고서](rag-v2_1-context-expansion.md) | [노트북](../../notebooks/experiments/rag_integration/rag-v2_1-context-expansion.ipynb) |
| rag-v2_2-split-tables | 긴 일반 표 분할 | [보고서](rag-v2_2-split-tables.md) | [노트북](../../notebooks/experiments/topk_chunk/rag-v2_2-split-tables.ipynb) |
| rag-v2_2-generation-review | 답변 생성과 인용 검수 | [보고서](rag-v2_2-generation-review.md) | [노트북](../../notebooks/experiments/rag_integration/rag-v2_2-generation-review.ipynb) |
| rag-v2_2-citation-review | 인용 검수 재실험 | — | [노트북](../../notebooks/experiments/rag_integration/rag-v2_2-citation-review.ipynb) |

검색 개수와 청크 크기는 RAG 1.1에서 함께 확정했다. 주변 텍스트 자동 확장은 인용 정확도 하락을 확인해 기본 검색에서 제외했다. 에이전트는 근거가 부족할 때 인접 청크를 선택적으로 조회한다.

## 기존 이름 찾기

기존 저장 결과의 식별자와 폴더명은 그대로 사용한다. 예전 노트북 이름과 실험 경로를 찾을 때는 아래 표를 참고한다.

| 기존 보고서 | 기존 노트북 | 새 파일명 공통 부분 |
| --- | --- | --- |
| `rag_baseline_evaluation` | `baseline_evaluation` | `rag-v1_0-baseline` |
| `rag_top_k_evaluation` | `topk_evaluation` | `rag-v1_1-topk` |
| `rag_chunk_size_evaluation` | `chunk_size_evaluation` | `rag-v1_1-topk-chunking` |
| — | `chunk_size_eda` | `rag-v1_1-chunk-eda` |
| — | `chunk_size_index` | `rag-v1_1-chunk-index` |
| `rag_integration_v1` | `integration_v1` | `rag-v2_0-filtered-multi-query` |
| — | `metadata_filter` | `rag-v2_0-metadata-filter` |
| — | `multi_query_rrf` | `rag-v2_0-multi-query-rrf` |
| — | `llm_reranking` | `rag-v2_1-llm-reranking` |
| — | `type_aware_rrf` | `rag-v2_1-type-aware-rrf` |
| — | `block_metadata_embedding` | `rag-v2_1-block-embedding` |
| `rag_multi_field_embedding` | `multi_field_embedding` | `rag-v2_1-section-embedding` |
| `rag_integration_v2` | `integration_v2` | `rag-v2_1-section-reranking` |
| `rag_context_expansion` | `context_expansion` | `rag-v2_1-context-expansion` |
| `rag_table_chunking` | `table_chunking` | `rag-v2_2-split-tables` |
| `rag_generation_review` | `generation_review` | `rag-v2_2-generation-review` |
| — | `citation_review_v2` | `rag-v2_2-citation-review` |
| `rag_integration_final` | `integration_final` | `rag-v2_2-table-citation` |
| `agent_evaluation` | `agent_evaluation` | `agent-v1_0-rag-v2_0-conversational` |
| `agent_v2` | `agent_v2` | `agent-v1_1-rag-v2_2-guided-retry` |
| `agent_v2_planning` | `agent_v2_planning` | `agent-v1_2-rag-v2_2-thread-sources` |
| `agent_v3` | `agent_v3` | `agent-v1_3-rag-v2_3-schedule-evidence` |
| `agent_v4` | `agent_v4` | `agent-v1_3-rag-v2_4-compact-inputs` |
