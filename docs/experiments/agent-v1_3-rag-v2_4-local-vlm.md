# Agent 1.3 + RAG 2.4 · 로컬 모델 검증

[답변 평가 보고서](agent-v1_3-rag-v2_4-local-vlm-judge.md) · [노트북](../../notebooks/experiments/agent/agent-v1_3-rag-v2_4-local-vlm.ipynb) · [KURE 색인 검증](agent-v1_3-rag-v2_4-kure.md) · [실행 설정](../../configs/rag_local_vlm.yaml)

`main`의 최종 경로에서 임베딩은 KURE-v1, 메타데이터 필터와 질답 모델은 Qwen3-VL-8B-Instruct-FP8로 교체했다. 멀티쿼리, 유형별 RRF 보강, 리랭킹 후보 30개와 최종 10개, 최대 검색 4회, 인용 검수와 대화별 출처 번호를 유지했다. 평가 모델과 루브릭은 기존 `gpt-6-luna`와 [채점 기준](../../evaluation/rubrics.md)을 사용한다.

독립 질문 30개는 각자 새 스레드에서 실행한다. [대화 세트](../../evaluation/agent_questions_v2.json)는 8개 시나리오 21턴과 출처 조회 1개 시나리오 6턴으로 구성하며, 시나리오마다 스레드 하나를 공유한다.

## 로컬 실행 결과

2026년 12월 31일에 기존 질문 57건을 실행했다. `main`의 최종 실행 기록과 비교해 문서·이미지 해시, 질문 세트 해시, 답변·계획·판단 프롬프트, 최대 검색 횟수와 인용 검수 버전이 일치했다. 로컬 Qwen 요청 77건의 주소, 응답과 사용량을 대조했다. **채점 입력 54건을 확인했고 OpenAI 채점은 보류했다.**

| 항목 | 독립 질문 | 연속 대화 | 출처 조회 |
| --- | ---: | ---: | ---: |
| 대상 | 30 | 21 | 6 |
| 응답 기록 | 30 | 18 | 6 |
| 답변 | 0 | 3 | 0 |
| 되묻기 | 30 | 15 | 3 |
| 보류 | 0 | 0 | 3 |
| 실패 / 건너뜀 | 0 / 0 | 1 / 2 | 0 / 0 |
| 첫 검색 Hit@10 | 0/28 | 1/4 | 미적용 |
| 첫 검색 MRR@10 | 0.000 | 0.250 | 미적용 |
| 컨텍스트 리콜 | 0% | 13.33% | 0% |
| 컨텍스트 프리시전 | 미적용 | 18.33% | 미적용 |
| 필수 근거 전체 확보 | 0/29 | 2/15 | 0/5 |
| Qwen 토큰 수 | 124,234 | 305,187 | 9,623 |

첫 검색 지표는 기존 평가 코드에서 블록 근거가 있고 첫 검색 기록이 있는 문항을 대상으로 한다. 필터에서 중단돼 청크가 비어 있는 검색도 포함된다. 컨텍스트는 실제로 전달한 출처를 기준으로 집계한다. 대화의 프리시전은 출처가 있었던 3턴의 평균이다. 토큰은 로컬 Qwen 질답과 실패한 요청의 입력·출력 합계이며, 채점과 KURE 임베딩은 제외한다.

독립 실행 ID는 `261231_1421_f1636213`, 대화와 출처 조회 실행 ID는 `261231_1426_8490f9e3`이다. ChatGPT가 기존 루브릭으로 직접 판정한 응답 행동과 답변 품질은 [답변 평가 보고서](agent-v1_3-rag-v2_4-local-vlm-judge.md)에 기록했다.

## 검색과 응답에서 확인한 문제

독립 30문항은 모두 실행을 마쳤지만, 30건 모두 사업을 되물었다. `metadata_filter_completed`의 조건이 전부 빈 객체였고, 필터는 사업을 특정하지 못했다. 첫 질문의 범위가 `new`인 경우 이 결과는 되묻기로 이어진다. 따라서 질문 임베딩과 청크 검색이 한 번도 실행되지 않았다.

Q01에는 한국철도공사와 모바일오피스 사업이 명시돼 있었다. 목록에도 F034의 사업명과 기관명이 들어 있었지만, 필터 결과에는 두 값 모두 없었다. 조건이 빈 경우에는 기존 재확인 규칙이 적용되지 않는다. 이 현상은 KURE의 검색 순위로 설명할 수 없다.

대화의 S03_T01에서는 F090을 선택하고 KURE 검색을 실행했다. 리랭킹은 후보 번호 10개를 요구하지만 Qwen은 1개만 반환했다. 기존 검증에서 이 응답을 거부하면서 S03_T01은 실패했고 같은 대화의 이후 2턴은 건너뛰었다.

S04_T02와 S06_T02는 전체 사업을 대상으로 검색해 각 10개 청크를 가져왔다. S04_T02에서는 두 사업의 완료 보고 일정을 종료 시점으로 답했고, 평가에서 지정한 종료일과 계약 기준 기간의 근거는 누락됐다. S04_T03은 앞선 자료를 재사용해 예산 근거를 확보했지만 화면에 `[출처: D1]`과 `[S1]`이 함께 표시됐다.

S06_T02의 정답지는 한국철도공사 요구사항 목록표 `F034-b0074`와 상세표 `F034-b0234` 중 하나로 근거를 충족하도록 보완했다. 위 지표는 저장한 질답에 수정된 근거를 적용한 값이다. 검색 1위인 상세표가 `C1`로 전달돼 이 문항의 Hit@10, MRR@10과 컨텍스트 리콜은 모두 1.0이다. Qwen은 명칭인 ‘하자보수 수행’을 답했지만 분류인 ‘프로젝트 지원 요구사항’을 빠뜨렸고, 명칭이 다른 사업도 함께 나열했다.

출처 조회 시나리오에서는 첫 두 질문에 사업을 되물었고 세 번째 질문에는 `false`가 표시됐다. 앞선 답변에 등록된 출처가 없어 이후 S2와 S1을 불러오지 못했다. S99도 미등록 출처로 안내했다.

## 일반 RAG에서 필터를 끈 추가 확인

같은 30문항을 일반 RAG 경로에서 `metadata_filter.enabled=false`로 한 번 실행했다. 에이전트도 생략되므로 두 실행의 차이에는 검색 범위 결정과 재검색 여부가 함께 반영된다. 실행 ID는 `261231_1521_dc3bbc1b`이다.

23건이 응답을 남겼다. Q02·Q05·Q18·Q21·Q23·Q26·Q30은 리랭킹 입력이 서버의 81,920토큰 한도를 넘어 실패했다. Q03·Q20·Q28은 인용 검수 실패로 초안을 유지했다. 블록·이미지 근거를 검색한 21문항의 Hit@10은 15/21, MRR@10은 0.436이었다. 근거가 필요한 응답 22건의 컨텍스트 리콜은 62.50%, 프리시전은 7.48%였다. 실패를 포함하면 근거가 필요한 29문항 중 13문항에서 필수 근거를 모두 확보했다.

Q01은 9개 사업을 검색했지만 한국철도공사 자료를 놓쳤다. Q12는 1위에서 보안점검표의 교육 주기를 확보했으나 다른 청크에 있는 보안 로그 보관 기간을 놓쳤다.

## 실행 순서

GCP `g2-standard-4`의 NVIDIA L4 1장, 메모리 16GB 환경이다. VS Code에서 **Remote-SSH: Connect to Host…**를 선택하고 `gcp-server`에 연결해 `~/rfp-local-models-43`을 연다. [KURE 적재](agent-v1_3-rag-v2_4-kure.md)를 끝낸 뒤, 같은 VM의 별도 환경에서 Qwen 서버를 실행한다.

```bash
uv venv --python 3.12 .vllm
uv pip install --python .vllm/bin/python --torch-backend=auto vllm==0.36.0
uv run --locked --extra kure python -c 'from huggingface_hub import snapshot_download; from src.common.local_vlm import QWEN_MODEL, QWEN_REVISION; snapshot_download(QWEN_MODEL, revision=QWEN_REVISION)'
HF_HUB_OFFLINE=1 VLLM_NO_USAGE_STATS=1 VLLM_USE_FLASHINFER_SAMPLER=0 DO_NOT_TRACK=1 OMP_NUM_THREADS=2 .vllm/bin/vllm serve Qwen/Qwen3-VL-8B-Instruct-FP8 --served-model-name Qwen/Qwen3-VL-8B-Instruct-FP8 --revision 9cdc6310a8cb770ce18efaf4e9935334512aee45 --disable-log-requests --host 127.0.0.1 --port 18443 --max-num-seqs 1 --max-model-len 81920 --attention-backend TRITON_ATTN --kv-cache-dtype fp8 --gpu-memory-utilization 0.88 --enable-prefix-caching --enforce-eager --max-num-batched-tokens 4096 --mm-processor-cache-gb 0
```

같은 VM의 다른 터미널에서 아래 명령으로 질답을 실행한다. 대화형 사용은 `uv run --locked --extra kure python main.py --agent --local-vlm`으로 시작한다.

```bash
HF_HUB_OFFLINE=1 uv run --locked --extra kure python -m src.evaluation.local_vlm run
```

`artifacts/experiments/local_vlm/runs.json`이 두 세트의 실행 ID와 채점 ID를 연결한다. `local_calls.json`에는 각 문항의 로컬 요청 수와 검증 결과가 기록된다. `local_vlm/`과 실행 ID에 해당하는 두 결과 폴더를 로컬 PC의 같은 경로로 복사한다.

## 로컬 검증과 채점

`verify`는 저장된 질문·문서·이미지 해시, 로컬 호출 기록과 채점 입력을 검사하고 검색 지표를 `local_vlm/*_retrieval.json`에 저장한다. 대화는 질문 ID와 원문이 일치할 때 현재 정답지를 `local_vlm/dialogues_questions.json`에 저장해 검증과 채점에 사용한다. 실행 당시 정답지는 각 실행 폴더에 남는다. 노트북에서 바로 확인할 수 있다.

```bash
uv run --locked python -m src.evaluation.local_vlm verify
```

충전 후 아래 명령으로 채점한다. 로컬 PC의 `.env`에서 키를 읽고, 질문, 정답 근거, 이미지, 실제 컨텍스트와 생성 답변을 OpenAI에 전송한다. API 사용료가 발생한다. 이 때 모델 서버를 다시 시작할 필요가 없다.

```bash
uv run --locked python -m src.evaluation.local_vlm score
```

각 실행 ID 폴더의 `answers/answers.md`에서 답변과 출처를, `evaluations/{평가 ID}/evaluations.md`에서 판정 이유를 볼 수 있다. 노트북은 채점 전에도 검색 지표와 누락 근거를 보여준다. 채점 후 다시 열면 판정과 감점 사유가 추가된다.
