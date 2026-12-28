# parsing 모듈 가이드

HWP·PDF와 목록 CSV에서 문서별 규격 JSON과 이미지를 만든다. 운영 추출기는 HWP의 olefile과 PDF의 PyMuPDF이며, Kordoc은 비교 실험용 자산이다.

## 실행

프로젝트 루트에서 실행한다. 기본 실행은 입력 폴더를 재귀 탐색하고 **LLM 제목 판별과 도식 변환**을 모두 적용한다.

```bash
uv run python -m src.parsing
uv run python -m src.parsing F024 F050
uv run python -m src.parsing --all
uv run python -m src.parsing --input-dir data/raw/documents --output-dir data/parsed
```

`--all`은 인자 생략과 동일하며 문서 ID와 함께 사용할 수 없다. CLI는 범위와 경로만 지정한다. 처리 방식을 바꾸는 실험은 설정이나 모듈 함수로 수행한다.

고정 설정 파일은 `configs/parsing.yaml`이다. 모든 경로 값과 CLI 경로는 프로젝트 기준 상대 경로이며, 다른 작업 폴더에서 실행하더라도 프로젝트 루트를 기준으로 해석한다.

| 설정 | 기본값·의미 |
| --- | --- |
| `input_directory` | `data/raw/documents` — 원본 폴더와 하위 폴더 |
| `output_directory` | `data/parsed` — 문서별 JSON |
| `image_directory` | `data/images` — 문서별 추출 이미지 |
| `metadata_path` | `data/raw/data_list.csv` — ID와 메타데이터의 기준 |
| `headings` | `llm` — 비교 실험에서는 `rule`도 사용 가능 |
| `diagrams` | `true` — 도식 판별과 Mermaid 변환 |

입력·JSON·이미지 폴더는 서로 겹칠 수 없다. LLM 모델은 현재 `llm.py`의 `MODEL`을 사용한다. `.env`의 `OPENAI_API_KEY`가 필요하며 모델·지시문·입력이 일치하는 캐시는 재사용한다.

## 책임과 연결

| 모듈 | 책임 |
| --- | --- |
| `__main__.py` | 인자 해석, 설정·로깅 준비, 진행 출력과 종료 코드 |
| `config.py` | YAML·경로·처리 옵션 검증, `ParsingConfig` 정의 |
| `pipeline.py` | 입력·파싱·형식 검사·저장 연결과 문서별 실패 기록 |
| `document_input.py` | CSV 메타데이터 읽기, 원본 탐색·CSV 매칭 |
| `document_parser.py` | 한 문서의 추출·후처리·규격·도식 변환 연결 |
| `document_format.py` | 공통 문서 구성과 규격·추출 이미지 오류 수집 |
| `storage.py` | JSON·이미지 교체와 저장 실패 시 이미지 복원 |
| `schemas.py` | 파싱 내부 블록·원본 입력·실행 결과 형식 |
| `../common/schemas.py` | 파싱·데이터 준비·RAG의 공유 문서 형식 |
| `extractors/olefile_extractor.py` | HWP 읽기 순서와 본문 블록 구성 |
| `extractors/olefile_records.py` | HWP 레코드·문자·DocInfo 서식 해석 |
| `extractors/olefile_tables.py` | 중첩 표 구성·번호·꾸미기 표 펼치기 |
| `extractors/olefile_images.py` | 등록 이미지 데이터 저장 |
| `extractors/pdf_extractor.py` | PDF 페이지별 본문·표·이미지 구성 |
| `extractors/pdf_layout.py` | 줄·문단·다단과 반복 머리말·꼬리말 판단 |
| `extractors/pdf_tables.py` | 표 영역·셀 추출, 페이지 간 표 연결 |
| `extractors/kordoc_extractor.py` | 비교 실험용 CLI·HWPX 변환. 운영 경로에서는 import하지 않음 |
| `tables.py` | 격자 정리, 일반 표·일정표·도식 분류 |
| `sections.py` | 표지·목차·제목 판별과 제목 경로 |
| `images.py` | 이미지 중복 제거와 참조 갱신 |
| `rendering.py` | 마크다운과 검수용 도식 표현 |
| `common_rules.py` | 공통 후처리의 순서 연결 |
| `llm_headings.py` | LLM 제목 입력 구성과 응답 검증 |
| `llm_diagrams.py`, `diagram_mech.py` | LLM·규칙을 조합한 도식 연결 |
| `llm.py` | 구조화 API 호출, 응답 캐시, 토큰 로그 |
| `equation.py` | HWP 수식 표현 정리 |

```text
CLI / notebooks/parsing.ipynb
  → load_config() → run_pipeline()
    → discover_documents()
    → 문서별 parse_document()
      → extract_with_olefile() / extract_pdf()
      → finalize() → build_document() → apply_diagrams()
    → collect_document_errors() → save_document()
  → ParsingResult
```

파일을 읽는 추출기와, 추출한 셀·블록의 의미를 판단하는 후처리를 구분한다. 예를 들어 셀 테두리를 읽는 것은 추출기, 테두리·글자로 도식을 분류하는 것은 후처리다.

## 함수 계약

| 함수 | 입력 | 반환·부작용 |
| --- | --- | --- |
| `load_config(path, *, project_root, ...)` | YAML과 선택적인 입력·출력 경로 | 검증한 `ParsingConfig`. 데이터·API를 처리하지 않음 |
| `load_metadata(csv_path, duplicates=...)` | 원본 목록 CSV | `{파일명: (document_id, DocumentMetadata)}` |
| `discover_documents(config, document_ids=())` | 설정과 선택한 ID | 원본·ID·메타데이터 작업 목록, 탐색 실패 수, 중복 건너뜀 수 |
| `run_pipeline(config, document_ids=(), *, progress=None)` | 설정과 선택한 ID, 선택적인 진행 출력 함수 | `ParsingResult(output_directory, succeeded, failed, skipped)`. JSON·이미지·로그 기록 |
| `parse_document(path, document_id, metadata, *, image_root, ...)` | 원본·기존 ID·메타데이터·이미지 저장 루트 | 공유 `ParsedDocument`. 이미지를 추출하고 필요 시 LLM 사용. 최종 JSON 저장은 하지 않음 |
| `finalize(blocks, ..., heading_fn, image_dir)` | 추출기 내부 블록 목록 | 블록을 제자리 변경하고 `(markdown, summary)` 반환. 중복 이미지 정리 |
| `build_document(...)` | 후처리된 내부 블록 | 공유 `ParsedDocument` |
| `collect_document_errors(document, root=None, *, image_directory=None)` | 문서, 선택적인 원본 확인 루트·추출 이미지 폴더 | 위반 문자열 목록. 정상은 빈 목록 |
| `save_document(document, staged_images, staged_json, config)` | 검증한 문서와 임시 이미지·JSON 경로 | 최종 JSON `Path`. JSON 생성과 이미지·JSON 교체 |

`parse_document()`의 `image_root`는 실제 추출 위치이고 `image_reference_root`는 JSON에 남길 최종 이미지 루트다. 파이프라인은 이를 분리해 임시 추출 경로가 결과에 들어가지 않게 한다. 함수에서 발생한 오류는 파이프라인이 문서 단위로 처리한다.

공유 문서 형식은 `common/schemas.py`에서 가져온다. `parsing/schemas.py`에는 내부 블록 dict를 나타내는 `ExtractedBlock`, `(Path, document_id, metadata)`인 `DocumentSource`, 진입점에 반환하는 `ParsingResult`를 둔다. 타입 힌트는 계약을 설명하며 값 검사는 별도다. `collect_document_errors()`는 오류 목록을 반환하고, 데이터 파이프라인의 `validate_document()`는 실패 시 예외를 발생시키므로 이름과 계약을 구분한다.

CLI와 노트북은 `PROJECT_ROOT`, `CONFIG_PATH`, `LOG_PATH`로 실행 경로를 명시한다. 설정 로딩 성공·실패는 `load_config()`가 `configuration_loaded`·`configuration_failed`로 기록한다.

## 입력과 출력

- CSV 행의 기존 `F000`~`F099` ID를 유지한다. 파일명은 NFC로 정규화해 매칭한다.
- `F015 → F053`, `F046 → F021` 중복 문서는 기관명을 합치고 중복 원본은 건너뛴다. ID를 다시 매기지 않는다.
- 기본 실행은 입력 폴더 안의 등록 파일만 대상으로 한다. 다른 폴더에 있는 CSV 항목까지 누락 실패로 만들지 않는다. 명시적으로 요청한 ID의 원본이 없으면 실패다.
- CSV 미등록 파일, 같은 이름의 원본이 여러 개라 매칭이 모호한 경우, 범위 밖 ID는 실패로 기록한다.
- 특정 ID를 지정하면 해당 범위만 처리하며 무관한 파일은 처리·실패 집계 대상에서 제외한다.
- 결과는 `{output_directory}/{document_id}.json`, 이미지는 `{image_directory}/{document_id}/{filename}`이다.
- 문서 필드는 `document_id`, `source_path`, `metadata`, `blocks`이다. 메타데이터 11개 키는 모두 존재하며 값이 없으면 `null`이다. `organization`은 문자열 목록 또는 `null`이다.
- 블록 타입은 `text`, `table`, `schedule`, `diagram`, `image`, `cover`, `toc`이다. 내부 블록의 `text`는 최종 규격에서 `content`로 변환된다.
- 최종 경로는 프로젝트 기준 상대 경로다. 이미지 `content`는 파일명, `position.image_path`는 최종 상대 경로다.
- 이미지 검색용 `attributes.generated_image_caption` 생성은 별도 작업이다.

## 저장·실패 정책

문서마다 임시 폴더에서 추출·변환하고 규격과 이미지 존재를 검사한다. 검증 실패 결과는 정상 JSON·이미지를 덮어쓰지 않는다.

검증 후 기존 이미지 폴더를 임시 백업으로 이동하고 새 이미지를 설치한 뒤 JSON 파일을 교체한다. 교체 중 예외나 KeyboardInterrupt가 나면 이미지를 복원한다. 성공하면 이전 이미지 백업을 정리한다. 이는 처리 중 예외에 대한 보호이며 여러 파일을 하나의 트랜잭션으로 만드는 것은 아니므로 시스템 강제 종료까지 원자성을 보장하지 않는다. 복원이 실패한 경우 남은 `.Fxxx.backup-*` 폴더에서 이전 이미지를 확인한다.

문서별 실패는 기록하고 계속한다. CSV·설정·폴더 등 실행 전체를 준비할 수 없는 오류는 실행을 종료한다. 종료 코드는 전체 성공 `0`, 실패 포함·초기화 실패 `1`, Ctrl+C `130`, 잘못된 CLI 인자 `2`다.

로그는 `artifacts/logs/parsing.jsonl`에 누적한다. `run_id`로 실행을 구분하고 `parsing_document_failed`의 `stage`, `document_id`, `source_path`, `reason`으로 실패를 찾는다. 실제 API 요청만 `token_usage`로 집계하며 캐시 사용은 `parsing_llm_cache_hit`이다. 터미널은 진행·요약과 경고·오류를 표시한다.

## 노트북과 검증

`notebooks/parsing.ipynb`은 같은 모듈의 독립 실행 진입점이다. 기본 예시는 F024·F050만 선택하며 빈 ID 목록은 입력 폴더 전체다. `diagram_check.ipynb`은 결과를 검수하는 용도다. 과거 EDA·파서 비교 노트북은 기록용으로 표시하며 당시 지표 재현은 보장하지 않는다.

회귀 검증은 현재 운영 중인 서식 보존 파서 결과를 기준으로 한다. 구조 분리 검증과 기본 실행·실패 정책 검증을 구분한다. 테스트는 모의 LLM·추출 데이터와 임시 경로를 사용한다. 실제 문서 비교 결과는 Git 제외 경로에 보관한다.

주요 판단 규칙과 한계는 [ALGORITHMS.md](ALGORITHMS.md), 공통 데이터 경로는 [DATA_LAYOUT.md](../../docs/DATA_LAYOUT.md)를 참고한다. 로컬 모델 로딩·추론 연동은 후속 작업이며 현재 LLM 호출 경계는 `llm.call_llm()`이다.
