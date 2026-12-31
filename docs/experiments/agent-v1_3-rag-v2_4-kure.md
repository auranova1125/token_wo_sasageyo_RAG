# Agent 1.3 + RAG 2.4 · KURE 색인 검증

[노트북](../../notebooks/experiments/agent/agent-v1_3-rag-v2_4-kure.ipynb) · [로컬 질답과 평가](https://github.com/auranova1125/token_wo_sasageyo_RAG/issues/43)

`main`의 파싱 결과 98건을 그대로 사용했다. 본문 500자, 중첩 50자, 일반 표 3,000자 상한과 헤더 반복, 표·일정표·도식의 섹션 가중치 0.5를 유지했다. 이미지 청크에는 기존 캡션을 사용했다. 문서와 질문 모두 [KURE-v1](https://huggingface.co/nlpai-lab/KURE-v1)의 같은 리비전으로 1,024차원 벡터를 만들고 코사인 거리로 검색한다.

## 입력 검증

| 유형 | 청크 수 | 토큰 중앙값 | 최대 토큰 |
| --- | ---: | ---: | ---: |
| 본문 | 46,897 | 20 | 351 |
| 일반 표 | 9,583 | 275 | 2,104 |
| 일정표 | 56 | 865 | 4,380 |
| 도식 | 85 | 123 | 940 |
| 이미지 캡션 | 224 | 69.5 | 178 |

특수 토큰을 포함해 56,845개 모두 8,192토큰 이내다. 분할된 표는 150개다. 평가에서 지정한 표 근거 16건의 인용 구절은 모두 남았다. Q12의 표 `F078-b0198`은 4개 청크로 나뉘었고, 필요한 구절이 여러 청크에 걸쳐 있다. 이 문항은 표를 한 번 찾더라도 일부 근거가 빠질 수 있다.

## 적재 결과

L4에서 적재와 색인 확인에 864.9초가 걸렸다. 청크당 1,024차원이며, 임베딩 실패는 0건이다. PyTorch의 최대 할당량은 3.90GiB, 최대 예약량은 21.73GiB였다. 저장한 98개 문서의 해시가 입력과 일치했다. 정렬한 청크 ID 56,845개를 줄바꿈으로 연결한 SHA-256도 `main`의 `vector_store_04_split_tables`와 동일했다.

`d731020cb73e6e27117fd3ac4a3e20707c5685de1dfd5d2cf1b53f4bc6ab42ad`

## 적재와 확인

[적재 설정](../../configs/data_pipeline_kure.yaml)에서 `data/parsed/`를 읽어 `data/vector_store_05_kure/`에 저장한다. GPU에서는 토큰 길이가 가까운 입력을 한 묶음으로 처리하고 원래 행에 벡터를 연결한다. 질답 중 질문 임베딩은 CPU에서 실행해 GPU를 Qwen에 할당한다.

```bash
uv sync --locked --extra kure
uv run --locked --extra kure python -c 'from huggingface_hub import snapshot_download; from src.common.kure import KURE_MODEL, KURE_REVISION; snapshot_download(KURE_MODEL, revision=KURE_REVISION)'
HF_HUB_OFFLINE=1 uv run --locked --extra kure python -m src.evaluation.kure build
```

`artifacts/experiments/kure/`의 `input_audit.json`은 입력 길이와 근거 확인 결과, `build.json`은 적재 시간과 GPU 메모리, 색인 설정을 담는다. 로컬에서 노트북을 실행할 때는 두 DB의 `chroma.sqlite3`와 위 기록이 필요하다.
