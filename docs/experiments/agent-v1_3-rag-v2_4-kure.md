# Agent 1.3 + RAG 2.4 · KURE 임베딩 비교

실험 D · 비교 기준 Terra 실험 C · 인덱스 `vector_store_06_kure` · [검증 노트북](../../notebooks/experiments/agent/agent-v1_3-rag-v2_4-kure.ipynb)

## 현재 검증 범위

Luna 파싱본 98건을 사용해 KURE 토크나이저의 입력 길이와 표 분할 후 근거 보존을 확인했다. Terra 파싱본, 실험 C의 실행 기록과 GCP L4 실행 결과가 준비되면 아래 절차로 C·D를 비교한다.

한국어 원문과 캡션은 별도의 접두사 없이 입력한다. `nlpai-lab/KURE-v1`의 리비전 `713cb98d202144a8b153da9fe023a4304a7fd097`에서 토크나이저의 최대 입력 길이 8,192와 특수 토큰 2개를 확인했다. 모델의 출력 차원은 1,024다. [모델 사양](https://huggingface.co/nlpai-lab/KURE-v1)

| 블록 유형 | 청크 수 | 토큰 중앙값 | 최대 토큰 |
| --- | ---: | ---: | ---: |
| 본문 | 46,897 | 20 | 351 |
| 일반 표 | 9,583 | 275 | 2,104 |
| 일정표 | 56 | 865 | 4,380 |
| 도식 | 85 | 123 | 940 |
| 이미지 캡션 | 224 | 69.5 | 178 |

전체 56,845개 청크에서 입력 한도 초과는 0건이었다. 일반 표 150개가 분할됐다. 독립 질문과 연속 대화의 표 근거 참조 16건 모두에서 정답 구절을 확인했다. 그중 Q12의 F078-b0198은 정답 구절이 여러 청크에 걸쳐 있어 한 청크만 검색하면 일부 근거가 빠질 수 있다. 실제 검색 순위와 전체 근거 확보 여부를 별도로 확인한다.

## 실행 조건

문서 본문은 500자·중첩 50자, 일반 표는 3,000자를 기준으로 분할한다. 표·일정표·도식은 본문과 섹션 벡터를 1:0.5로 결합한다. KURE 벡터를 정규화하고 코사인 거리로 검색한다. 문서 적재는 CUDA, 질문 임베딩은 CPU를 사용한다.

실험용 경로는 `data/terra/parsed/`, `data/terra/images/`, `evaluation/terra/questions.json`, `evaluation/terra/agent_questions.json`이다. 마지막 파일은 8개 시나리오 21턴을 담는다. #40·#41의 실제 경로에 따라 [적재](../../configs/data_pipeline_kure.yaml), [검색](../../configs/rag_kure.yaml), [평가](../../configs/evaluation_kure.yaml) 설정을 맞춘다.

```bash
uv sync --locked --extra kure
uv run --extra kure python -c 'from huggingface_hub import snapshot_download; from src.common.kure import KURE_MODEL, KURE_REVISION; snapshot_download(KURE_MODEL, revision=KURE_REVISION)'
uv run --extra kure python -m src.evaluation.kure audit
uv run --extra kure python -m src.evaluation.kure build
```

`audit`은 토큰 길이와 원문 구절을 확인한다. `build`는 L4에서 적재 시간과 최대 GPU 메모리, 문서 해시, 청크 수, 모델 리비전을 기록한다. 로컬로 DB 전체를 복사한 다음 아래 단계에서 Terra를 사용한다.

```bash
uv run --extra kure python -m src.evaluation.kure run
uv run --extra kure python -m src.evaluation.kure score
uv run --extra kure python -m src.evaluation.kure compare --reference artifacts/experiments/terra_c/comparison.json
```

`run`은 독립 30문항과 대화 21턴 질답을 저장하고 `score`는 저장한 결과를 채점한다. `compare`는 C의 첫 검색에서 기록한 검색어와 문서 범위, 유형 조건을 고정한다. C는 당시 순위를 복원하고 D는 KURE로 재검색한 후보를 Terra로 리랭킹한다. 이 세 명령은 각각 필요한 자료를 OpenAI API에 전송하며 사용료가 발생한다.

결과는 `artifacts/experiments/kure_d/` 아래에 저장한다. `fixed_search.json`에는 검색어별 순위, RRF, 유형 보강, 리랭킹 후의 근거 순위와 누락 항목이 있다. `comparison.json`은 실제 질답과 채점의 실행 ID를 연결한다. 고정 검색 결과와 에이전트가 직접 선택한 재검색 결과는 구분해서 해석한다.
