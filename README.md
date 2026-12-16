# token_wo_sasageyo_RAG
Sprint AI 팀 프로젝트 RAG(Retrieval-Augmented Generation)

## 프로젝트 개요

공공입찰 컨설턴트의 RFP 검토 업무를 지원하는 사내 RAG 시스템을 구축한다. 실제 RFP 문서 100건과 메타데이터를 활용하여 필요한 정보를 검색하고 원본 문서에 근거한 답변과 요약을 제공한다.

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

```bash
uv run python <script.py>
```

## Jupyter Kernel 등록

```bash
uv run python -m ipykernel install \
    --user \
    --name rfp-rag \
    --display-name "Python (RFP RAG)"
```

Notebook 실행 시 `Python (RFP RAG)` 커널을 선택한다.

## 협업 규칙

- 최신 `main`에서 작업 브랜치를 생성한다.
- Pull Request를 통해 `main`에 병합한다.
- Notebook은 출력 제거 후 커밋한다.
- API Key, 원천 데이터 및 대용량 결과물은 커밋하지 않는다.
- 세부 협업 규칙 및 프로젝트 진행 상황은 팀 Notion에서 관리한다.
