# data_pipeline 모듈 가이드

파싱된 RFP 문서를 입력받아 검색용 청크와 임베딩을 생성하는 모듈이다.
청킹 이후에는 청크 한 개를 DataFrame의 한 행으로 유지한다.
입력 검증·청킹·임베딩과 저장 설정·저장 대상 선별을 구현했으며, 실제 DB 쓰기는 후속 구현 범위다.
실행 진입점은 프로젝트 루트의 `main.py`이며 각 모듈은 함수로 호출한다.

## 모듈별 역할

| 모듈 | 주요 정의·함수 | 역할 |
| --- | --- | --- |
| `config.py` | `ChunkingConfig`, `EmbeddingConfig`, `StorageConfig`, `PipelineConfig`, `load_config(path, *, project_root)` | YAML 설정을 읽고 경로와 처리 설정을 검증 |
| `schemas.py` | `BlockType`, `PositionInfo`, `DocumentMetadata`, `ParsedBlock`, `ParsedDocument`, `Chunk`, `PipelineResult` | JSON 입력 규격, 청크 행의 필드, 파이프라인 반환 형식을 정의 |
| `document_input.py` | `load_documents(path)`, `validate_document(data)` | JSON 입력을 읽고 문서 구조와 값의 기본 규칙을 검증 |
| `chunking.py` | `chunk_document(document, *, chunk_size, chunk_overlap)` | 블록 타입별 규칙으로 문서 한 건을 청크 DataFrame으로 변환 |
| `pipeline.py` | `run_pipeline(config)` | 입력·청킹·임베딩을 순서대로 실행하고 `PipelineResult`를 반환 |
| `embedding.py` | `build_embedding_text()`, `embed_texts()`, `embed_chunks()` | 임베딩 입력을 구성해 API를 호출하고 같은 청크 행에 문자열과 벡터를 추가 |
| `storage.py` | `select_storage_chunks(chunks)` | 문서 전체의 임베딩이 성공한 행만 선택하고 보류 문서는 로그로 기록 |

설정 로딩은 `config.py`, 데이터 형식 정의는 `schemas.py`, 처리 순서 관리는 `pipeline.py`가 담당한다.
개별 처리 모듈은 설정 파일을 직접 읽거나 실행 진입점을 갖지 않는다.

## 실행 흐름과 설정

```text
main.py: prepare_data()
  ├─ load_config(DATA_CONFIG_PATH, project_root=PROJECT_ROOT)
  └─ run_pipeline(config)
       ├─ load_documents(config.input_path)
       │    └─ validate_document(data)
       ├─ 문서별 chunk_document(...) → DataFrame들을 행 방향으로 결합
       ├─ chunks = embed_chunks(chunks, config.embedding)
       └─ PipelineResult(chunks=chunks)
```

`configs/data_pipeline.yaml`에서 입력 경로와 청킹·임베딩·저장 설정을 지정한다.
설정 파일은 프로젝트 루트의 `configs/` 바로 아래에 있어야 하며,
상대 입력 경로는 프로젝트 루트를 기준으로 해석한다.

```yaml
input_path: data/examples/sample-rfp-001.json

chunking:
  chunk_size: 1500
  chunk_overlap: 150

embedding:
  model: text-embedding-3-small
  batch_size: 32

storage:
  persist_directory: data/vector_store
  collection_name: rfp_chunks
```

`chunk_size`는 양수이고, `chunk_overlap`은 0 이상 `chunk_size` 미만이어야 한다.
`storage.persist_directory`는 Chroma DB를 보관할 디렉터리이며 상대 경로는 프로젝트 루트를 기준으로 해석한다.
설정을 읽는 시점에는 디렉터리나 DB를 생성하지 않는다. 기존 파일을 저장 디렉터리로 지정하면 오류를 발생시킨다.
`storage.collection_name`은 DB 내부에서 청크를 모아둘 컬렉션의 이름이다.
이름은 3~512자로 영문 소문자·숫자로 시작하고 끝나야 하며 중간에 점·하이픈·밑줄을 허용한다.
연속된 점과 IP 주소는 허용하지 않는다.
예제 JSON은 Git 추적 대상이 아니므로 실행 환경에 별도로 준비해야 한다.

## 입력 규격

`load_documents()`는 JSON 객체 형태의 문서 한 건을 읽고 `list[ParsedDocument]`로 반환한다.
파싱 JSON 파일명은 `{document_id}.json`이어야 한다. 파일명과 문서 ID가 일치하지 않으면 오류를 발생시킨다.
검색 결과의 문서 ID로 원본 파싱 JSON을 찾을 수 있도록 이 규칙을 적용한다.

| 형식 | 필드 |
| --- | --- |
| `ParsedDocument` | `document_id`, `source_path`, `metadata`, `blocks` |
| `ParsedBlock` | 필수: `block_id`, `type`, `content` / 선택: `position`, `attributes` |
| `PositionInfo` | 선택: `page_start`, `page_end`, `section`, `image_path` |

- `source_path`: 원본 문서 파일의 상대 경로. 파일 존재 여부는 입력 검증에서 검사하지 않는다.
- `content`: 블록 콘텐츠의 문자열 표현. 이미지에는 이미지 파일명 또는 경로를 담는다.
- `position`: 문서 내 페이지 범위, 소속 절, 연결된 이미지 경로. 각 값은 `null`을 허용한다.
- `attributes`: 셀 배치·병합·색·테두리 등의 구조·서식과 제공된 캡션을 담는 딕셔너리.
- `blocks`: 원본의 읽기 순서대로 배치한 블록 목록.

`metadata`는 다음 11개 키를 모두 포함해야 하며, 원본 값이 없으면 `null`을 전달한다.

| 필드 | 값이 있는 경우의 자료형 |
| --- | --- |
| `notice_id` | 문자열 |
| `notice_round` | 정수 |
| `project_name` | 문자열 |
| `budget` | 정수 |
| `organization` | 문자열 |
| `published_date` | 날짜 또는 날짜·시각 문자열 |
| `bid_start_date` | 날짜 또는 날짜·시각 문자열 |
| `bid_end_date` | 날짜 또는 날짜·시각 문자열 |
| `summary` | 문자열 |
| `file_format` | 문자열 |
| `file_name` | 문자열 |

날짜는 `YYYY-MM-DD`, 날짜·시각은 `YYYY-MM-DD HH:MM:SS` 또는 ISO 8601의 `T` 구분 형식을 사용한다.
실제 날짜와 시각으로 해석 가능한지 검사하며 원문 문자열을 유지한다.
정수 필드의 문자열·실수는 자동 변환하지 않는다. 추가 메타데이터와 `attributes`의 서식 정보는 보존한다.

`validate_document()`는 타입을 자동 변환하지 않고 필수 필드와 타입을 검사한다.
문서 ID·원본 경로·블록 ID는 비어 있을 수 없고, 블록은 하나 이상이어야 하며,
블록 ID는 문서 내에서 중복될 수 없다.
페이지 번호는 제공된 경우 1 이상이어야 한다. `page_end`가 있으면 `page_start`가 필요하며,
종료 페이지는 시작 페이지보다 작을 수 없다. 확인되지 않은 페이지는 `null` 또는 생략으로 표현한다.

`image` 블록에는 비어 있지 않은 파일명·경로와
`attributes.generated_image_caption` 문자열이 필요하다.
이 조건을 만족하지 않으면 문서·블록 ID와 오류 사유를 로그에 기록하고 원본 블록은 유지한다.
임베딩 단계에서도 확인하여 해당 이미지 청크를 제외하고 나머지를 계속 처리한다.
다른 블록의 빈 `content`는 입력 규격에서 허용한다.

## 블록 타입과 청킹 규칙

| 타입 | 콘텐츠 | 청킹 방식 |
| --- | --- | --- |
| `text` | 일반 본문 | `RecursiveCharacterTextSplitter`로 문자 수 기준 분할 |
| `table` | Markdown 표와 셀 구조·병합 정보 | 블록 하나를 청크 하나로 유지 |
| `diagram` | 추출 가능한 라벨과 셀 배치·색·테두리 등 도식 정보 | 블록 하나를 청크 하나로 유지 |
| `image` | 이미지 참조와 제공된 텍스트·캡션 정보 | 블록 하나를 청크 하나로 유지 |
| `cover` | 표지 | 청크 생성 제외 |
| `toc` | 목차 | 청크 생성 제외 |

청킹은 블록 안에서만 수행하며 서로 다른 블록의 콘텐츠를 합치지 않는다.
텍스트에는 설정된 최대 문자 수와 중첩 목표를 적용하고, 공백만 있는 텍스트 블록은 제외한다.
표·도식·이미지에는 문자 수 제한을 적용하지 않으며 콘텐츠가 비어 있어도 청크를 생성한다.
표지와 목차도 입력 문서에는 보존된다. 청킹 과정은 원본 데이터를 변경하지 않는다.

## 청크와 반환 결과

`chunk_document()`는 청크 한 개를 한 행으로 담은 DataFrame을 반환한다.
`Chunk`는 각 행의 기본 필드를 정의한다.

| 필드 | 의미 |
| --- | --- |
| `chunk_id` | 문서 ID·블록 ID·타입·블록 내 순번·콘텐츠로 계산한 SHA-256 해시 |
| `document_id`, `block_id` | 원본 문서와 블록을 연결하는 식별자 |
| `sequence_in_block` | 블록 안에서 생성된 청크의 순번. 블록마다 0부터 시작 |
| `type`, `content` | 블록 타입과 해당 청크의 콘텐츠 |
| `source_path`, `metadata`, `position`, `attributes` | 원본 경로와 문서·블록의 부가 정보 |

같은 해시 입력값으로 다시 청킹하면 같은 `chunk_id`가 생성된다.
청킹 시 메타데이터·위치·서식 정보는 원본 문서에서 깊은 복사한다.
`metadata`, `position`, `attributes`는 DataFrame 셀 안에서 딕셔너리 형태로 보존한다.
`run_pipeline()`은 `PipelineResult(chunks=...)`를 반환하며 `chunks`는 임베딩 결과까지 포함한 DataFrame이다.
청크가 없으면 기본 컬럼과 임베딩 컬럼을 가진 빈 DataFrame을 반환한다.
현재 `main.py`는 반환 결과를 터미널에 출력한다.

## 임베딩 결과와 저장 대상

`embed_chunks()`는 입력 DataFrame을 변경하지 않고 같은 청크 행에 다음 컬럼을 추가해 반환한다.

| 컬럼 | 의미 |
| --- | --- |
| `content` | 원래 청크 콘텐츠. 이미지라면 파일명 또는 경로 |
| `embedding_text` | 해당 행을 위해 구성한 API 입력 문자열. 이미지라면 생성된 캡션 |
| `embedding` | 실제 API가 반환한 벡터. 실패한 행은 `None` |

임베딩 입력은 행마다 한 번 구성하고 API 요청과 반환 DataFrame에서 같은 문자열을 사용한다.
요청은 행 인덱스로 묶으며 응답 벡터는 해당 행에 연결한다. 반환 프레임은 0부터 시작하는 행 인덱스를 사용한다.
빈 콘텐츠·잘못된 이미지 참조·토큰 한도 초과·API 실패도 행을 삭제하지 않고 로그를 남긴다.
벡터의 빈 값·잘못된 숫자·차원 불일치는 임베딩 단계에서 검사한다.

`select_storage_chunks()`는 이 DataFrame에서 문서 전체의 임베딩이 성공한 행만 반환한다.
한 행이라도 임베딩 입력이나 벡터가 없으면 해당 문서 전체를 제외하고 문서·실패 청크 ID를 로그로 기록한다.
별도의 보류 ID 결과 객체는 반환하지 않으며 다른 문서는 계속 선택한다.
문자열이나 벡터를 재생성하지 않고 기존 컬럼을 그대로 사용한다.
실제 저장에서는 선택된 문서만 교체하여 보류 문서의 기존 결과를 유지하도록 구현할 예정이다.
이 함수는 API·DB를 호출하지 않는다. 저장 대상 선별의 파이프라인 연결과 실제 DB 쓰기는 후속 구현 범위다.

## 임베딩·저장 연계

`pipeline.py`는 임베딩을 실행하며 Chroma 저장 연결은 의사코드로 남겨두었다.

- `embedding.py`: `text-embedding-3-small`로 임베딩을 생성하고 같은 청크 행에 API 입력과 벡터를 유지한다.
- `storage.py`: 전달받은 DataFrame에서 저장할 문서의 행을 선택한다. Chroma에 기록하는 기능은 후속 구현 범위다.

검색 결과와 원본 블록은 `document_id`, `block_id`로 연결한다.
원본 문서·전체 블록·표 구조·서식은 파싱 JSON에서 보존한다. 데이터 파이프라인에서 같은 문서를 별도로 복사하지 않는다.
이미지 캡션 생성은 별도 작업이며 데이터 파이프라인은 제공된 캡션을 입력으로 받는다.
임베딩 API 호출과 저장 설정은 구현했으며 실제 DB 저장은 아직 구현하지 않았다.
