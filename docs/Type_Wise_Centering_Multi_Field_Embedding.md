# Type-wise Centering과 Multi-field Embedding을 활용한 반정형 문서의 Dense Retrieval 성능 개선

**RFP RAG 팀 · 실험 설계 및 구현 가이드 · 2026년 12월 30일**

## 1. 실험 목적과 완료 기준

제안요청서(RFP)에서 질문에 답하는 데 필요한 표, 일정표, 도식을 검색해 최종 10개 청크 안에 포함하는 것이 목표다. 본문에 섞인 표나 도식은 날짜, 숫자, 기호, 관계가 많은 반정형 블록이다. 예를 들어 “업무시스템과 AI 시스템은 언제 연계되나요?”라는 질문의 답은 일정표 안의 한 줄에 있다. 블록 전체를 임베딩하면 이 단서의 영향이 약해질 수 있다.

**이번 실험의 질문**은 두 가지다. 콘텐츠와 섹션을 별도 필드로 유지하고 질문에 맞는 타입에 점수를 더하면 필요한 블록을 더 잘 찾는가? 같은 타입의 콘텐츠에 공통으로 나타나는 방향을 일부 제거하면 검색이 더 개선되는가?

> **구현 요청** 저장소에 독립적인 실험 노트북 하나를 만들고, 동일한 30문항으로 A~E 조건을 실행한다. 조건별 Context Recall, Precision, 근거별 확보·손실, 쿼리별 순위를 저장한다. 모든 조건에서 문서 필터, 새 Multi-query 프롬프트가 생성한 검색어와 타입 그룹, 기존 순위 통합 함수, 최종 top 10, context 구성은 고정한다. 실험은 검색 및 근거 평가에서 끝난다.

- **구현 위치 제안** `notebooks/experiments/block_metadata/rag-v2_1-section-embedding.ipynb`
- **결과 위치 제안** `artifacts/experiments/multi_field_embedding/<run_id>/` 아래에 입력 정보와 결과를 저장한다. 로컬 데이터, 벡터, API 키는 Git에서 제외한다.
- **시간이 부족할 때** A → B → C → E 순서로 실행한다. D까지 실행하면 centering 단독 효과도 확인할 수 있다. 아래 점수식으로 계산하면 새 Chroma 컬렉션 없이 비교할 수 있다.

## 2. 기존 결과와 가설

팀의 #35 실험은 섹션 경로와 타입 이름을 한 문자열로 임베딩한 뒤 콘텐츠 임베딩에 더했다. 섹션이 있는 표·일정표·도식에만 적용했을 때 결과는 다음과 같았다. [1]

| 기존 검색 조건 | Context Recall | Context Precision | 확보 근거 | 일정표 | 도식 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 콘텐츠만 사용 | 53.4% | 7.2% | 22/43 | 0/3 | 1/4 |
| 메타데이터 0.5 + 콘텐츠 1 | **65.5%** | **8.8%** | **27/43** | 0/3 | 1/4 |

0.5:1 조건은 기존에 찾은 근거를 모두 유지했고, 일반 표에서 근거 5개를 더 찾았다. 이후 여러 가중치를 시험했지만 일정표 3개와 도식 4개에 대한 검색 결과는 그대로였다. 이 보고서에서는 0.5:1 점수식을 **기준선 A**로 사용하고 새 프롬프트의 쿼리로 다시 측정한다. B~E의 결과는 이번 실행에서 측정한다.

### 가설 1 · Multi-field Embedding과 Type boost

기존 방식은 콘텐츠와 메타데이터의 유사도에 따라 합의 길이가 달라진다. 같은 질문에 대해 두 필드의 개별 유사도가 같아도 블록별 정규화 결과가 달라질 수 있다. 필드를 독립된 좌표에 저장하면 각 필드가 검색 점수에 얼마나 기여했는지 직접 계산할 수 있다. 구조화된 문서의 필드별 검색을 연구한 mFAR에서 착안했다. 이번 실험은 가중치를 고정하고 타입 단서만 쿼리마다 바꾼다. [2]

Multi-query가 검색어와 함께 예상 근거의 타입 그룹을 반환하도록 실험용 프롬프트를 구성한다. 이미지 검색에는 캡션을 임베딩하므로 본문과 이미지 캡션에 같은 타입 가산점을 준다. 예를 들어 “추진체계도에서 연계 대상 기관을 확인”이라는 쿼리가 생성되면 도식에 가산점을 줄 수 있다. 일정표가 있는 56개 문서에는 일정표가 각각 하나씩 있어, 문서 필터가 정확할 때 타입 단서가 특히 유용할 수 있다.

### 가설 2 · Type-wise Centering

로컬 `data/vector_store_02_text500`의 콘텐츠 임베딩을 단위 길이로 맞춘 후, 서로 다른 문서에서 나온 두 청크의 cosine similarity를 계산했다. 아래 표는 같은 타입끼리 가능한 모든 문서 간 쌍을 비교한 평균이다.

| 타입 | 청크 수 | 문서 간 쌍 수 | 평균 cosine similarity |
| --- | ---: | ---: | ---: |
| 일반 표 | 9,343 | 43,125,683 | 0.495 |
| 일정표 | 56 | 1,540 | 0.695 |
| 도식 | 85 | 3,512 | 0.717 |

유사도가 높으면 공통 주제, 반복 양식, 표기법 등이 개별 블록을 구별하는 데 영향을 줄 수 있다. 임베딩에서 공통 방향을 줄이는 연구 [3, 4]를 참고해 **타입별 평균의 일부만 제거**한다. 평균에는 유용한 주제 정보도 섞일 수 있으므로 실제 정답 순위와 근거 손실을 같이 측정한다.

## 3. 데이터와 실행 환경

저장소 루트에서 Python 3.12와 프로젝트의 `uv.lock` 환경을 사용한다. 이미 구성된 환경에서는 `uv run python` 또는 Jupyter의 프로젝트 커널로 실행한다. 실험 환경을 새로 구성할 때는 `uv sync --locked`를 사용한다.

| 항목 | 입력과 설정 |
| --- | --- |
| 문서 | `data/parsed/*.json` 98건, 원본 이미지 `data/images/` |
| 질문·근거 | `evaluation/questions.json` 30문항, 사람이 읽는 버전 `evaluation/questions.md` |
| 설정 | `configs/data_pipeline.yaml`, `configs/rag.yaml` |
| 청크 | 본문 500자, overlap 50자. 표·일정표·도식·이미지는 블록당 1개 |
| 콘텐츠 벡터 | `data/vector_store_02_text500`의 `rfp_chunks` 또는 검증된 #35 캐시 |
| 모델 | `text-embedding-3-small` 1,536차원, cosine. 필터와 검색어 생성 모델은 기존 설정 사용 |
| 검색 | 문서 필터 1회, 원 질문 1개와 생성 검색어 3개, 검색어별 top 10, 최종 10개 |
| 참조 구현 | `origin/35-block-metadata-embedding`의 `notebooks/experiments/block_metadata/block_metadata_embedding.ipynb` [1] |

**입력 검증** 기준 스냅샷은 56,605개 청크다. `text` 46,897개, `table` 9,343개, `schedule` 56개, `diagram` 85개, `image` 224개다. 섹션이 빈 청크는 본문 57개와 표 5개다. 수치가 다르면 데이터 버전과 청킹 설정을 확인하고 실제 수치를 기록한다. 서로 다른 스냅샷을 같은 비교에 섞지 않는다.

### 3.1. 저장소 함수 재사용

팀원의 브랜치에 따라 모듈 경로가 다르다. 먼저 현재 checkout에서 실제 함수 시그니처를 확인한다. 아래 두 경로는 #35 커밋 `c8a2124`와 검색 모듈을 분리한 작업 트리에서 확인한 형태다.

| 기능 | #35 기준 | 검색 모듈 분리 버전 |
| --- | --- | --- |
| 문서 선택 | `src.rag.metadata_filter.MetadataFilter` | `src.rag.search.metadata_filter.MetadataFilter` |
| 쿼리 생성 | `src.rag.multi_query.generate_search_queries` | `src.rag.search.multi_query.generate_search_queries` |
| 순위 통합 | `src.rag.rrf.fuse_rankings` | `src.rag.search.multi_query.fuse_rankings` |
| 모델 생성 | `src.rag.generation.create_model(rag.generation, client=client)` | `src.common.model.create_model(rag.generation.model, client=client)` |
| Context 구성 | `src.rag.context.build_context` | `src.rag.pipeline.build_ranked_context` |

두 설정 파일은 각각 `src.data_pipeline.config.load_config`, `src.rag.config.load_config`에서 `project_root=ROOT`를 지정해 읽는다. 노트북에서 `ROOT`는 `pyproject.toml`을 가진 저장소 루트다. 현재 브랜치에 맞는 import를 사용하고 실험용 노트북에서 호출한다.

### 3.2. 청크와 콘텐츠 벡터 준비

1. `src.data_pipeline.document_input.load_documents(pipeline.input_path)`로 문서를 읽는다. `chunk_document(document, chunk_size=500, chunk_overlap=50)` 결과를 문서 순서대로 합친다. `chunk_id`가 고유한지 확인하고 이 순서를 모든 조건에 사용한다.
2. 기존 `artifacts/experiments/block_metadata/content/<document_id>.npz`가 있으면 `key`가 `모델명:parsed_document_sha256`과 일치하고 `ids`가 청크 순서와 일치할 때만 `vectors`와 `texts`를 재사용한다.
3. 캐시가 없으면 기존 Chroma에서 `collection.get(include=["embeddings", "documents", "metadatas"], limit=..., offset=...)`로 나눠 읽는다. `ids`를 `chunk_id`로 매핑하고 `parsed_document_sha256`, 모델, 차원, 청킹 설정을 확인한다. `documents`는 `embedding_text`로 보관한다. **DB 반환 순서를 청크 순서로 가정하지 않는다.**
4. 콘텐츠 벡터가 누락되거나 버전이 맞지 않으면 누락 범위와 재임베딩 비용을 먼저 보고한다. 재생성이 필요한 경우 기존 `src.data_pipeline.embedding.embed_chunks`를 사용한다. 긴 표는 구간별 벡터를 토큰 수로 가중평균하고 이미지는 캡션으로 임베딩하는 기존 규칙을 따른다.
5. 모든 벡터에서 유한값, 양의 norm, 차원과 행 수를 검사한다. 행별 L2 정규화 후 콘텐츠 행렬 $C$를 만든다. 원본 청크의 `content`, `metadata`, `position`, `attributes`, `source_path`는 context 구성용으로 보존한다.

### 3.3. 질문 입력 고정

`src.evaluation.dataset.load_questions(ROOT / "evaluation/questions.json", documents_directory=ROOT / "data/parsed")`로 질문을 읽는다. 사업명을 포함한 원문을 사용한다. 질문별로 아래 작업을 한 번만 실행하고 결과를 A~E에서 공유한다.

1. `MetadataFilter(rag.metadata_filter, client=client).select(question)`으로 `document_ids`, `message`를 얻는다. #35의 `artifacts/experiments/block_metadata/queries.json`에서 원 질문, 필터 설정과 데이터 버전이 일치하면 이 두 필드를 재사용한다.
2. `message`가 있으면 검색을 중단하고 빈 결과를 기록한다. `message`가 없고 `document_ids`가 비어 있으면 전체 문서를 검색한다. API 실패는 별도 오류로 기록한다.
3. 기존 `multi_query_type_guided_v2`는 문자열 배열을 반환한다. 실험용 함수에서 5.5절의 프롬프트로 쿼리와 타입 그룹을 **같은 LLM 호출에서** 받는다. 기존 `generate_search_queries`의 출력 검증은 문자열 배열을 기대하므로 6절의 JSON 파서를 사용한다. [5]
4. 원 질문을 0번에 두고 생성된 검색어 3개를 순서대로 추가한다. `src.common.embedding.embed_texts(queries, client=client, model=MODEL)`에는 **검색어 문자열만** 보낸다. 타입 그룹은 별도로 보관한다.
5. 질문별로 원문, 문서 필터 결과, 검색어 4개, 그룹 목록 4개, 임베딩을 저장한다. 캐시 키에 질문 원문, 프롬프트 버전과 본문 해시, 생성 모델, 임베딩 모델을 포함한다. 구버전 캐시의 검색어와 새 타입 그룹을 섞지 않는다.

평가 태그, 정답 문서 ID, 정답 근거는 채점에만 사용한다. 기존 #35의 65.5%는 구버전 프롬프트의 참고값이다. 새 프롬프트에서는 A~E가 같은 쿼리를 공유하므로 C−B와 E−D로 타입 가산점의 효과를 확인할 수 있다.

## 4. 비교 조건

$\beta$는 Type boost의 크기, $\lambda$는 Type-wise Centering의 강도다. 아래 값은 첫 실행을 위한 고정값이다.

| 조건 | 검색 표현 | $\lambda$ | $\beta$ | 비교 목적 |
| --- | --- | ---: | ---: | --- |
| A | 기존 가중합 | — | — | 새 쿼리에서 기존 0.5:1 점수식 적용 |
| B | Multi-field 기본형 | 0 | 0 | 새 필드 구성의 기준점 |
| C | Multi-field + Type boost | 0 | 0.05 | C−B로 타입 단서 효과 확인 |
| D | Multi-field + Centering | 0.25 | 0 | D−B로 평균 제거 효과 확인 |
| E | Multi-field + 두 기법 | 0.25 | 0.05 | E−A로 전체 변화, E−C로 centering 추가 효과 확인 |

**해석할 때 주의할 점** B−A에는 필드별 점수 계산 방식의 변화와 메타데이터 입력에서 타입 이름을 빼는 효과가 함께 들어간다. C−B와 D−B는 각각 한 요소만 바꾼 비교다. E−D는 centering 상태에서 Type boost의 효과다. 두 기법을 함께 쓸 때의 상호작용은 $(E-C)-(D-B)$로 확인한다.

## 5. 수식과 구현 규칙

### 5.1. 공통 표기

$E(x)$는 텍스트 $x$를 임베딩한 후 L2 정규화하는 함수다. $\operatorname{norm}(z)=z/\|z\|_2$다. $i$는 청크, $j$는 한 질문에서 나온 검색어의 인덱스다. $t(i)$는 청크의 타입이다.

| 기호 | 의미 |
| --- | --- |
| $q_j=E(\text{query}_j)$ | 원 질문 또는 생성 쿼리의 임베딩 |
| $c_i=E(\text{content}_i)$ | 기존 콘텐츠 임베딩. 긴 표와 이미지는 3.2절의 기존 전처리 결과 사용 |
| $m_i=E(\text{metadata}_i)$ | A에서 사용하는 섹션 경로와 타입 이름의 결합 문자열 임베딩 |
| $s_i=E(\text{section}_i)$ | B~E에서 사용하는 섹션 경로 단독 임베딩 |
| $e_i$ | 문서의 실제 타입을 나타내는 5차원 one-hot 벡터 |
| $p_j$ | 검색어가 가리키는 타입을 표현한 5차원 벡터 |

$S(q,v)$는 질문 벡터 $q$와 검색 벡터 $v$의 cosine similarity다. 두 벡터가 단위 길이면 $S(q,v)=q^\top v$다. 점수가 높은 후보를 먼저 선택한다.

### 5.2. 기준선 A 계산

`section = (row["position"].get("section") or "").strip()`으로 섹션 경로를 읽는다. 타입 이름은 `text → 본문`, `table → 표`, `schedule → 일정표`, `diagram → 도식`, `image → 이미지`로 매핑한다. 메타데이터 입력은 정확히 `f"섹션: {section}\n유형: {type_name}"`이다.

섹션이 있는 표·일정표·도식은 다음 식으로 결합한다. 나머지 청크는 $v_i^A=c_i$다.

$$
v_i^A=\operatorname{norm}(c_i+0.5m_i),\qquad
S_A(q_j,i)=q_j^\top v_i^A
$$

#35의 `block_metadata.npz`를 쓰는 경우 전체 타입의 비어 있지 않은 메타데이터 문자열을 정렬하고 중복을 제거한다. 캐시 키는 `sha256(json.dumps([MODEL, unique_texts], ensure_ascii=False).encode()).hexdigest()`다. 키와 벡터 수가 일치할 때만 문자열 순서에 맞춰 조회한다. 캐시가 없으면 A에 필요한 문자열만 임베딩해 실험 폴더에 저장한다.

### 5.3. Step 1 — Type-wise Centering

전체 인덱스에서 각 타입의 콘텐츠 평균을 한 번 계산한다. $N_t$는 해당 타입의 전체 청크 수다. 평균 벡터를 별도로 정규화하지 않는다.

$$
\mu_t=\frac{1}{N_t}\sum_{i:t(i)=t}c_i,\qquad
\tilde c_i=\operatorname{norm}(c_i-\lambda\mu_{t(i)})
$$

표·일정표·도식에만 적용한다. 섹션이 없는 표도 해당 타입의 평균 계산과 centering에 포함한다. 본문과 이미지는 $\tilde c_i=c_i$다. 잔차의 norm이 $10^{-8}$ 이하이면 원본 $c_i$를 사용한다. $\lambda=0$일 때는 원본을 그대로 쓴다.

**직관** 일정표끼리 공유하는 성분을 줄이면 업무명이나 기간에 대한 단서가 상대적으로 강해질 수 있다. 같은 타입에서 평균을 빼는 연산만으로는 내적의 상대적 차이가 유지된다. 잔차를 다시 정규화할 때 블록마다 길이가 달라져 같은 타입 안에서도 순위가 바뀔 수 있다.

### 5.4. Step 2 — Multi-field Embedding

섹션이 있는 표·일정표·도식에 대해 **trim한 섹션 경로 원문만** 임베딩한다. `섹션:` 접두어와 타입 이름은 제외한다. 고유 경로를 한 번씩 처리하고 동일한 경로의 벡터를 공유한다. 기준 DB에서 필요한 고유 경로는 3,874개다. `embed_texts`에 묶어서 보내고, 모델과 입력 문자열을 기준으로 캐시한다.

섹션이 비어 있거나 본문·이미지인 경우 $s_i=\tilde c_i$로 채운다. 이때 콘텐츠와 섹션 점수의 합은 콘텐츠 점수와 같다. 첫 비교에서 모든 블록은 동일한 차원을 사용한다.

타입 순서는 **text, table, schedule, diagram, image**다. 예를 들어 일정표는 $e_i=(0,0,1,0,0)$이다. 세 필드를 별도 좌표에 두는 직합(Direct sum)을 vector concatenation으로 구현한다.

$$
v_i=\frac{1}{\sqrt{3}}
\begin{bmatrix}
\tilde c_i\\
s_i\\
e_i
\end{bmatrix}
\in\mathbb R^{3077},\qquad 3077=1536+1536+5
$$

각 필드의 길이가 1이므로 결합 벡터의 길이는 $\sqrt{3}$이다. 이를 나눠 단위 벡터로 만든다. 단순 덧셈과 달리 각 좌표 구간을 읽으면 원래 필드 벡터를 복원할 수 있다.

### 5.5. Step 3 — Multi-query 프롬프트와 타입 벡터

**문서에는 5개 타입을 유지하고, 검색 의도는 4개 그룹으로 표현한다.** `image`의 검색 벡터는 `attributes.generated_image_caption`에서 만든다. 본문과 이미지 캡션은 모두 텍스트 임베딩으로 검색하므로 이번 실험에서는 `text_or_caption` 그룹에 같은 가산점을 준다. 최종 context에서 `image`는 기존처럼 원본 이미지를 전달한다.

| 검색 그룹 | 실제 블록 타입 | 판단 기준 |
| --- | --- | --- |
| `text_or_caption` | `text`, `image` | 설명, 정의, 조건, 지침, 이미지에 표시된 정보의 캡션 |
| `table` | `table` | 항목별 비교, 금액, 평가 기준, 요구사항 목록 |
| `schedule` | `schedule` | 업무별 기간, 단계별 시점, 추진 일정 |
| `diagram` | `diagram` | 조직 구성, 기관 간 관계, 절차의 흐름 |

조직 관계는 도식과 이미지 캡션 모두에 나타날 수 있다. 이 경우 두 그룹을 함께 지정할 수 있다. `text_or_caption`을 선택하면 본문과 이미지 모두 가산점을 받으므로, 캡션이 본문 후보를 밀어내는지도 기록한다.

#### 실험용 System Prompt

버전 제안은 `multi_query_type_groups_v1`이다. 사용자 질문은 별도 HumanMessage에 넣는다. 원 질문은 코드에서 앞에 붙인다.

```text
당신은 제안요청서에서 답변 근거를 찾기 위한 검색어를 작성한다.
사용자 질문을 바탕으로 서로 다른 검색어 3개를 만들고 각 검색어에
필요한 근거가 있을 법한 자료 그룹을 독립적으로 선택한다.

사용 가능한 그룹
- text_or_caption: 본문 설명, 조건, 정의, 지침, 이미지 캡션으로 찾을 수 있는 정보
- table: 항목별 비교, 금액, 기준, 요구사항 목록
- schedule: 업무별 수행 시기, 단계별 기간, 추진 일정
- diagram: 조직 구성, 역할 관계, 시스템 연결, 절차 흐름

규칙
1. 사업명, 기관명, 대상, 조건을 보존한다. 여러 근거가 필요하면 검색어별로
   관점을 나누되 세 검색어 전체가 질문의 요구사항을 모두 포함하게 한다.
2. 각 query에는 찾을 내용과 관련 용어를 자연스럽게 쓴다.
   자료 형태가 도움이 될 때만 표현에 포함한다. 그룹 ID를 query에 넣지 않는다.
3. target_groups는 해당 검색어에 유용한 그룹 1개를 우선 선택한다.
   두 형식이 모두 유력하면 2개까지 선택한다. 판단하기 어려우면 []를 반환한다.
4. 이미지 검색에는 이미지 캡션을 사용한다. 본문 또는 캡션을 찾을 때는
   text_or_caption 하나를 사용한다. text와 image를 따로 반환하지 않는다.
5. 특정 자료가 존재한다고 단정하거나 질문에 없는 기관명, 날짜, 수치를 만들지 않는다.
   원 질문과 검색어 3개는 대소문자와 공백 차이를 무시해도 서로 달라야 한다.
6. query와 target_groups만 포함한 객체 3개의 JSON 배열을 반환한다.
   설명, 마크다운, 점수, 확률은 출력하지 않는다.
```

**출력 예시** Q17처럼 연계 대상 기관과 일정이 모두 필요한 질문에 대한 예시다. 실제 모델 출력은 실행 시 기록한다.

```json
[
  {"query":"서울 디지털성범죄 안심지원센터의 추적시스템 연계 대상 기관은 추진체계도에 어떻게 표시되나요?","target_groups":["diagram"]},
  {"query":"서울 디지털성범죄 안심지원센터 업무시스템과 AI 시스템 연계 기간은 언제인가요?","target_groups":["schedule"]},
  {"query":"서울 디지털성범죄 안심지원센터 사업에서 추적시스템 연계 기관과 업무시스템·AI 시스템 연계 계획을 어떻게 설명하나요?","target_groups":["text_or_caption"]}
]
```

#### 그룹에서 $p_j$ 만들기

LLM은 그룹만 선택하고 코드가 가중치를 결정한다. $G_j$는 검색어 $j$의 선택 그룹 집합, $g(t)$는 블록 타입 $t$의 그룹이다. 원 질문은 $G_0=\varnothing$로 두고 전체 후보를 검색한다.

$$
p_{j,t}=
\begin{cases}
1/|G_j| & g(t)\in G_j,\quad |G_j|>0\\
0 & \text{otherwise}
\end{cases}
$$

| 선택 그룹 | $p_j$ 순서 `(text, table, schedule, diagram, image)` |
| --- | --- |
| 원 질문 또는 빈 그룹 | $(0,0,0,0,0)$ |
| `text_or_caption` | $(1,0,0,0,1)$ |
| `table` | $(0,1,0,0,0)$ |
| `schedule` | $(0,0,1,0,0)$ |
| `diagram` | $(0,0,0,1,0)$ |
| `text_or_caption`과 `diagram` | $(0.5,0,0,0.5,0.5)$ |

**가중치는 그룹 단위로 나눈다.** 한 그룹을 선택하면 각 해당 블록에 $\beta$를 더한다. 본문과 이미지가 서로 다른 청크여도 동일한 크기의 가산점을 받는다. $p_j$는 타입별 점수 벡터라 좌표 합이 1을 넘을 수 있다. 정규화는 $q'_j$ 전체에 한 번만 수행한다. 본문과 이미지의 원래 콘텐츠 점수가 다르면 최종 점수도 다르다.

쿼리 벡터는 아래와 같다. 콘텐츠와 섹션의 가중치는 2:1로 고정한다. 기존의 콘텐츠 대 메타데이터 비율을 참고한 초기값이다.

$$
q'_j=\operatorname{norm}
\begin{bmatrix}
\frac23q_j\\
\frac13q_j\\
\beta p_j
\end{bmatrix}
$$

### 5.6. Step 4 — Cosine similarity와 순위

$$
F_{ji}=\underbrace{\tfrac23 q_j^\top\tilde c_i}_{\text{Content}}
+\underbrace{\tfrac13 q_j^\top s_i}_{\text{Section}}
+\underbrace{\beta p_{j,t(i)}}_{\text{Type}}
$$

$$
S(q'_j,v_i)=\frac{F_{ji}}{\sqrt3\sqrt{5/9+\beta^2\|p_j\|_2^2}}
$$

한 검색어 안에서는 모든 후보의 분모가 같다. 따라서 $F$를 정렬하면 3,077차원 cosine 검색과 같은 순위를 얻는다. 실제 cosine과 distance를 기록할 때는 분모를 포함한다. 타입 점수 적용은 문서 필터를 통과한 **전체 후보에서 top 10을 고르기 전**에 수행한다.

**예시** 일정표와 본문의 기존 $F$가 각각 0.35와 0.39라면 일정표를 지목한 쿼리에서 $\beta=0.05$를 더한 일정표 점수는 0.40이다. 순위가 뒤집힌다. 같은 타입의 두 블록에는 같은 값이 더해져 그 둘 사이의 순서는 유지된다.

## 6. 노트북에 넣을 계산 코드

아래 코드는 3절의 입력을 준비한 뒤 사용할 수 있는 NumPy 구현이다. $N$은 전체 청크 수다. `content`, `metadata`, `section`은 청크 순서가 같은 $(N,1536)$ 배열이다. `metadata`와 `section`은 결합 대상 행만 채워도 된다. `queries`는 질문 한 건의 쿼리 벡터 4개다.

```python
import numpy as np

TYPE_ORDER = ("text", "table", "schedule", "diagram", "image")
TYPE_INDEX = {name: index for index, name in enumerate(TYPE_ORDER)}
CONDITIONS = {"B": (0.0, 0.0), "C": (0.0, 0.05),
              "D": (0.25, 0.0), "E": (0.25, 0.05)}  # (lambda, beta)


def normalize_rows(matrix):
    matrix = np.asarray(matrix, dtype=np.float64)
    lengths = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.isfinite(matrix).all() or np.any(lengths <= 1e-8):
        raise ValueError("Invalid embedding")
    return matrix / lengths


GROUP_TYPES = {
    "text_or_caption": ("text", "image"),
    "table": ("table",),
    "schedule": ("schedule",),
    "diagram": ("diagram",),
}


def parse_tagged_queries(question, raw_json):
    import json

    variants = json.loads(raw_json)
    if not isinstance(variants, list) or len(variants) != 3:
        raise ValueError("Expected three query objects")
    texts, groups = [question], [[]]
    for item in variants:
        if not isinstance(item, dict) or set(item) != {"query", "target_groups"}:
            raise ValueError("Invalid query fields")
        query, targets = item["query"], item["target_groups"]
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Empty query")
        if (not isinstance(targets, list) or len(targets) > 2
                or any(not isinstance(t, str) or t not in GROUP_TYPES for t in targets)
                or len(set(targets)) != len(targets)):
            raise ValueError("Invalid target groups")
        texts.append(query.strip())
        groups.append(targets)
    if len({"".join(text.split()).casefold() for text in texts}) != 4:
        raise ValueError("Duplicate query")
    return texts, groups


def type_signal(groups):
    signal = np.zeros(5, dtype=np.float64)
    for group in groups:
        for block_type in GROUP_TYPES[group]:
            signal[TYPE_INDEX[block_type]] = 1 / len(groups)
    return signal


def prepare_fields(content, metadata, section, types, has_section):
    """Prepare fields once, before applying any question-specific filter."""
    c = normalize_rows(content)
    type_ids = np.array([TYPE_INDEX[t] for t in types])
    visual = np.isin(type_ids, [1, 2, 3])
    eligible = visual & np.asarray(has_section, dtype=bool)

    baseline = c.copy()
    m = normalize_rows(metadata[eligible])
    baseline[eligible] = normalize_rows(c[eligible] + 0.5 * m)

    centered = c.copy()
    for type_id in (1, 2, 3):
        rows = np.flatnonzero(type_ids == type_id)
        if not len(rows):
            continue
        residuals = c[rows] - 0.25 * c[rows].mean(axis=0)
        valid = np.linalg.norm(residuals, axis=1) > 1e-8
        centered[rows[valid]] = normalize_rows(residuals[valid])

    section_vectors = normalize_rows(section[eligible])
    fields = {}
    for strength, vectors in ((0.0, c), (0.25, centered)):
        sections = vectors.copy()
        sections[eligible] = section_vectors
        fields[strength] = (vectors, sections)
    return baseline, fields, type_ids


def score_question(queries, query_groups, scope, baseline, fields, type_ids):
    """Return cosine matrices with shape (4, candidate_count)."""
    q = normalize_rows(queries)
    if q.shape != (4, 1536) or len(query_groups) != 4 or query_groups[0]:
        raise ValueError("Expected one original query and three rewrites")
    p = np.stack([type_signal(groups) for groups in query_groups])
    scores = {"A": q @ baseline[scope].T}
    type_scores = p[:, type_ids[scope]]
    field_scores = {}
    for strength, (content, sections) in fields.items():
        field_scores[strength] = (
            (2 / 3) * (q @ content[scope].T)
            + (1 / 3) * (q @ sections[scope].T)
        )
    for name, (strength, beta) in CONDITIONS.items():
        numerator = field_scores[strength] + beta * type_scores
        denominator = np.sqrt(3 * (5 / 9 + beta**2 * (p * p).sum(axis=1)))
        scores[name] = numerator / denominator[:, None]
    return scores
```

**프롬프트 연결** `model.invoke([SystemMessage(content=prompt), HumanMessage(content=question)])`의 응답에서 텍스트를 추출해 `parse_tagged_queries(question, raw_json)`에 전달한다. 반환된 `texts`를 임베딩하고 `groups`를 `query_groups`로 넘긴다. JSON 검증 실패 시 해당 질문의 오류를 기록하고 같은 프롬프트로 한 번 재시도한다. 계속 실패하면 오류를 보고한다.

**입력 연결** `types = chunks["type"].tolist()`로 만들고 `has_section`은 각 `position.section`을 trim한 뒤 빈 문자열인지 판정한 불리언 배열로 만든다. `scope`는 필터 통과 청크의 정수 행 번호 배열이다. 전체 검색은 `np.arange(len(chunks))`, 문서 제한 검색은 `np.flatnonzero(chunks["document_id"].isin(document_ids).to_numpy())`를 쓴다. `message`가 있는 질문은 이 함수 호출 전에 처리한다.

메모리가 부족하면 `float32`로 저장하고 후보를 배치 단위로 계산한다. 비교 조건마다 동일한 dtype을 사용한다. 위 구현의 전체 배열 복사본은 수 GB를 사용할 수 있다. 가장 큰 데이터는 콘텐츠와 섹션 행렬이며, section은 결합 대상 행만 저장하고 나머지는 콘텐츠 점수로 대체해도 된다.

### 6.1. 검색 결과와 기존 평가 코드 연결

1. 각 조건의 4개 점수 행에서 `best = np.argsort(-row, kind="stable")[:10]`을 계산한다. `found = chunks.iloc[scope[best]].copy()`에 `rank`를 1부터 부여하고 `distance = 1 - row[best]`를 넣는다. `parsed_document_file`은 문서 ID에 `.json`을 붙인 값이다.
2. 검색어별 DataFrame 4개를 기존 `fuse_rankings(rankings, constant=60, top_k=10)[0]`에 전달한다. 쿼리별 top 10과 최종 순위는 모두 저장한다.
3. 3.1절의 context 함수에 최종 DataFrame, `rag.context`, `project_root=ROOT`를 넘긴다. 검색 모듈 분리 버전은 `build_ranked_context`가 인용 ID를 할당한다. 문서 메타데이터, 청크 원문, 이미지 전달 여부는 기존 코드에 맡긴다.
4. 조건마다 질문별 레코드를 작성한다. 필수 키는 `question_id`, `status`, `retrieved_chunks`, `context`다. 정상 레코드는 `status="completed"`, `retrieved_chunks=found.to_dict("records")`, `context={"content": context.content, "sources": context.sources}`를 사용한다. 빈 검색은 동일한 스키마의 빈 DataFrame으로 context를 만든다.
5. `document_table = pd.DataFrame(documents).set_index("document_id", drop=False)`를 만든다. `src.evaluation.retrieval.evaluate_retrieval(questions, pd.DataFrame(runs), document_table, ks=(10,))`으로 채점한다. 결과는 문항별 딕셔너리 목록이다.

### 6.2. 검증 항목

- **벡터 정합성** 모든 행의 norm이 1인지, 실제로 연결한 문서·쿼리 벡터가 3,077차원인지 확인한다. 대표 후보와 4개 질의를 뽑아 직접 계산한 cosine과 6절의 점수가 일치하는지 `np.testing.assert_allclose`로 확인한다. float64는 절대오차 $10^{-10}$, float32는 $10^{-5}$를 기준으로 한다.
- **조건 분리** B와 C, D와 E는 원 질문에서 점수가 같아야 한다. 타입 신호가 없는 생성 쿼리도 같다. B와 D는 본문·이미지 점수가 같다. C와 E에서도 본문·이미지 점수는 같다.
- **그룹 처리** 원 질문, 빈 그룹, 단일 그룹, 복수 그룹을 확인한다. 모든 쿼리에서 $p_{j,0}=p_{j,4}$여야 한다. 중복 그룹, 잘못된 그룹 ID, 빈 검색어는 검증 오류로 처리한다.
- **기준선** 새 프롬프트로 측정한 A를 비교 기준으로 사용한다. 기존 #35의 Recall 65.5%, Precision 8.8%, 근거 27/43은 구버전 입력에서의 기록이다. 구버전 캐시로 재현할 경우에만 이 수치를 확인한다.

- **누락 처리** Q28은 정답 근거가 없어 Recall 평균에서 빠진다. 나머지 29문항의 평가가 모두 존재하는지 확인한다. 실행 오류가 생긴 문항은 원인을 해결한 뒤 전체 조건을 동일한 입력으로 다시 평가한다.

## 7. 평가 및 결과 보고

### 7.1. 주 지표

Context Recall은 질문마다 필수 근거 그룹 중 최종 context로 전달된 그룹의 비율을 계산한 후 평균한다. 한 근거 그룹 안의 여러 대안 중 하나만 충족해도 해당 그룹을 찾은 것으로 본다. [6]

$$
R=\frac{1}{29}\sum_{a=1}^{29}\frac{h_a}{g_a}
$$

$g_a$는 질문 $a$의 필수 근거 그룹 수, $h_a$는 전달한 그룹 수다. 전체 확보 근거 수 27/43과 평균 Recall 65.5%는 서로 다른 지표다. Context Precision은 전달된 출처 중 관련 출처의 비율이며, 기존 평가 함수가 반환한 유효 문항만 평균한다.

### 7.2. 저장할 결과

| 파일 | 필수 내용 |
| --- | --- |
| `manifest.json` | Git 커밋, 데이터·질문 해시, 모델, 프롬프트, 캐시 출처, 조건별 설정과 비용 |
| `summary.csv` | 조건, 평균 Recall·Precision, 모든 근거 확보 문항 수, 확보 그룹 수, A 대비 신규·손실 수 |
| `per_question.csv` | 조건, 질문 ID, Recall, Precision, 문서 필터 결과, 최종 청크 ID |
| `evidence_changes.csv` | 질문 ID, 근거 그룹 번호, 근거 타입, A~E별 확보 여부와 신규·손실 표시 |
| `rank_trace.jsonl` | 조건, 질문 ID, 쿼리 번호, 검색어, target_groups, $p_j$, top 10 및 점수, 정답 블록 순위, 최종 순위 |
| `report.md` | 결과표와 조건 간 차이, 대표 성공·실패 사례, 실행 시간, 추가 임베딩 건수와 토큰 수 |

평가 함수가 반환한 `evidence_groups`의 `group`과 `context_covered`를 사용해 `(question_id, group)`별로 비교한다. 한 그룹이 여러 청크로 충족돼도 한 번만 센다. 타입별 요약은 정답 JSON의 참조 블록을 문서에서 조회해 집계한다. 대안의 타입이 섞인 그룹은 별도로 표시한다.

### 7.3. 해석 순서

1. **C−B**에서 일정표·도식의 쿼리별 순위가 올라갔는지 확인한다. 정답 블록과 10위 후보의 점수 차이를 함께 기록한다. 선택한 그룹이 정답 타입을 포함했는지 기록한다. 본문과 이미지의 근거 확보 및 손실은 각각 집계한다. 두 타입에 동일한 가산점을 주는 설계가 실제로 도움이 됐는지 확인한다.
2. **D−B와 E−C**에서 centering이 정답 순위를 바꿨는지 확인한다. 표가 많은 문서에서는 같은 타입 내 순위도 본다. 일정표가 하나인 문서에서는 전체 순위가 더 유용하다.
3. **E−A**에서 실제 최종 근거 확보와 손실을 확인한다. 특히 Q17은 도식 `F068-b0067`과 일정표 `F068-b0071`을 모두 찾아야 한다. Q18의 일정표 `F032-b0118`과 기존에 찾던 Q20의 도식 `F024-b0203`도 확인한다.
4. 문서 필터 밖의 정답, 쿼리별 top 10 밖의 정답, 최종 10개에 남지 못한 정답, context에 전달되지 않은 정답을 구분한다. 정답 블록 순위는 평가 단계에만 계산한다.
5. A보다 Recall이 높고 기존 근거 손실이 없는 조건을 우선한다. 동률이면 모든 근거를 확보한 문항 수, Precision, 비용 순으로 비교한다. 개선이 없으면 A를 유지하고 실패 원인을 보고한다.

**프롬프트만의 효과를 확인할 때** #35의 원본 쿼리 캐시가 있으면 같은 문서 범위와 기존 점수식으로 A를 한 번 더 계산한다. 이 값과 새 프롬프트의 A를 비교하면 쿼리 재작성 변화의 영향을 볼 수 있다. 타입 가산점 효과는 C−B와 E−D에서 확인한다.

**결론 작성 기준** 29문항에서 한 문항의 Recall이 0에서 1로 바뀌면 평균은 약 3.45%p 오른다. 몇 개의 질문에 결과가 집중되는지 반드시 적는다. 이번 30문항은 탐색용이다. 최종 후보를 고정한 뒤 별도 질문 세트로 재검증해야 일반화 가능성을 판단할 수 있다.

## 8. 참고 자료

- **[1] 팀 실험 #35** — 기준선, 메타데이터 입력 형식, 캐시, 검색 평가 코드, 근거별 결과를 확인할 수 있다. [블록 메타데이터 실험 노트북 · c8a2124](https://github.com/auranova1125/token_wo_sasageyo_RAG/blob/c8a2124f2000ab3b3a62df038a8ae272154a846b/notebooks/experiments/block_metadata/rag-v2_1-block-embedding.ipynb)
- **[2] Li et al., ICLR 2025** — 문서 필드별 표현과 쿼리에 따른 가중치 조절을 연구했다. 이 보고서의 3,077차원 구성과 타입 가산점은 프로젝트용 설계다. [Multi-Field Adaptive Retrieval](https://proceedings.iclr.cc/paper_files/paper/2025/hash/fc657b7fd7b9aaa462f2ef9f0362b273-Abstract-Conference.html)
- **[3] Mu, Bhat & Viswanath, 2018** — 단어 임베딩에서 평균과 주요 방향을 제거하는 후처리를 제안했다. [All-but-the-Top](https://arxiv.org/abs/1702.01417)
- **[4] Su et al., 2021** — 문장 임베딩의 비등방성을 줄이기 위한 whitening을 연구했다. 이번 실험은 타입별 평균의 부분 제거만 검증한다. [Whitening Sentence Representations for Better Semantics and Faster Retrieval](https://arxiv.org/abs/2103.15316)
- **[5] 팀 Multi-query 구현** — 기존 프롬프트와 쿼리 생성 규칙. [프롬프트](https://github.com/auranova1125/token_wo_sasageyo_RAG/blob/c8a2124f2000ab3b3a62df038a8ae272154a846b/src/rag/multi_query_prompts.py) · [검색 구현](https://github.com/auranova1125/token_wo_sasageyo_RAG/blob/c8a2124f2000ab3b3a62df038a8ae272154a846b/src/rag/multi_query.py)
- **[6] 팀 평가 기준** — 필수 근거와 Context Recall·Precision의 정의. [평가 질문](https://github.com/auranova1125/token_wo_sasageyo_RAG/blob/c8a2124f2000ab3b3a62df038a8ae272154a846b/evaluation/questions.md) · [지표 정의](https://github.com/auranova1125/token_wo_sasageyo_RAG/blob/c8a2124f2000ab3b3a62df038a8ae272154a846b/evaluation/METRICS_GUIDE.md)

---

## 부록 A. 계산식 수정 — 길이 정규화 복원

**2026년 12월 30일 추가.** 1~8절은 처음 설계 그대로다. 이 부록은 A~E를 실행한 뒤 5.4~5.6절의 계산식에서 바꾼 부분과 그 결과를 기록한다. 기호는 5.1절을 따른다.

### A.1. 무엇이 달라졌나

A와 B는 콘텐츠와 섹션을 같은 2:1 비율로 쓴다. 다른 것은 **무엇으로 나누는가**이다. B의 점수(5.6절에서 $\beta=0$)는 다음과 같이 쓸 수 있다.

$$
F^{B}_{ji}=\tfrac23q_j^\top\tilde c_i+\tfrac13q_j^\top s_i
=\frac{q_j^\top(\tilde c_i+0.5s_i)}{1.5}
$$

A처럼 합친 벡터의 길이를 1로 맞추면 분모가 블록마다 달라진다.

$$
q_j^\top\operatorname{norm}(\tilde c_i+0.5s_i)
=\frac{q_j^\top(\tilde c_i+0.5s_i)}{\|\tilde c_i+0.5s_i\|_2}
=\kappa_i\,F^{B}_{ji},
\qquad
\kappa_i=\frac{1.5}{\|\tilde c_i+0.5s_i\|_2}
$$

$\tilde c_i$와 $s_i$는 단위 벡터이므로 $\kappa_i$는 두 벡터의 유사도만으로 정해진다.

$$
\|\tilde c_i+0.5s_i\|_2^2=1+0.25+\tilde c_i^\top s_i
\quad\Longrightarrow\quad
\kappa_i=\frac{1.5}{\sqrt{1.25+\tilde c_i^\top s_i}}
$$

- **본문·이미지·섹션이 없는 표:** 5.4절에서 $s_i=\tilde c_i$로 채우므로 $\tilde c_i^\top s_i=1$이고 $\kappa_i=1$이다. 점수가 바뀌지 않는다.
- **섹션이 있는 표·일정표·도식:** $\tilde c_i^\top s_i<1$이므로 $\kappa_i>1$이다. 콘텐츠와 섹션이 덜 비슷할수록 커지고, $\tilde c_i^\top s_i=0$이면 1.342다.

전체 인덱스에서 계산한 값이다($\lambda=0$).

| 타입 | 청크 수 | $c_i^\top s_i$ 평균 | $\kappa_i$ 평균 | $\kappa_i$ 범위 |
| --- | ---: | ---: | ---: | ---: |
| 표 | 9,338 | 0.520 | 1.129 | 1.047~1.295 |
| 일정표 | 56 | 0.448 | 1.152 | 1.115~1.200 |
| 도식 | 85 | 0.392 | 1.171 | 1.103~1.231 |
| 본문·이미지 | — | 1 | 1 | 1 |

A의 식도 $s_i$ 자리에 $m_i$가 들어갈 뿐 구조가 같다. 따라서 A에서 B로 바꾸면 표·일정표·도식의 점수에서만 $\kappa_i$가 사라진다. 점수가 양수일 때, 표 $i$와 본문 $k$의 순위는 다음 구간에서 뒤집힌다.

$$
F^{B}_{ji}<F^{B}_{jk}<\kappa_iF^{B}_{ji}
$$

**계산 예시** $q^\top c=0.42$, $q^\top s=0.30$, $c^\top s=0.52$인 표와 점수가 0.40인 본문을 비교한다. 설명을 위한 숫자다. $F^B=(0.42+0.15)/1.5=0.380$이라 본문보다 낮다. $\kappa=1.5/\sqrt{1.77}=1.127$을 곱하면 0.428이라 본문보다 높다.

### A.2. 수정한 식

섹션이 있는 표·일정표·도식은 콘텐츠와 섹션을 합친 뒤 길이를 1로 맞춘다. 나머지는 $u_i=\tilde c_i$다.

$$
u_i=\operatorname{norm}(\tilde c_i+0.5s_i),\qquad
F'_{ji}=q_j^\top u_i+\beta p_{j,t(i)}
$$

각 필드가 점수에 얼마나 기여했는지는 그대로 나눠 볼 수 있다.

$$
F'_{ji}=\underbrace{\tfrac23\kappa_i\,q_j^\top\tilde c_i}_{\text{Content}}
+\underbrace{\tfrac13\kappa_i\,q_j^\top s_i}_{\text{Section}}
+\underbrace{\beta p_{j,t(i)}}_{\text{Type}}
$$

cosine 검색으로 구현할 때는 콘텐츠와 섹션을 합친 1,536차원에 타입 5차원을 붙인다.

$$
v'_i=\frac1{\sqrt2}\begin{bmatrix}u_i\\e_i\end{bmatrix}\in\mathbb R^{1541},
\qquad
q''_j=\operatorname{norm}\begin{bmatrix}q_j\\\beta p_j\end{bmatrix},
\qquad
S(q''_j,v'_i)=\frac{F'_{ji}}{\sqrt2\sqrt{1+\beta^2\|p_j\|_2^2}}
$$

분모는 한 검색어 안에서 모두 같으므로 $F'$를 정렬한 순위와 cosine 순위가 같다. 3,077차원 구조를 유지한 채 콘텐츠와 섹션 필드에 $\kappa_i$를 곱하면 블록 벡터의 길이가 $\sqrt{2\kappa_i^2+1}$로 블록마다 달라진다. 이를 다시 정규화하면 $F'$와 순위가 달라지므로 1,541차원을 쓴다. 대신 저장된 벡터에서 콘텐츠와 섹션을 따로 복원할 수는 없다.

6절 코드에서 바뀌는 부분은 다음과 같다. `eligible`은 섹션이 있는 표·일정표·도식이다.

```python
joined = content.copy()                      # content: 평균 제거까지 끝난 단위 벡터
joined[eligible] = normalize_rows(content[eligible] + 0.5 * section[eligible])
numerator = queries @ joined.T + beta * type_scores
denominator = np.sqrt(2 * (1 + beta**2 * (p * p).sum(axis=1)))
scores = numerator / denominator[:, None]
```

### A.3. 검산

질문 30개의 후보 청크에서 확인했다. 앞의 두 줄은 후보 전체를, 마지막 줄은 질문마다 최대 120개를 비교했다.

| 확인한 것 | 가장 큰 차이 |
| --- | ---: |
| $\kappa_iF^B_{ji}$와 $q_j^\top u_i$ | $7\times10^{-16}$ |
| $1.5/\|\tilde c_i+0.5s_i\|_2$와 $1.5/\sqrt{1.25+\tilde c_i^\top s_i}$ | $4\times10^{-16}$ |
| 1,541차원으로 직접 계산한 cosine과 위의 식 ($\beta=0.2$) | $6\times10^{-16}$ |

### A.4. 결과

검색어, 문서 필터, 순위 통합(RRF 상수 60)은 본 실험과 같다. $k=30$은 검색어마다 30개를 뽑아 합친 30개로 잰 값이다. Recall은 29문항, Hit는 28문항 평균이다.

**평균 제거 안 함 ($\lambda=0$)**

| $\beta$ | Recall@10 처음 식 | Recall@10 수정한 식 | Recall@30 처음 식 | Recall@30 수정한 식 | Hit@30 처음 식 | Hit@30 수정한 식 | 수정한 식이 찾은 근거 (새로/잃음, $k=10$) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 0 | 58.6% | 63.8% | 70.7% | 82.8% | 75.0% | 85.7% | 27 (+0 / −0) |
| 0.05 | 56.9% | 63.8% | 72.4% | 81.0% | 75.0% | 82.1% | 27 (+0 / −0) |
| 0.1 | 56.9% | 67.2% | 72.4% | 81.0% | 71.4% | 82.1% | 28 (+1 / −0) |
| 0.15 | 62.1% | 67.2% | 74.1% | 77.6% | 71.4% | 75.0% | 28 (+1 / −0) |
| 0.2 | 65.5% | 67.2% | 72.4% | 77.6% | 67.9% | 75.0% | 28 (+2 / −1) |
| 0.3 | 63.8% | 67.2% | 74.1% | 77.6% | 71.4% | 75.0% | 28 (+2 / −1) |
| 0.5 | 63.8% | 67.2% | 74.1% | 77.6% | 71.4% | 75.0% | 28 (+2 / −1) |
| 1 | 63.8% | 67.2% | 74.1% | 77.6% | 71.4% | 75.0% | 28 (+2 / −1) |
| 기준 A | 63.8% | | 82.8% | | 85.7% | | 27 |

**평균 제거 함 ($\lambda=0.25$)**

| $\beta$ | Recall@10 처음 식 | Recall@10 수정한 식 | Hit@30 처음 식 | Hit@30 수정한 식 | 수정한 식이 찾은 근거 (새로/잃음, $k=10$) |
| ---: | ---: | ---: | ---: | ---: | --- |
| 0 | 51.7% | 63.8% | 67.9% | 85.7% | 27 (+0 / −0) |
| 0.05 | 53.4% | 62.1% | 75.0% | 85.7% | 26 (+0 / −1) |
| 0.1 | 53.4% | 63.8% | 71.4% | 78.6% | 27 (+1 / −1) |
| 0.15 | 55.2% | 67.2% | 71.4% | 75.0% | 28 (+2 / −1) |
| 0.2 | 62.1% | 69.0% | 67.9% | 75.0% | 29 (+3 / −1) |
| 0.3 | 62.1% | 69.0% | 67.9% | 75.0% | 29 (+3 / −1) |
| 0.5 | 58.6% | 69.0% | 67.9% | 75.0% | 29 (+3 / −1) |
| 1 | 58.6% | 69.0% | 67.9% | 75.0% | 29 (+3 / −1) |

- **$\beta=0$, $\lambda=0$:** 길이 정규화만 되살리면 Recall@10, Recall@30, Hit@30과 찾은 근거가 모두 A와 같다. A와 남은 차이는 섹션 벡터에 타입 이름이 없다는 것이다. 최종 10개가 순서까지 같은 질문은 3개이고, MRR@30은 A 0.306, 수정한 식 0.328이다.
- **$\lambda=0$, $\beta=0.1$과 $0.15$:** Recall@10이 67.2%로 A보다 높고 $k=10$에서 잃은 근거가 없다. 7.3절 5번의 기준(A보다 Recall이 높고 기존 근거 손실이 없음)을 충족한다. 새로 찾은 근거는 Q18의 일정표 1개다. Hit@30은 각각 82.1%, 75.0%로 A보다 낮다.
- **$\lambda=0.25$, $\beta\ge0.2$:** Recall@10이 69.0%, 찾은 근거가 29개로 가장 높다. Q17·Q18의 일정표와 Q29의 도식을 새로 찾고 Q03의 표를 잃었다. Hit@30은 75.0%다.
- **Hit@30:** 수정한 식은 같은 $\beta$와 $\lambda$에서 모두 처음 식보다 높다. $\beta$를 키우면 수정한 식에서도 내려간다. $\lambda=0$, $\beta\ge0.15$에서 30위 밖으로 나간 근거는 Q03 표, Q09 표, Q25 본문이다. Q03과 Q25는 정답 타입을 고른 검색어가 없었다.

**해석할 때 주의할 점** 결과를 본 뒤 계산식을 고치고, 같은 30문항에서 16가지 조합을 비교했다. 질문 1개가 바뀌면 Recall은 약 3.4%p, Hit는 약 3.6%p 움직인다. 별도 질문 세트로는 확인하지 않았다.

### A.5. Hit@30이 떨어진 두 번째 원인: 순위 통합

A의 30개 안에는 있고 처음 식 $\beta=0.2$의 30개에는 없는 근거는 Q03 표, Q09 표, Q10 표, Q25 본문, Q29 도식이다. 다섯 근거 모두 검색어 하나에서는 30위 안(21, 6, 14, 3, 2위)이고, 나머지 세 검색어에서는 30위 밖이다. 순위 통합 점수는 30위 안에 든 목록마다 더해진다. $r_j$는 검색어 $j$에서의 순위다.

$$
\operatorname{RRF}(i)=\sum_{j:\,r_j(i)\le 30}\frac1{60+r_j(i)},\qquad
\frac1{60+1}=0.0164\;<\;\frac2{60+30}=0.0222
$$

목록 하나에서 1위인 청크도 목록 두 개에서 30위인 청크보다 점수가 낮다. 검색어 3개 중 정답 타입을 고른 검색어가 적을수록 정답이 나온 목록 수도 적었다. 처음 식 $\beta=0.2$에서 정답 타입을 고른 검색어가 3개인 근거는 평균 3.75개 목록에, 0개인 근거는 1.33개 목록에 나왔다.

### A.6. 타입을 고르는 프롬프트 비교

수정한 식, $\lambda=0$, $\beta=0.1$로 고정했다. 검색어 문장은 v3와 같고 타입만 다시 골랐다. 목표는 실행 전에 Recall@10 67.2% 이상, Hit@30 85.7% 이상으로 정했다. 타입 정확도는 고른 $p$ 중 정답 타입에 준 비율이다. 본문과 이미지의 $p$는 모든 방법에서 같다.

| 방법 | 타입 정확도 | Recall@10 | Recall@30 | Hit@30 | 찾은 근거 ($k=10$) |
| --- | ---: | ---: | ---: | ---: | ---: |
| A (타입 안 씀) | — | 63.8% | 82.8% | 85.7% | 27 |
| v3 | 48.8% | 67.2% | 81.0% | 82.1% | 28 |
| 대조군: v3의 타입 규칙으로 따로 물음 (3번) | 42.9~50.6% | 60.3~67.2% | 79.3~81.0% | 78.6~82.1% | 24~28 |
| 1. 확신할 때만 고름 | 51.2% | 63.8% | 81.0% | 82.1% | 26 |
| 2. 답의 모양을 먼저 적고 고름 | 43.5% | 67.2% | 75.9% | 75.0% | 27 |
| 3. 그룹마다 0~1의 값을 매겨 $p$로 씀 | 47.9% | 62.1% | 81.0% | 82.1% | 26 |
| 4. 후보 문서의 목차를 함께 줌 | 60.7% | 63.8% | 84.5% | 85.7% | 26 |
| 5. 구분 기준과 예시를 넣음 (3번) | 45.2~60.1% | 63.8~70.7% | 75.9~81.0% | 75.0~82.1% | 26~29 |
| 6. 대조군 3번을 투표 | 47.6% | 63.8% | 81.0% | 82.1% | 26 |
| 4와 5를 합침 | 67.9% | 63.8% | 84.5% | 85.7% | 26 |

- 두 목표를 함께 넘은 방법은 없다.
- 같은 프롬프트를 3번 실행했을 때 Recall@10은 최대 6.9%p 달라졌다. 5번의 70.7%는 첫 실행에서만 나왔고, 다시 한 두 번은 63.8%였다.
- 3번 방법은 5.5절의 규칙 6(점수와 확률을 출력하지 않음)과 다르게 LLM이 값을 매긴다.

**질문마다 타입을 한 번만 고르는 프롬프트(v4)**도 시험했다. 세 검색어가 같은 타입을 쓴다. 수정한 식 $\beta=0.1$에서 Recall@10은 67.2%에서 60.3%로, Hit@30은 82.1%에서 71.4%로 내려갔다. 타입을 쓰지 않는 A도 63.8%에서 58.6%로 내려갔다. 정답 타입을 고른 검색어가 하나도 없는 근거는 37개 중 6개에서 13개로 늘었다. 타입 정확도는 48.8%와 50.0%다.

계산 코드와 자세한 표는 `notebooks/experiments/block_metadata/rag-v2_1-section-embedding.ipynb`의 10장에, 프롬프트 전문은 같은 폴더의 `type_selection.py`에 있다.

### A.7. 최종 조건 (C 개선안)

수정한 식에서 $\lambda=0$, $\beta=0.1$로 정하고 검색 방안 세 가지(사업명 빼기, 비교 질문 나누기, 요구사항 번호 우선)를 더했다. Recall@10은 89.7%, Recall@30은 93.1%, Hit@30은 92.9%이고 필수 근거 43개 중 38개를 찾았다. 조건, 결과, 한계와 `src` 적용 방법은 [실험 보고서](experiments/rag-v2_1-section-embedding.md)에 있다.

`src`에서는 1,541차원 벡터를 저장하지 않는다. DB에는 $u_i$만 저장하고 $\beta p_{j,t(i)}$는 검색할 때 더한다. 한 검색어 안에서 가산점이 같은 청크끼리는 순서가 바뀌지 않으므로, 가산점을 받는 타입과 나머지에서 각각 상위 $k$개를 찾아 합치면 $F'$로 전체를 정렬한 상위 $k$개와 같다.
