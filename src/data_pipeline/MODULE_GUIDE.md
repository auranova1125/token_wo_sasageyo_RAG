# data_pipeline 모듈 가이드

파싱된 RFP 문서를 받아 청킹, 임베딩, 검색 인덱스 저장까지 연결하는 데이터 파이프라인이다.
실행 진입점은 프로젝트 루트의 `main.py` 하나로 두고, 패키지 내부 모듈은 함수로 호출한다.

이 문서는 구현 기준으로 사용할 모듈별 책임, 데이터 형식, 예정 함수의 연결을 설명한다.

## 모듈별 책임과 예정 함수

| 파일 | 함수 또는 정의 | 역할 |
| --- | --- | --- |
| `config.py` | `load_config(path) -> PipelineConfig` | YAML을 읽고 실행 설정을 반환 |
| `schemas.py` | `ParsedDocument`, `ParsedBlock`, `Chunk`, `PipelineResult` | 단계 사이에서 전달할 데이터 구조를 공통 타입으로 명시 |
| `document_intput.py` | `load_documents(path) -> list[ParsedDocument]` | 파싱 결과 파일을 읽어 문서 목록을 반환 |
| `document_intput.py` | `validate_document(data)` | 필수 필드, 블록 ID 중복, 출처 범위 등 입력 형식 확인 |
| `chunking.py` | `chunk_document(document, chunk_size, chunk_overlap) -> list[Chunk]` | 문서 한 건을 청크 목록으로 변환 |
| `embedding.py` | `embed_chunks(chunks, config)` | 청크 ID와 임베딩 벡터를 연결한 결과 반환 |
| `storage.py` | `save_source_documents(documents, config)` | 원본 문서·블록·구조·서식 정보 보존 |
| `storage.py` | `save_index(chunks, embeddings, config)` | 검색용 청크·벡터·메타데이터를 Chroma에 저장 |
| `storage.py` | `load_index(config)` | 저장된 인덱스를 다시 읽어 후속 검색에서 사용 |
| `pipeline.py` | `run_pipeline(config) -> PipelineResult` | 단계를 순서대로 실행하고 처리 결과 반환 |

### 설정과 데이터 형식의 구분

- `config.py`: **어떻게 처리할지**를 정의한다. 입력 경로, 청크 크기·중첩, 임베딩 모델,
  저장 경로 등이 해당한다. 다른 처리 모듈을 실행하지 않는다.
- `schemas.py`: **무엇을 주고받는지**를 정의한다. 문서 ID, 블록 종류, 청크 텍스트,
  메타데이터, 출처 같은 필드를 명시한다. 처음에는 현재 딕셔너리의 타입을 설명하는 수준으로 둔다.
- `pipeline.py`: 설정을 받아 각 함수에 필요한 인자를 전달한다. 함수 호출 순서와 단계 간 연결을 관리한다.

## 함수 연결

`pipeline.py`는 각 모듈의 처리 로직을 직접 구현하지 않고 함수를 호출하여 단계를 연결한다.

```text
run_pipeline(config)
  ├─ load_documents(input_path)
  │    └─ 문서별 validate_document(data)
  ├─ 문서별 chunk_document(document, chunk_size, chunk_overlap)
  ├─ embed_chunks(chunks, embedding_config)
  ├─ save_source_documents(documents, storage_config)
  ├─ save_index(chunks, embeddings, storage_config)
  └─ PipelineResult 반환
```

각 모듈은 필요한 설정을 인자로 받고 결과를 반환한다. 설정 파일을 따로 읽거나
개별 실행 진입점을 두지 않으며, 모듈을 import하는 것만으로 처리가 실행되지 않도록 한다.

## 입력 형식과 정보 보존

문서 한 건은 `document_id`, `source_path`, `metadata`, `blocks`를 갖는다.
각 블록에는 `block_id`, `type`, `content`를 두고 필요하면 `source`, `attributes`를 붙인다.
`blocks` 배열의 순서를 원본의 읽기 순서로 사용한다.

블록과 청크의 `content`는 콘텐츠의 문자열 표현이다. 블록 타입 `text`와 셀 내부의
`attributes.cells[].text`는 기존 이름을 유지한다.

| 블록 종류 | 콘텐츠와 보존 정보 |
| --- | --- |
| `text` | 일반 본문과 출처 |
| `table` | Markdown 텍스트, 원래 셀 위치·병합·헤더 관계 |
| `diagram` | 추출 가능한 라벨, 셀 배치·색·테두리, 원본 이미지 참조 등 |
| `image` | 이미지 파일 경로, 추출 가능한 텍스트 및 제공된 캡션 정보 |

확인되지 않은 페이지는 `null` 또는 생략으로 표현한다. 페이지 번호가 있으면 1부터 시작한다.
샘플의 셀 `row`, `col`은 0부터 시작하며 `rowspan`, `colspan`은 차지하는 칸 수다.
파서가 제공한 구조와 서식은 청킹 과정에서 제거하거나 덮어쓰지 않는다.

청크에는 `chunk_id`와 함께 `document_id`, `block_id`를 연결하여 전체 표나 원본 블록으로
돌아갈 수 있도록 한다. Chroma에는 검색에 필요한 청크·벡터·필터용 메타데이터를 넣고,
복잡한 원본 구조는 별도로 보존한 뒤 ID로 연결하는 방향이다.

본문은 초기 실험값인 최대 1500자·중첩 목표 150자를 사용하고 표·도식은 우선 통째로 유지한다.
청킹 설정은 변경할 수 있게 둔다. 텍스트가 없는 도식과 큰 표의 임베딩 처리 방법은 후속 단계에서 정한다.
임베딩 모델은 `text-embedding-3-small`, 벡터 저장소는 Chroma를 사용할 계획이다.

예시 입력은 `data/examples/parsed_document_example.json`이다.
