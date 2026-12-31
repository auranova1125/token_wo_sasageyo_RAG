# token_wo_sasageyo_RAG

공공입찰 컨설턴트가 제안요청서(RFP) 100건(중복 제외 98건)에서 사업 조건을 찾고 원문 출처를 확인할 수 있는 한국어 질의응답 서비스입니다.

**최종 보고서 · 작성 중**<br>
**협업 일지** [김대현 협업 일지](https://app.notion.com/p/auranova25/437d31206d348096accfc6b6e3d9e8f4?source=copy_link) · [권영현 협업 일지](https://app.notion.com/p/43813527a9368118aa1bd3717acbc647?source=copy_link) · [이채정 협업 일지](https://app.notion.com/p/43739b558df98034aec1ee4a74a832fe)

## 질문 예시

> 서민금융 채팅 상담시스템 구축 사업의 예산은 얼마인가요?<br>
> 사업 예산은 2억 3천만 원입니다. [S1]
>
> 그 예산의 10%는 얼마인가요?<br>
> 2억 3천만 원의 10%는 2,300만 원입니다. [S1]

웹 화면에서 인용 번호를 눌러 출처를 확인하거나, 같은 대화에서 “S1 다시 보여줘”라고 물어볼 수 있습니다.

## 주요 모듈

| 모듈 | 역할 |
| --- | --- |
| [parsing](src/parsing/MODULE_GUIDE.md) | HWP·PDF에서 본문, 표, 도식, 이미지를 추출하고 이미지 캡션을 생성합니다. |
| [data_pipeline](src/data_pipeline/MODULE_GUIDE.md) | 문서를 청크로 나누고 임베딩해 Chroma에 저장합니다. |
| [rag](src/rag/MODULE_GUIDE.md) | 질문에 맞는 문서를 골라 근거를 검색하고 단일 질문에 답합니다. |
| [agent](src/agent/MODULE_GUIDE.md) | 대화 이력을 바탕으로 재검색하거나 되묻고, 인용한 출처를 다시 보여줍니다. |
| [evaluation](src/evaluation/MODULE_GUIDE.md) | 질문 세트로 검색 성능과 답변 품질을 평가합니다. |

## 실행 방법

Python 3.12와 uv를 준비하고 프로젝트 루트에서 실행합니다.

```bash
uv sync --locked
```

`.env`에 `OPENAI_API_KEY`를 설정하고, 저장소에 포함되지 않은 파싱 JSON·이미지·Chroma DB를 지정된 경로에 준비합니다. [기본 설정](configs/rag.yaml) · [데이터와 실행 결과 경로](docs/guides/data_layout.md)

```bash
uv run --locked python app.py
```

터미널에서는 `uv run --locked python main.py --agent`로 대화를 이어가거나 `uv run --locked python main.py`로 질문을 독립적으로 처리합니다.

## 주요 결과

Agent 1.3 + RAG 2.4의 평가 결과입니다. 문서 범위를 좁히고 여러 검색어로 후보를 모은 뒤, 재정렬한 상위 10개 청크를 바탕으로 답변합니다.

| 지표 | 독립 질문 30문항 | 연속 대화 21턴 |
| --- | ---: | ---: |
| 첫 검색 Hit@10 | 92.86% | 87.50% |
| 첫 검색 MRR@10 | 0.911 | 0.8125 |
| 컨텍스트 리콜 | 100% | 94.44% |
| 응답 행동 일치 | 30/30 | 21/21 |
| 답변 정확성 | 1.933 | 1.737 |
| 답변 완전성 | 1.933 | 1.789 |
| 근거 충실성 | 1.933 | 1.947 |
| 인용 정확도 | 1.900 | 1.895 |
| 정확성·완전성 모두 만점 | 27/30 | 15/21 |

첫 검색 지표는 독립 질문 28문항과 연속 대화 8턴, 컨텍스트 리콜은 29문항과 18턴을 기준으로 집계했습니다. 답변 평가 점수는 2점 만점으로 독립 질문 30문항과 연속 대화 19턴의 평균입니다.

RAG 2.3과 비교해 독립 질문·연속 대화·출처 조회 총 57건의 질답 토큰이 43.61% 줄었습니다. 연속 대화의 동시 만점은 18건에서 15건으로 줄었습니다.

[평가 보고서](docs/experiments/agent-v1_3-rag-v2_4-compact-inputs.md) · [버전별 성능 추이](docs/experiments/version_comparison.md) · [문서 목차](docs/index.md)
