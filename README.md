# token_wo_sasageyo_RAG
Sprint AI 팀 프로젝트 RAG(Retrieval-Augmented Generation)

## 프로젝트 개요

공공입찰 컨설턴트의 RFP 검토 업무를 지원하는 사내 RAG 시스템을 구축한다. 실제 RFP 문서 100건과 메타데이터를 활용하여 필요한 정보를 검색하고 원본 문서에 근거한 답변과 요약을 제공한다.

## 협업 일지
- [김대현 협업 일지](https://app.notion.com/p/auranova25/437d31206d348096accfc6b6e3d9e8f4?source=copy_link)
- [권영현 협업 일지](https://app.notion.com/p/43813527a9368118aa1bd3717acbc647?source=copy_link)
- [이채정 협업 일지](https://app.notion.com/p/43739b558df98034aec1ee4a74a832fe)

## 개발 환경

- Python 3.12
- 패키지 및 가상환경 관리: uv
- 실행 환경: Local / GCP JupyterHub

## 초기 설정

[uv](https://docs.astral.sh/uv/getting-started/installation/)를 설치한 후 Repository 루트에서 다음 명령어를 실행한다.

```bash
uv sync --locked
cp .env.example .env
```

필요한 환경변수는 `.env` 파일에 설정한다.
데이터 파이프라인과 RAG의 CLI·노트북은 이 파일을 자동으로 읽으며 이미 설정된 환경변수를 우선한다.

## 의존성 관리

```bash
# 패키지 추가
uv add <package>

# 개발용 패키지 추가
uv add --dev <package>

# 패키지 제거
uv remove <package>

# 개발 환경 동기화
uv sync --locked
```

의존성 변경 시 `pyproject.toml`과 `uv.lock`을 함께 커밋한다.

## 코드 실행

데이터 준비는 필요한 시점에 별도 명령으로 실행한다.

```bash
uv run python -m src.data_pipeline
```

데이터 파이프라인은 [확인 노트북](notebooks/data_pipeline.ipynb)에서도 독립적으로 실행할 수 있다.
두 진입점은 `src/data_pipeline`의 같은 설정·실행·로깅 함수를 사용한다.
실행 로그는 `artifacts/logs/data_pipeline.jsonl` 파일에 누적되며 CLI와 노트북에 저장 위치를 표시한다.
로그 파일은 `artifacts/`의 Git 추적 제외 규칙을 따른다.

저장된 DB로 RAG를 실행한다. 데이터 준비는 별도로 실행하며 RAG에서 DB를 갱신하지 않는다.

```bash
uv run python main.py
```

`configs/rag.yaml`로 검색·컨텍스트·모델을 설정하며, 질문마다 답변과 제공한 근거의 출처를 출력한다.
질문 처리 실패 시 안내와 로그를 남기고 다음 질문을 받는다. 초기화 실패 시 종료한다.
`종료`, `exit`, `quit`, Ctrl+C 또는 Ctrl+D로 종료할 수 있다.

[RAG 확인 노트북](notebooks/rag.ipynb)은 `main.py`를 호출하지 않고 같은 RAG 모듈을 직접 사용한다.
파이프라인 준비 후 직접 질답 셀에서 반복해서 질문하거나, 예시 질문을 선택해 실행할 수 있다.
직접 질답은 답변과 출처를 바로 표시하고, 종료 후 분석 셀에서 마지막 질문의 검색 순위·컨텍스트·로그를 확인할 수 있다.
질답·예시 실행 셀에서 API를 호출하며 결과 확인 셀은 API를 다시 호출하지 않는다.
예시 질문은 `data/examples/questions.json`에서 읽고 노트북의 `question_index`로 선택한다.
로그는 두 진입점 모두 `artifacts/logs/rag.jsonl`에 누적한다.
RAG 구현 기준은 [RAG 베이스라인](docs/RAG_BASELINE.md)을 따른다.

## Jupyter Kernel 등록

```bash
uv run python -m ipykernel install \
    --user \
    --name rfp-rag \
    --display-name "Python (RFP RAG)"
```

Notebook 실행 시 `Python (RFP RAG)` 커널을 선택한다.

## Notebook Git 설정

```bash
uv tool install nbstripout
nbstripout --install --attributes .gitattributes
git config --local filter.nbstripout.extrakeys metadata.language_info.version
nbstripout --status
```

`nbstripout`은 노트북의 출력과 실행 횟수를 Git 저장본에서 제거한다. 위 추가 설정은 실행 환경에 따라 달라지는 Python 버전 메타데이터도 제거한다.
코드·Markdown·커널 선택 등 나머지 변경은 Git으로 추적한다. 노트북을 추적 제외하는 도구는 아니다.
필터 설정은 각 로컬 저장소에서 설치해야 하며, 커밋된 출력·메타데이터가 있으면 다음 스테이징 때 정규화된다.

## 협업 규칙

- 최신 `main`에서 작업 브랜치를 생성한다.
- Pull Request를 통해 `main`에 병합한다.
- Notebook은 출력 제거 후 커밋한다.
- API Key, 원천 데이터 및 대용량 결과물은 커밋하지 않는다.
- 세부 협업 규칙 및 프로젝트 진행 상황은 팀 Notion에서 관리한다.

## 디렉터리 구조

```text
rfp-rag/
├── data/                  # 데이터 (Git 추적 제외)
│   ├── raw/               # 원본 문서(documents/) 및 문서 목록
│   ├── parsed/            # 문서별 파싱 JSON
│   ├── images/            # 문서 ID별 추출 이미지
│   ├── vector_store/      # 실제 데이터의 Chroma DB
│   └── examples/          # 합성 예시의 파싱 JSON·이미지·DB
├── docs/                  # 코드와 함께 관리하는 기술 규격
├── src/                   # 공통 모듈 및 파이프라인
├── notebooks/             # EDA 및 탐색적 실험
├── experiments/           # 비교 실험 코드
├── evaluation/            # 평가 코드 및 평가 데이터셋
├── configs/               # 모델 및 파이프라인 설정
├── artifacts/             # 모델, 로그, 실험 결과물 (Git 추적 제외)
├── tests/                 # 단위 및 통합 테스트
├── .env.example           # 환경변수 설정 양식
├── .gitignore             # Git 추적 제외 설정
├── .python-version        # Python 버전
├── pyproject.toml         # 프로젝트 설정 및 의존성
├── uv.lock                # 의존성 잠금 파일
└── README.md
```

### 디렉터리 사용 원칙

- 탐색적 분석 및 초기 실험은 `notebooks/`에서 진행한다.
- 재사용 가능한 함수 및 클래스는 `src/`에서 관리한다.
- 재현 가능한 비교 실험 코드는 `experiments/`에서 관리한다.
- 공통 평가 로직은 `evaluation/`에서 관리한다.
- 실험에 사용되는 모델 및 파라미터 설정은 `configs/`에서 관리한다.
- 원천 데이터, 가공 데이터 및 실험 출력은 Git에 커밋하지 않는다.
- 데이터 경로 등 코드와 함께 관리하는 규격은 `docs/`에 기록한다.
- 실험 분석 결과 및 참고 자료는 Notion에서 관리한다.

데이터 폴더의 상세 규칙은 [데이터 경로 규격](docs/DATA_LAYOUT.md)을 따른다.

세부 디렉터리 구조는 프로젝트 진행에 따라 확장하며, 공통 구조 변경이 필요한 경우 팀원 간 협의 후 반영한다.

### kordoc 실행 환경 설정

kordoc Python SDK는 uv를 통해 설치되지만, 실제 문서 파싱에 필요한 엔진은 별도로 설치해야 한다.

**요구사항**

- Node.js 20 이상
- npm
- kordoc CLI

Node.js 및 npm 설치 여부를 확인한다.

```bash
node --version
npm --version
```

Node.js가 설치되어 있지 않다면 공식 설치 가이드(https://nodejs.org/en/download)를 참고한다.

**kordoc 엔진 설치**

```bash
npm install -g kordoc
```

**설치 확인**

```bash
kordoc --version
uv run --locked python -c "import kordoc; print('OK')"
```

GCP에서는 개인 사용자 환경에 설치하며, 공용 시스템 환경을 임의로 변경하지 않는다.

Node.js 및 kordoc CLI는 uv 의존성 관리 대상에 포함되지 않으므로 별도 설치가 필요하다.
