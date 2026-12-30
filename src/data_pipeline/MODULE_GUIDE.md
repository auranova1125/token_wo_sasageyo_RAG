# data_pipeline 모듈 가이드

파싱된 RFP JSON을 검증하고, 검색용 청크와 임베딩을 생성해 Chroma에 저장한다.
입력은 JSON 파일 또는 문서별 JSON을 담은 디렉터리이며, 처리 결과는 청크 DataFrame과 DB 저장 경로다.
파서가 추출·변환한 콘텐츠와 메타데이터, 파싱 중 생성된 이미지 캡션을 입력으로 사용한다.
데이터 폴더와 파일 참조 규칙은 [데이터 경로 규격](../../docs/guides/data_layout.md)을 따른다.

## 모듈과 함수

| 모듈 | 주요 정의·함수 | 역할과 입출력 |
| --- | --- | --- |
| `__main__.py` | `main(argv=None)`, `prepare_data()`, `print_chunk(chunk)` | `run` 적재와 `show-chunk` 조회를 구분하는 CLI. 조회 결과는 원문 줄바꿈을 유지해 표시 |
| `config.py` | `load_config(path, *, project_root)` | YAML을 읽고 경로·설정을 검증해 `PipelineConfig` 반환 |
| `../common/schemas.py` | `ParsedDocument`, `ParsedBlock`, `PositionInfo`, `DocumentMetadata`, `BlockType` | 파싱·데이터 준비·RAG의 공유 문서 형식 |
| `schemas.py` | `Chunk`, `StoredChunk`, `PipelineResult` | 처리·조회 행, 반환 결과의 형식 정의 |
| `document_input.py` | `load_documents(path)`, `validate_document(data)`, `validate_image_filename(filename)` | 파일·디렉터리에서 `list[ParsedDocument]` 로딩, 문서 규격·ID 중복·이미지 파일명 검증 |
| `chunking.py` | `chunk_document(document, *, chunk_size, chunk_overlap)` | 문서의 블록을 청크 DataFrame으로 변환 |
| `embedding.py` | `build_embedding_text(chunk)`, `embed_chunks(chunks, config)` | 임베딩 입력 구성과 배치 처리. 공통 임베딩 함수를 호출해 청크 DataFrame에 입력 문자열·벡터 추가 |
| `storage.py` | `select_storage_chunks(chunks)`, `save_chunks(chunks, config)`, `read_chunks(config, *, document_ids=None, chunk_ids=None, limit=20)` | 문서별 교체 저장과 문서·청크 ID로 본문·메타데이터 조회 |
| `storage.py` | `decode_chunk_metadata(metadata)` | 저장된 중첩 JSON 필드를 dict로 복원. DB 조회와 RAG 검색에서 공유 |
| `pipeline.py` | `run_pipeline(config)` | 입력·청킹·임베딩·저장을 순서대로 실행해 `PipelineResult` 반환 |

`PipelineConfig`는 입력 경로와 `ChunkingConfig`, `EmbeddingConfig`, `StorageConfig`로 구성한다.
각 처리 모듈은 전달받은 설정을 사용한다.
`src/data_pipeline/__main__.py`와 `notebooks/baseline/data_pipeline.ipynb`는 독립 실행 진입점으로서 같은 모듈 함수를 호출한다.
데이터 준비는 별도 사전 작업이며, 루트 `main.py`는 RAG용으로 둔다.
문자열 목록의 임베딩 요청은 `src/common/embedding.py`의 `embed_texts()`를 사용한다.
로그 설정·기록·조회는 `src/common/logging_utils.py`를 사용한다.
공통 기능은 [common 가이드](../common/MODULE_GUIDE.md), 저장 결과를 사용하는 질의응답은 [rag 가이드](../rag/MODULE_GUIDE.md)를 참고한다.

## 실행과 설정

```text
src/data_pipeline/__main__.py run / notebooks/baseline/data_pipeline.ipynb
  ├─ load_dotenv(project_root / ".env", override=False)
  ├─ configure_logging(log_path, logger_name="src.data_pipeline")
  ├─ load_config(config_path, project_root=project_root)
  └─ run_pipeline(config)
       ├─ load_documents(config.input_path)
       ├─ 문서별 chunk_document(...) → 청크 DataFrame 결합
       ├─ embed_chunks(chunks, config.embedding)
       ├─ save_chunks(chunks, config.storage)
       └─ PipelineResult(chunks, index_path)
```

프로젝트 루트에서 실행한다. `OPENAI_API_KEY`는 실행 환경 또는 루트 `.env`에 설정한다.
적재 CLI와 노트북은 `.env`를 읽으며 이미 설정된 환경변수는 덮어쓰지 않는다.

```bash
uv run --locked python -m src.data_pipeline run
```

청크를 조회할 때는 별도 서브커맨드를 사용한다. API 키 없이 설정·DB만 읽으며 임베딩·저장 파이프라인은 실행하지 않는다.

```bash
uv run --locked python -m src.data_pipeline show-chunk <청크ID>
```

`show-chunk`는 `load_config()` → `read_chunks(config.storage, chunk_ids=[...])` → `print_chunk()` 순서로 동작한다. 원문·임베딩 입력의 글자 수와 저장된 모델 기준 임베딩 토큰 수를 표시한다. 글자 수는 공백·줄바꿈을 포함하는 `len()` 기준이며 텍스트 청크 크기와 같다. 두 본문이 정확히 같으면 한 번만 표시하고, 다르면 구분해서 표시한다. 이미지의 원문은 파일명, 임베딩 입력은 생성 캡션이다. ID가 없으면 안내 후 종료 코드 1로 끝난다. `run` 또는 `show-chunk` 없이 실행하면 사용법만 표시한다.

설정 파일은 루트 `configs/` 바로 아래의 `data_pipeline.yaml`이다.
입력 경로와 DB 저장 경로가 상대 경로이면 프로젝트 루트를 기준으로 해석한다.

```yaml
input_path: data/parsed

chunking:
  chunk_size: 500
  chunk_overlap: 50
  table_max_chars: 3000

embedding:
  model: text-embedding-3-small
  batch_size: 32
  section_weight: 0.5

storage:
  persist_directory: data/vector_store_500_section_table3000
  collection_name: rfp_chunks
  distance_metric: cosine
```

`chunk_size`와 `batch_size`는 양수이며, `chunk_overlap`은 0 이상 `chunk_size` 미만이다.
`persist_directory`는 Chroma DB 디렉터리, `collection_name`은 그 안의 컬렉션 이름이다.
`distance_metric`은 검색 인덱스의 거리 기준으로 `cosine`, `l2`, `ip`를 허용한다. 베이스라인은 `cosine`이다.
컬렉션 생성 시 HNSW `space`에 명시적으로 적용하며, 기존 컬렉션의 실제 값과 다르면 저장 전에 중단한다.
임베딩 벡터 생성에는 거리 기준이 사용되지 않는다.
설정 검증에서는 DB를 생성하지 않는다. 합성 예시 JSON은 Git으로 공유하며, 실제 데이터와 생성된 DB는 추적에서 제외한다. DB는 적재 실행으로 생성하거나 별도로 준비한다.
기본 설정은 실제 문서의 파싱 결과 전체를 읽어 `data/vector_store_500_section_table3000/`에 저장한다. 특정 문서만 처리할 때는 `data/parsed/{document_id}.json`처럼 파일 경로를 지정한다.

## 입력 문서

`document_id`는 `F000`~`F099` 범위이며, 파싱 JSON 파일명은 `{document_id}.json`이어야 한다.
실제 문서와 ID의 대응은 문서 목록을 기준으로 하며, 입력 검증에서는 ID 범위와 파일명의 일치 여부를 검사한다.
`load_documents()`는 파일 경로를 받으면 문서 한 건을 목록으로 반환한다. 디렉터리 경로를 받으면 하위의 `.json` 파일을 재귀 탐색하고 파일 경로순으로 읽는다. 다른 확장자는 제외하며, 빈 디렉터리나 동일한 `document_id`가 여러 파일에 있으면 오류로 알린다.

선택한 모든 문서를 검증한 다음 청킹·임베딩·저장으로 넘어간다. 잘못된 파일은 `document_load_failed`에 해당 경로와 이유를 기록하고 입력 단계를 중단한다. 따라서 앞서 읽은 문서도 그 실행에서는 임베딩·저장하지 않는다.

| 형식 | 필드 |
| --- | --- |
| `ParsedDocument` | 필수: `document_id`, `source_path`, `metadata`, `blocks` |
| `ParsedBlock` | 필수: `block_id`, `type`, `content` / 선택: `position`, `attributes` |
| `PositionInfo` | 선택: `page_start`, `page_end`, `section`, `image_path` |

- `source_path`: 원본 HWP·PDF 파일의 상대 경로.
- `blocks`: 원본의 읽기 순서대로 배치한 블록 목록.
- `content`: 블록 콘텐츠 문자열. 이미지 블록에는 디렉터리·드라이브가 없는 파일명만 담는다.
- `position`: 페이지 범위와 소속 절. 선택 필드 `image_path`는 유지하되 이미지 로딩·파일명 일치 검증에는 사용하지 않는다. 각 값은 `null`을 허용한다.
- `attributes`: 제목·단위·이미지 캡션 등 부가 정보와 제공된 표 구조를 담는 딕셔너리.

`metadata`는 다음 11개 키가 모두 필요하며 원본 값이 없으면 `null`을 전달한다.

| 필드 | 값이 있을 때의 자료형 |
| --- | --- |
| `notice_id` | 문자열 |
| `notice_round` | 정수 |
| `project_name` | 문자열 |
| `budget` | 정수 |
| `organization` | 기관명 문자열의 목록 |
| `published_date` | 날짜 또는 날짜·시각 문자열 |
| `bid_start_date` | 날짜 또는 날짜·시각 문자열 |
| `bid_end_date` | 날짜 또는 날짜·시각 문자열 |
| `summary` | 문자열 |
| `file_format` | 문자열 |
| `file_name` | 문자열 |

입력 검증은 타입을 자동 변환하지 않는다. 추가 메타데이터와 블록의 서식 정보는 보존한다.
기관이 하나여도 `organization`은 `["기관A"]`로 전달한다. 공동 기관은 `["기관A", "기관B"]`이며,
값이 없으면 `null`을 사용한다. 빈 목록·빈 기관명·문자열 하나로 전달한 값은 허용하지 않는다.
문서 ID·원본 경로·블록 ID는 비어 있을 수 없고, 블록은 하나 이상이며 블록 ID는 문서 내에서 고유해야 한다.
날짜는 `YYYY-MM-DD`, 날짜·시각은 `YYYY-MM-DD HH:MM:SS` 또는 ISO 8601의 `T` 구분 형식으로 전달하며 실제 값도 검사한다.
날짜 필드의 반환 타입은 문자열이다.

페이지 번호는 제공된 경우 1 이상이어야 한다. `page_end`에는 `page_start`가 필요하며 시작 페이지 이상이어야 한다.
확인되지 않은 페이지는 `null` 또는 생략으로 표현한다. 참조된 원본·이미지 파일의 존재 여부는 검사하지 않는다.

이미지는 유효한 파일명인 `content`와 `attributes["generated_image_caption"]` 문자열이 필요하다.
캡션이 빈 문자열(`""`)이면 점·빈 여백·로고처럼 의도적으로 제외한 이미지로 보고 청크를 만들지 않는다. 캡션 누락·`null`·공백뿐인 문자열은 오류다.
파일명 규격과 캡션 오류는 입력 단계에서 기록하고 원본 블록을 유지한다.
임베딩 단계에서도 같은 파일명 검증 함수를 사용하며 잘못된 행의 API 요청은 건너뛴다.
이 단계에서는 이미지 루트와 경로를 조합하거나 실제 이미지 파일을 읽지 않는다.

## 청킹과 임베딩

| 블록 타입 | 청킹 규칙 | 임베딩 입력 |
| --- | --- | --- |
| `text` | 블록 안에서 `RecursiveCharacterTextSplitter`로 문자 수 기준 분할 | 청크의 `content` |
| `table` | 블록 하나를 청크 하나로 유지 | 표의 `content` |
| `schedule` | 블록 하나를 청크 하나로 유지 | 업무·시간 헤더와 `■` 표시·일정 설명을 포함한 일정표 |
| `diagram` | 블록 하나를 청크 하나로 유지 | 조직도·흐름도의 관계를 표현한 Mermaid `flowchart TD` |
| `image` | 블록 하나를 청크 하나로 유지 | `attributes["generated_image_caption"]` |
| `cover` | 청크 생성 제외 | 없음 |
| `toc` | 청크 생성 제외 | 없음 |

서로 다른 블록의 콘텐츠를 합치지 않는다. 텍스트에는 `chunk_size`와 중첩 목표인 `chunk_overlap`을 적용한다.
공백뿐인 텍스트 블록이나 분할 조각, 캡션이 빈 문자열인 이미지는 로그를 남기고 제외한다. 일정표·도식·이미지는 블록 전체를 유지한다. 일반 표는 `chunking.table_max_chars`(기본 3,000자)를 넘으면 셀 격자를 기준으로 행을 나누고 헤더를 반복한다. 요구사항과 병합 셀의 경계를 우선하며 각 조각에 원본 행 범위를 보존한다. `null`은 분할을 끈다.
일정표와 도식은 파싱 단계에서 서식의 의미를 `content`에 표현하므로 원시 셀·색·테두리를 필수로 전달하지 않는다.
제공된 부가 정보는 그대로 보존하며 파이프라인에서 서식을 재해석하거나 Mermaid를 생성하지 않는다.
표지·목차는 원본 파싱 JSON에 보존된다.

임베딩 모델은 설정의 `model`을 사용한다. API 입력은 앞뒤 공백을 제거한 문자열이며 이미지 파일명 대신 캡션을 사용한다.
원문 `content`와 분할 전 임베딩 본문 `embedding_text`를 각각 보존한다.
개별 API 입력의 상한은 8,192토큰이다. 이 한도를 넘는 `table`은 행 단위로 묶고, 한 행이 너무 길면 문자 경계에서 나눈다. 구간을 순서대로 연결하면 `embedding_text`가 복원된다.
요청은 구간 수와 토큰 합계를 기준으로 묶는다. `batch_size`는 청크가 아닌 API 입력 개수에 적용된다.
긴 표의 구간별 벡터를 각 구간의 토큰 수로 가중 평균한 뒤 단위 벡터로 정규화한다. 청크 ID와 표 전체 원문을 유지하고 벡터 하나만 저장한다. 검색 시 답변 컨텍스트는 `content` 전체를 사용한다.
`embedding.section_weight`가 0보다 크면 섹션이 있는 표·일정표·도식의 벡터에 섹션 경로(`position.section`)의 벡터를 섞는다. 두 벡터의 길이를 1로 맞추고 `1 : section_weight`로 더한 뒤 다시 길이를 1로 맞춘다. 같은 섹션 경로는 한 번만 요청한다. 본문·이미지와 섹션이 없는 블록은 내용 벡터를 그대로 쓴다. `embedding_text`에는 섹션 경로를 넣지 않는다. 섹션 경로의 임베딩에 실패하면 그 섹션을 쓰는 청크의 `embedding`을 `None`으로 둔다. 생략하거나 0이면 섞지 않는다.
빈 입력·표 이외의 토큰 초과·요청 실패·유효하지 않은 응답은 로그를 남기고 해당 행의 `embedding`을 `None`으로 유지한다. 표의 일부 구간만 실패해도 해당 문서의 교체를 보류한다.
API 응답마다 `token_usage`에 모델·배치 입력 개수(`input_count`)·입력 및 합계 토큰 수를 기록한다. 이 값은 배치 전체의 실제 API 사용량이며 청크별로 배분하지 않는다. 응답을 받은 뒤 벡터 검증이나 저장에 실패해도 사용량은 남는다. 응답에 사용량이 없으면 `usage=null`로 기록하며, 입력 길이 검사에 사용하는 로컬 토큰 수와 구분한다.

## 청크와 반환 결과

청킹 이후에는 청크 한 개를 DataFrame의 한 행으로 유지하고 같은 행에 임베딩 결과를 추가한다.

| 필드 | 의미 |
| --- | --- |
| `chunk_id` | 문서 ID·블록 ID·타입·블록 내 순번·콘텐츠를 직렬화한 SHA-256의 앞 16자리 16진수 |
| `document_id`, `block_id` | 원본 문서와 블록의 식별자 |
| `sequence_in_block` | 블록 안에서 0부터 시작하는 청크 순번 |
| `type`, `content` | 블록 타입과 원래 청크 콘텐츠 |
| `source_path` | 원본 문서 경로 |
| `metadata`, `position`, `attributes` | 문서 메타데이터와 블록 위치·서식. 셀 안의 딕셔너리로 보존 |
| `parsed_document_sha256` | 입력 파싱 JSON 내용의 해시 |
| `chunk_size`, `chunk_overlap` | 청크 생성에 사용한 설정 |
| `embedding_text` | 분할 전 임베딩 본문. 입력 구성에 실패하면 `None` |
| `embedding` | 임베딩 벡터. 실패하면 `None` |
| `embedding_model` | 임베딩에 사용한 모델명 |
| `library_versions` | Python과 주요 라이브러리 버전을 담은 JSON 문자열 |
| `section_weight` | 섞은 섹션 벡터의 비율. 섞지 않으면 컬럼이 없음 |

`run_pipeline()`의 반환 형식은 `PipelineResult`다.

| 필드 | 타입 | 의미 |
| --- | --- | --- |
| `chunks` | `pd.DataFrame` | 실패한 행과 저장 보류 문서도 포함한 전체 청크·임베딩 결과 |
| `index_path` | `Path \| None` | 이번 실행에서 한 문서 이상 저장한 DB 경로. 저장한 문서가 없으면 `None` |

청크가 없으면 컬럼을 갖춘 빈 DataFrame을 반환한다.
`index_path`는 전체 문서의 성공 여부가 아니므로 문서별 저장 결과는 로그에서 확인한다.

## Chroma 저장과 원본 연결

`select_storage_chunks()`는 해당 문서의 모든 청크에 임베딩 입력과 벡터가 있는 문서만 선택한다.
`save_chunks()`는 선택한 문서를 `persist_directory`의 `collection_name`에 저장한다.
저장 대상이 없으면 DB를 생성하거나 변경하지 않는다.

| Chroma 필드 | 저장 값 |
| --- | --- |
| `ids` | `chunk_id` |
| `documents` | `embedding_text` |
| `embeddings` | 생성된 `embedding` 벡터 |
| `metadatas` | 원래 `content`, 식별정보, 원본 참조, 메타데이터·위치·서식, 생성 조건 |

중첩된 `metadata`, `position`, `attributes`는 JSON 문자열로 저장한다.
문서 메타데이터의 11개 필드는 필터용 개별 필드로도 저장하며, `null`이면 필터 값을 제거하고 원래 값은 JSON에 보존한다.
`organization`은 Chroma의 문자열 배열로 저장하므로 `$contains`로 기관 하나를 조회할 수 있다.
Chroma에는 생성된 벡터를 직접 전달하므로 저장 과정에서 임베딩 API를 호출하지 않는다.

`read_chunks(config, *, document_ids=None, chunk_ids=None, limit=20)`는 지정한 ID의 저장 레코드를 DataFrame으로 반환한다. 문서 ID 또는 청크 ID 조건이 하나 이상 필요하며 둘 다 지정하면 교집합을 조회한다. 명시한 목록이 비어 있으면 빈 결과를 반환한다.
조회 결과에는 `StoredChunk`의 필드와 필터용 문서 메타데이터 컬럼이 포함되며 벡터를 읽거나 임베딩 API를 호출하지 않는다.
`metadata`, `position`, `attributes`는 `dict`로 복원한다. `library_versions`는 저장 당시의 JSON 문자열을 유지한다.
지정한 ID 목록이 비어 있거나 일치하는 레코드가 없어도 같은 컬럼의 빈 DataFrame을 반환한다.
DB 누락·중첩 JSON 형식 오류는 예외로 전달하고 새 DB를 생성하지 않는다.
이 복원 규칙은 RAG 검색 결과와 공유하되, RAG는 형식이 잘못된 행을 로그 후 제외하는 실패 정책을 갖는다.
이전 DB의 기관명 문자열은 조회·검색 시 원소 하나의 목록으로 복원한다. 쉼표가 있어도 임의로 나누지 않는다.
이 처리는 DB를 갱신하지 않으므로 기관별 배열 필터가 필요한 기존 데이터는 새 규격으로 재적재해야 한다.

```python
stored = read_chunks(config.storage, chunk_ids=[chunk_id])
```

이 함수는 CLI와 노트북에서 재사용할 수 있다. 조회 DB는 데이터 파이프라인 설정의 `storage`를 사용하므로 RAG 검색 결과의 ID를 조회할 때는 RAG의 `retrieval`과 DB 경로·컬렉션이 일치해야 한다.

교체 범위는 입력 문서다. A를 다시 저장하면 A의 청크를 교체하고 B의 저장본은 유지한다.
새 청크를 저장한 뒤 A의 결과에 남아 있지 않은 이전 청크 ID를 삭제한다.
한 청크라도 임베딩에 실패한 문서는 교체를 보류하고 저장본을 유지한다.
디렉터리를 다시 실행하면 포함된 문서를 다시 임베딩·교체한다. 입력에 없는 문서는 유지하므로 JSON 파일을 삭제하는 것만으로 DB의 해당 문서가 삭제되지는 않는다.

검색 결과의 `document_id`로 `{document_id}.json`을 찾고 `block_id`로 원본 블록을 참조한다.
파일명은 `parsed_document_file`, 원본 HWP·PDF 경로는 `source_path`에 저장한다.
이미지는 `content`의 파일명과 캡션을 함께 보존한다. 실제 경로는 RAG에서 설정·문서 ID·파일명으로 조합한다.

## 오류 처리와 로그

| 상황 | 처리 |
| --- | --- |
| 설정·입력 규격 오류, 청킹 중 예외 | 발생 단계와 오류를 기록하고 예외 전달 |
| 청크 임베딩 입력 오류·요청 실패 | 실패 행을 보존하고 나머지 청크 처리 계속 |
| 문서의 일부 청크 임베딩 실패 | 해당 문서의 저장을 보류하고 다른 문서 처리 계속 |
| 감지한 문서별 DB 쓰기·정리 실패 | 해당 문서의 저장본을 복구하고 다른 문서 처리 계속 |
| DB 복구 실패 | 오류를 기록하고 실행 중단 |
| 컬렉션의 모델·차원 불일치 또는 모델 정보 누락 | 저장 전에 실행 중단 |
| 컬렉션의 섹션 벡터 비율과 설정 불일치 | 저장 전에 실행 중단. 다른 저장 경로를 사용 |
| 컬렉션의 거리 기준과 설정 불일치 | 저장 전에 실행 중단. 기존 컬렉션을 자동으로 변경하지 않음 |

DB 복구는 실행 중 감지한 예외를 대상으로 하며 프로세스 강제 종료까지 보장하지 않는다.

각 모듈은 `log_event()`로 이벤트를 기록한다. `context`에 문서·블록 딕셔너리 또는 청크 행을 전달하면
식별정보만 추출하며, `reason`·토큰 수·처리 건수 등은 추가 필드로 전달한다.
각 진입점은 `configure_logging(log_path, logger_name="src.data_pipeline")`으로 출력을 설정한다.
재실행 시 핸들러를 중복 생성하지 않으며, `src.rag`의 로그 설정과 파일에 영향을 주지 않는다.
설정 로딩의 성공·실패는 `load_config()`가 기록하므로 어느 진입점에서 호출해도 같은 로그를 남긴다.
`read_logs(log_path, *, offset=0, run_id=None)`는 바이트 위치 이후의 이벤트를 DataFrame으로 읽고 지정 시 실행 ID로 필터링한다.

- 파일: `artifacts/logs/data_pipeline.jsonl`에 `INFO` 이상을 JSON 한 줄씩 누적한다.
- 터미널: `WARNING`과 `ERROR`의 이벤트 이름·이유를 짧게 출력한다. 상세 JSON과 traceback은 파일에서 확인한다.
- 공통 필드: 한국 시각 `timestamp`, `run_id`, `level`, `module`, `event`. 기본 CLI와 노트북의 데이터 준비는 `run_id`가 `null`이다. `log_run()` 안에서 호출하면 해당 실행 ID가 기록된다.
- 오류 추적: 해당 이벤트의 문서·블록·청크 ID와 `reason`을 확인한다. 실행 중단은 `pipeline_failed`의 `stage`와 예외 정보로 확인한다.

`pipeline_completed`는 처리 종료를 뜻한다. 개별 문서의 성공·보류는 `storage_document_saved`, `storage_document_deferred` 등의 이벤트로 구분한다.
실행 범위 선택과 오류·저장 결과 확인 절차는 [로그 조회·분석 가이드](../../docs/guides/logging_guide.md)를 참고한다.

## 생성 조건 추적

`chunk_id`는 같은 식별정보·콘텐츠로 다시 청킹하면 동일하게 생성된다. 저장 시 동일 문서의 중복 ID와 다른 문서가 이미 사용하는 ID는 기존 검증으로 보류한다.
`parsed_document_sha256`는 파싱 JSON 객체를 키 순서와 파일 들여쓰기에 영향받지 않는 형식으로 직렬화해 계산한다.
문서 내용 추적에 사용하는 `parsed_document_sha256`는 전체 64자리로 유지하며 청크 ID 단축 대상이 아니다.
이미지 경로·캡션은 해시에 포함하지만 원본 HWP·PDF와 이미지 파일 자체의 바이트는 해싱하지 않는다.

청크마다 청킹 설정·모델명과 Python·pandas·NumPy·LangChain Text Splitters·tiktoken·OpenAI SDK·Chroma 버전을 기록한다.
컬렉션에는 `embedding_model`과 실제 벡터 길이인 `embedding_dimensions`를 기록한다. 섹션 벡터를 섞은 컬렉션에는 `section_weight`도 기록한다.
실제 거리 기준은 컬렉션의 HNSW `space` 설정에 저장하며, `storage_document_saved` 로그에도 기록한다.
모델이 다른 실험은 별도 컬렉션을 사용한다.

이 정보는 생성 조건 추적을 위한 것이며 외부 API 재호출 결과의 완전한 동일성을 보장하지 않는다.
팀에서 같은 결과를 사용하려면 Chroma 저장본과 대응하는 파싱 JSON·이미지를 함께 보관한다.

## 노트북에서 결과 확인

`notebooks/baseline/data_pipeline.ipynb`는 `main.py`에 의존하지 않고 모듈의 공개 함수를 직접 호출한다.
프로젝트 가상환경의 커널에서 위부터 실행한다.

1. 프로젝트 루트와 `.env`를 읽고 로그 출력을 설정한다.
2. `load_config()`로 설정을 한 번 읽고 `run_pipeline()`을 실행한다.
3. `read_logs()`로 이번 실행의 로그를 표시한다. 중단되는 오류도 로그 표시 후 예외를 전달한다.
4. `result.chunks`에서 청크 원문·임베딩 입력·차원과 선택한 행의 위치·부가 정보를 확인한다.
   요약 표의 `content_length`, `embedding_text_length`로 원문과 임베딩 입력의 글자 수를 비교한다.
5. 같은 설정을 `read_chunks()`에 전달해 저장 레코드를 최대 20개 확인한다.

실행 셀은 실제 임베딩 API를 호출하고 DB를 갱신한다.
결과 조회 셀은 API를 호출하지 않으며 이번 실행에서 저장한 문서가 없으면 DB 조회를 건너뛴다.
