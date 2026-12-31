# token_wo_sasageyo_RAG

공공입찰 컨설턴트의 RFP 검토를 지원하는 RAG 프로젝트다. HWP·PDF 문서 100건과 메타데이터에서 관련 내용을 검색하고, 본문·표·일정표·도식·원본 이미지를 근거로 한국어 답변과 출처를 제공한다.

## 전체 흐름과 모듈

```text
문서 파싱·이미지 캡션 생성
  → 파싱 JSON·이미지 준비
  → data_pipeline: 입력 검증 → 청킹 → 임베딩 → Chroma 저장
  → rag: 질문 → 검색 → 컨텍스트 구성 → 답변과 출처
```

데이터 준비와 질의응답은 별도 작업이다. RAG 실행은 기존 DB를 읽으며 청킹·문서 임베딩·DB 갱신을 반복하지 않는다.

| 위치 | 역할 | 상세 문서 |
| --- | --- | --- |
| `src/parsing/` | HWP·PDF를 문서별 JSON·이미지로 추출 | [모듈 설명](src/parsing/MODULE_GUIDE.md), [주요 알고리즘](src/parsing/ALGORITHMS.md) |
| `src/data_pipeline/` | 파싱 JSON을 검색용 청크와 벡터로 저장 | [모듈 가이드](src/data_pipeline/MODULE_GUIDE.md) |
| `src/evaluation/` | 질문 세트 실행·검색 및 답변 평가 | [모듈 가이드](src/evaluation/MODULE_GUIDE.md), [평가 노트북](notebooks/baseline/evaluation.ipynb) |
| `src/rag/` | 검색 도구·컨텍스트 구성·단일 질문 실행 | [모듈 가이드](src/rag/MODULE_GUIDE.md) |
| `src/agent/` | 대화 상태·재검색·되묻기·최종 답변 생성 | [모듈 가이드](src/agent/MODULE_GUIDE.md) |
| `src/common/` | 공유 문서 형식·임베딩 요청·로그 기록과 조회 | [모듈 가이드](src/common/MODULE_GUIDE.md) |
| `configs/` | 데이터 준비·RAG의 실행 설정 | [데이터 준비](configs/data_pipeline.yaml), [RAG](configs/rag.yaml) |
| `notebooks/` | 모듈을 직접 호출하는 독립 실행·분석 진입점 | [데이터 준비](notebooks/baseline/data_pipeline.ipynb), [RAG](notebooks/baseline/rag.ipynb) |
| `docs/` | 실행 가이드, 실험 보고서, 파싱 기록 | [문서 목차](docs/index.md), [데이터 규격](docs/guides/data_layout.md), [RAG 기준](docs/guides/rag_baseline.md) |
| `tests/` | 모의 API와 임시 DB를 사용하는 동작 검증 | 아래 검증 명령 참고 |

파싱과 캡션 생성은 이 두 파이프라인의 선행 작업이다. 모듈 사이의 필드·자료형은 각 `schemas.py`, 처리 의미와 실패 정책은 모듈 가이드와 함수 독스트링을 기준으로 한다.

## 실행 준비

Python 3.12와 [uv](https://docs.astral.sh/uv/getting-started/installation/)를 사용한다. 프로젝트 루트에서 실행한다.

```bash
uv sync --locked
cp .env.example .env
```

`.env`에 `OPENAI_API_KEY`를 설정한다. 적재·질답 CLI와 노트북이 자동으로 읽으며 이미 설정된 환경변수는 유지한다. 저장된 청크 조회에는 API 키가 필요하지 않다.

기본 설정은 실제 원본과 파싱 결과를 사용한다. 합성 예시 자료는 `data/synthetic_examples/`에 보관한다. 벡터 DB는 적재 명령으로 생성하거나 별도로 공유받는다. 실제 원본·파싱 데이터는 계속 Git에서 제외한다. 입력·이미지·DB의 위치는 [데이터 경로 규격](docs/guides/data_layout.md)을 따른다.

| 실행 | 준비할 데이터 | 설정 |
| --- | --- | --- |
| 데이터 준비 | `data/parsed/` 아래 문서별 JSON과 생성된 이미지 캡션 | `configs/data_pipeline.yaml` |
| RAG | 해당 파싱 JSON으로 만든 `data/vector_store_04_split_tables/`의 Chroma DB 전체, 참조 이미지 | `configs/rag.yaml` |
| 노트북의 예시 질문 | 기본 질문 또는 `data/questions.json`의 문자열 배열 | 노트북의 `question_index` |

실제 데이터로 처음 적재할 때는 빈 DB 경로를 사용한다. 기존 컬렉션에 남아 있는 다른 문서의 청크도 검색 대상이 된다.

## 파싱 실행

실제 원본과 `data_list.csv`를 데이터 경로 규격에 맞춰 배치한 뒤 실행한다.

```bash
uv run python -m src.parsing --all
# 일부 문서만 처리
uv run python -m src.parsing F024 F050
# 입력·출력 폴더 변경
uv run python -m src.parsing --all --input-dir data/raw/documents --output-dir data/parsed
```

`--all`은 기본 원본 폴더를 재귀 탐색하고 LLM 제목 판별·도식 Mermaid 변환을 적용한다. 설정은 `configs/parsing.yaml`에서 관리하며 CLI는 범위와 경로만 지정한다. 문서 ID 또는 `--all` 중 하나를 반드시 지정해야 한다. 도식·제목 판별과 이미지 캡션 생성 과정에서 OpenAI API를 호출하고 저장된 응답은 재사용한다. 도식 변환에는 matplotlib와 한글 폰트가 필요하다.

목록 100건 중 중복 2건을 합친 98건을 처리한다. JSON은 `data/parsed/{document_id}.json`, 이미지는 `data/images/{document_id}/`에 저장한다. 발주 기관은 한 곳이어도 목록으로 전달하며 중복 문서의 기관명도 함께 보존한다.

CSV에 등록된 파일만 처리하고 미등록 파일은 실패로 기록한다. 문서별 추출·검증 실패는 기록 후 다음 문서로 진행한다. 임시 경로에서 검증한 결과만 반영하며 저장 실패 시 기존 JSON·이미지를 보호한다. 성공한 문서는 기존 결과를 교체한다. 전체 성공은 종료 코드 0, 실패 포함은 1, Ctrl+C는 130이다.

[파싱 노트북](notebooks/baseline/parsing.ipynb)도 같은 파이프라인을 직접 호출하며 기본 예시는 두 문서만 처리한다. 코드의 큰 단계는 `document_parser.py`, 후처리 순서는 `postprocessing/pipeline.py`에서 확인할 수 있다. 파일별 책임과 함수 입출력은 [파싱 모듈 가이드](src/parsing/MODULE_GUIDE.md)에 정리되어 있다. 파싱 중 BMP와 본문 WMF를 PNG로 변환하고 이미지 블록에 검색용 `generated_image_caption`을 생성한다. 본문 WMF가 있는 F083·F099는 Windows에서 파싱한다. 이미지 캡션이 없는 문서는 이후 임베딩 단계에서 오류를 기록하고 문서 전체의 DB 교체를 보류한다.

## 데이터 준비 실행

```bash
uv run --locked python -m src.data_pipeline run
```

`input_path`에 디렉터리를 지정하면 하위 JSON을 재귀적으로 찾아 처리하고 Chroma를 갱신한다. 기본 입력은 `data/parsed`다. 특정 문서만 처리하려면 JSON 파일 경로를 지정할 수도 있다.

같은 문서를 다시 실행하면 그 문서의 청크를 교체하며, 일부 임베딩 실패 시 해당 문서의 교체를 보류한다. 입력에 없는 문서의 저장본은 유지한다. 모든 입력을 먼저 검증하며 파일·규격 오류나 문서 ID 중복이 있으면 임베딩 전에 중단한다. 실제 임베딩 API를 호출하므로 데이터가 바뀌었거나 DB가 필요할 때 실행한다.

[데이터 파이프라인 노트북](notebooks/baseline/data_pipeline.ipynb)에서도 같은 모듈을 직접 실행하고 청크·임베딩·저장 결과를 확인할 수 있다.

저장된 청크 ID의 원문·임베딩 입력·위치·문서 메타데이터·부가 정보는 다음 명령으로 조회한다. 원문·임베딩 입력의 글자 수와 임베딩 토큰 수도 표시하며, 같은 본문은 한 번만 출력한다. 청크 ID는 16자리 16진수다. `configs/data_pipeline.yaml`의 저장 DB를 읽으며 API 호출이나 청크 갱신을 수행하지 않는다.

```bash
uv run --locked python -m src.data_pipeline show-chunk <청크ID>
```

서브커맨드 없이 실행하면 사용법만 표시한다. `show-chunk`에서 ID를 찾지 못하면 안내 후 종료 코드 1로 끝난다.

## RAG 실행

```bash
uv run --locked python main.py
```

질문마다 답변·제공한 근거의 전체 출처·소요 시간을 표시한다. `D1`은 첫 번째 문서의 메타데이터, `C1`은 검색 1위 청크를 가리킨다. 질문마다 대화 이력 없이 독립적으로 처리한다.

대화형 에이전트는 `uv run --locked python main.py --agent`로 실행한다. 같은 대화에서 후속 질문을 이어가거나 `/new`로 새 대화를 시작할 수 있다. 기존 대화는 `--agent --thread-id <ID>`로 다시 연다. 대화방에서 인용한 출처는 S 번호로 표시한다. “S1 다시 보여줘”로 원문을 확인할 수 있다. 검색 순위는 실행 기록에 남는다. [대화형 에이전트 사용법](src/agent/MODULE_GUIDE.md)

CLI는 `PromptSession`으로 한글 편집·커서 이동·입력 이력을 처리한다. Ctrl+C 또는 Ctrl+D로 종료한다. `종료`, `exit`, `quit`도 사용할 수 있다. 질문 처리 실패는 안내 후 다음 질문을 받고, 설정·DB 등 초기화 실패는 종료한다.

[RAG 노트북](notebooks/baseline/rag.ipynb)은 `main.py` 대신 같은 RAG 모듈을 호출한다. 직접 질답 또는 예시 질문을 실행한 뒤 검색 순위·거리·모델 컨텍스트를 확인한다. 준비 셀은 연결을 재사용하고, 재실행 시 기존 연결을 닫는다. 사용을 마치면 연결 정리 셀을 실행한다.

## 로그 확인

| 파일 | 내용 |
| --- | --- |
| `artifacts/logs/rag.jsonl` | 질문별 실행 ID·시각·상태·검색·컨텍스트·답변·오류 |
| `artifacts/logs/data_pipeline.jsonl` | 입력·청킹·임베딩·문서별 저장 및 실패 |
| `artifacts/logs/parsing.jsonl` | 파싱 실행·문서별 성공·실패·캐시·API 토큰 사용량 |

두 파일의 `token_usage` 이벤트에 API 응답의 토큰 사용량을 기록한다. RAG 노트북에서는 질문별 임베딩·답변 생성의 입력·출력·합계를 확인할 수 있다.

상세 이벤트는 JSONL 파일에 기록하고, 터미널에는 경고·오류를 짧게 표시한다. RAG 노트북에서 `run_id`로 CLI 실행도 선택해 살펴볼 수 있다. 로그 조회와 결과 확인 셀은 API를 호출하지 않는다. 기록 시각은 한국 시간(Asia/Seoul, UTC+09:00)이다. 질문 선택부터 검색·컨텍스트·답변·실패 추적까지의 절차는 [로그 조회·분석 가이드](docs/guides/logging_guide.md), 함수와 저장 형식은 [공통 모듈 가이드](src/common/MODULE_GUIDE.md)를 참고한다.

## 개발과 검증

```bash
uv add <package>
uv add --dev <package>
uv remove <package>
uv sync --locked
```

의존성을 변경하면 `pyproject.toml`과 `uv.lock`을 함께 커밋한다.

```bash
uv run --locked python -m pytest -q
uv run --locked ruff check main.py src tests notebooks/baseline/data_pipeline.ipynb notebooks/baseline/rag.ipynb
uv run --locked ruff format --check main.py src tests notebooks/baseline/data_pipeline.ipynb notebooks/baseline/rag.ipynb
```

테스트는 실제 OpenAI API를 호출하지 않는다. 답변 품질 평가는 별도 작업이다.

Jupyter 커널은 다음과 같이 등록한 뒤 노트북에서 선택한다.

```bash
uv run python -m ipykernel install --user --name rfp-rag --display-name "Python (RFP RAG)"
```

노트북의 실행 결과·횟수·환경별 버전 메타데이터는 Git 저장본에서 제거한다. 각 로컬 저장소에서 필터를 설치한다.

```bash
uv tool install nbstripout
nbstripout --install --attributes .gitattributes
git config --local filter.nbstripout.extrakeys metadata.language_info.version
nbstripout --status
```

코드·Markdown·커널 선택 변경은 계속 추적한다. `nbstripout`은 노트북을 추적 제외하는 도구가 아니다.

## 협업

최신 `main`에서 `이슈번호-작업명` 브랜치를 만들고, `유형: 변경 내용` 형식으로 의미 있는 단위를 커밋한다. 변경은 PR과 팀원 리뷰를 거쳐 일반 Merge로 통합한다. API 키·원본 문서·실제 데이터·`artifacts/`는 커밋하지 않는다. `data/` 아래에서는 `synthetic_examples/`의 합성 예시 원본만 예외로 관리하며, 그 안의 `vector_store/`는 제외한다. 상세 규칙과 진행 기록은 팀 Notion에서 관리한다.

- [김대현 협업 일지](https://app.notion.com/p/auranova25/437d31206d348096accfc6b6e3d9e8f4?source=copy_link)
- [권영현 협업 일지](https://app.notion.com/p/43813527a9368118aa1bd3717acbc647?source=copy_link)
- [이채정 협업 일지](https://app.notion.com/p/43739b558df98034aec1ee4a74a832fe)

## RAG 평가

[실험 목록](docs/experiments/index.md)에서 RAG와 에이전트 버전별 변경 내용을 확인할 수 있다. [성능 추이](docs/experiments/version_comparison.md)에는 독립 질문과 연속 대화의 결과를 구분해 기록했다. 새 실험은 [버전과 파일명 규칙](docs/guides/experiment_naming.md)을 따른다.

[평가 노트북](notebooks/baseline/evaluation.ipynb)에서 질문 검토 → 실험 실행·기록 → 평가 → 실험 비교 순서로 진행한다. `configs/evaluation.yaml`은 `evaluation/questions.json`의 [30문항](evaluation/questions.md)과 `data/parsed/`의 실제 문서를 사용한다. `configs/data_pipeline.yaml`로 준비한 `data/vector_store_04_split_tables/`를 `configs/rag.yaml`로 검색한다. 기본 실행은 질문과 원본 근거를 검토하며, 인덱스 준비·실험 실행·평가는 해당 플래그를 켠다.

실험 결과는 `artifacts/experiments/{실험 ID}/answers/`에 저장한다. `RUN_EVALUATION = True`로 실행하면 검색·컨텍스트 지표를 계산하고 LLM-as-a-Judge 방식으로 답변을 평가한다. `evaluations/{평가 ID}/`에 문항별 지표와 판정 이유를 저장한다. 자세한 실행 절차는 [평가 모듈 가이드](src/evaluation/MODULE_GUIDE.md)에서 확인한다.

기본 검색은 **본문 500자 · 중첩 50자 · 일반 표 최대 3,000자 · k=10**에서 메타데이터 필터와 [섹션 벡터·타입 가산점 검색](docs/experiments/rag-v2_1-section-embedding.md)을 사용한다. [Type-aware RRF 2절](notebooks/experiments/RAG/rag-v2_1-type-aware-rrf.ipynb)에 따라 RRF 상위 30개에 질문에 필요한 일정·다이어그램·표 유형별 1위 청크를 중복 없이 추가하고, LLM이 최종 10개를 선택한다. 답변 생성 후 인용별 근거를 검수하고 원문이 확인된 인용만 교체한다. [RAG 2.2 평가](docs/experiments/rag-v2_2-table-citation.md)에서 실행 결과를 확인할 수 있다. 에이전트는 같은 검색을 기반으로 핵심어 검색과 주변 문맥 조회를 선택할 수 있다. [RAG 2.0 평가](docs/experiments/rag-v2_0-filtered-multi-query.md)에서 단일 검색과 비교한 결과를 확인할 수 있다. 비교 결과와 선택 근거는 [베이스라인 평가](docs/experiments/rag-v1_0-baseline.md), [검색 개수 비교](docs/experiments/rag-v1_1-topk.md), [청크 크기 비교](docs/experiments/rag-v1_1-topk-chunking.md)에 정리했다.

## kordoc 파싱 환경

kordoc으로 파싱하는 환경에서는 uv 의존성 외에 Node.js 20 이상·npm·kordoc CLI가 필요하다. 설치 상태를 확인하고 필요한 경우 엔진을 설치한다.

```bash
node --version
npm --version
npm install -g kordoc
kordoc --version
uv run --locked python -c "import kordoc; print('OK')"
```

Node.js는 [공식 설치 안내](https://nodejs.org/en/download)를 참고한다. GCP에서는 개인 사용자 환경에 설치한다. Node.js와 CLI는 uv로 관리하지 않는다.
