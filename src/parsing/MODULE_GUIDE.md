# parsing 모듈 가이드

HWP·PDF와 목록 CSV에서 문서별 규격 JSON과 이미지를 만든다. HWP는 olefile, PDF는 PyMuPDF로 추출한다. Kordoc은 비교 실험용이며 운영 파이프라인에 연결하지 않는다.

## 실행과 설정

프로젝트 루트에서 실행한다. `--all`을 지정하면 입력 폴더를 재귀 탐색하고 모델 제목 판단·도식 변환·이미지 캡션 생성을 적용한다.

```bash
uv run python -m src.parsing --all
uv run python -m src.parsing F024 F050
uv run python -m src.parsing --all --input-dir data/raw/documents --output-dir data/terra/parsed
```

문서 ID 또는 `--all` 중 하나를 반드시 지정한다. 둘을 함께 지정할 수 없다. CLI는 실행 범위와 경로를 지정한다. 알고리즘 선택은 고정 설정 파일 `configs/parsing.yaml`에서 관리한다.

| 설정 | 기본값·의미 |
| --- | --- |
| `input_directory` | `data/raw/documents` — 하위 폴더까지 탐색 |
| `output_directory` | `data/terra/parsed` — 문서별 JSON |
| `image_directory` | `data/terra/images` — 문서별 추출 이미지 |
| `metadata_path` | `data/raw/data_list.csv` — ID와 메타데이터의 기준 |
| `model` | `gpt-6.1-terra` — 절 제목 판별·도식 변환·이미지 캡션 생성에 사용하는 모델 |
| `cache_directory` | `data/terra/llm_cache` — Terra 응답 캐시 |
| `headings` | `llm` — 모델 판단. 비교 실험에는 `rule` 사용 가능 |
| `diagrams` | `true` — 도식 판별과 Mermaid 변환 |
| `captions` | `true` — 본문 이미지 블록의 검색용 캡션 생성. 추출 검수 시에는 `false`로 끌 수 있다. |

경로 설정과 CLI 경로는 프로젝트 기준 상대 경로다. 입력·JSON·이미지·캐시 폴더는 서로 겹칠 수 없다. Terra 실험에서는 기존 Luna 결과를 보존하도록 JSON·이미지·캐시를 `data/terra/` 아래에 저장한다. 새 API 요청에는 `.env`의 `OPENAI_API_KEY`가 필요하다.

`notebooks/baseline/parsing.ipynb`는 같은 설정과 `run_pipeline()`을 직접 사용하는 독립 실행 진입점이다. 기본 예시는 F024·F050이며 `run_all = True`와 빈 ID 목록으로 전체 범위를 명시한다. 도식 시각 검수는 `notebooks/diagram_check.ipynb`에서 한다.

## 실행 흐름

```mermaid
flowchart TD
    A["__main__.main / parsing.ipynb"] --> B["config.load_config"]
    B --> C["pipeline.run_pipeline"]
    C --> D["document_input.discover_documents"]
    D --> E["문서별 document_parser.parse_document"]
    E --> F["document_format.collect_document_errors"]
    F --> G["storage.save_document"]
    G --> H["다음 문서"]
    H --> E
    G --> I["처리 완료: ParsingResult"]
```

문서 한 건의 처리 순서는 `document_parser.py`에서 확인한다.

```text
parse_blocks()
    ├ HWP  extract_olefile() → number_top_table()  # 중첩 구조가 살아 있는 시점
    ├ PDF  read_pdf() → prepare_pdf_blocks()
    └ 공통  process_blocks()

    → build_document()
    → convert_diagrams()       # diagrams: true일 때
    → apply_captions()          # captions: true일 때
    → ParsedDocument 반환
```

HWP는 `extractors/olefile/extractor.py`가 최상위 표를 읽었을 때 `postprocessing/hwp/tables.py`의 `number_top_table()`을 호출한다. 부모·자식 관계가 남아 있는 `RichTable`에서 꾸미기용 표를 해체하고 중첩 표를 분리한다.

PDF는 `extractors/pdf/source.py`의 `read_pdf()`가 파일을 열고 블록, 페이지별 읽기 영역, 책갈피를 제공한다. `postprocessing/pdf/blocks.py`의 `prepare_pdf_blocks()`는 페이지별 좌표를 순서대로 받아 인쇄 쪽번호를 확정하고 셀 이미지·도식·이어지는 표를 처리한다. 운영 파싱과 중간 결과 검수는 `document_parser.parse_blocks()`를 공유한다.

HWP와 PDF의 공통 후처리는 `postprocessing/pipeline.py`에서 실행한다.

```text
normalize_tables()
    → remove_empty_text()
    → split_cover_toc()
    → prepare_images()         # 중복 제거, PNG 변환, 파일명 확정
    → assign_block_ids()
    → assign_headings()
    → assign_section_paths()
```

추출은 원본의 글·셀·서식·좌표를 읽는 단계이고, 후처리는 추출된 정보로 표 종류와 문서 구조를 판단하는 단계다. 검수용 마크다운·통계 출력은 `inspection/output.py`에서 명시적으로 요청할 때 만든다.

## 파일별 책임

| 파일 | 책임 |
| --- | --- |
| `__main__.py` | 인자 해석, 설정·로깅 준비, 진행 출력·종료 코드 |
| `config.py` | 파싱 YAML·경로·옵션 검증과 `ParsingConfig` |
| `pipeline.py` | 전체 문서의 탐색·파싱·검사·저장 연결, 실패 격리 |
| `document_input.py` | CSV를 한 번 읽어 ID·기관 병합·파일 매칭 처리 |
| `document_parser.py` | 문서 한 건의 큰 처리 단계 연결 |
| `document_format.py` | 후처리 블록을 공유 문서 규격으로 구성하고 오류 수집 |
| `storage.py` | 임시 결과를 최종 JSON·이미지로 교체, 실패 시 이미지 복원 |
| `schemas.py` | 내부 블록·원본 입력·실행 결과의 타입 |
| `block_text_conversion.py` | 본문·표·일정표·도식의 텍스트 표현. JSON과 검수 출력에서 재사용 |
| `model_requests.py` | 내부 보조 기능인 구조화 모델 요청·캐시·사용량 기록 |

| 하위 패키지 | 파일별 책임 |
| --- | --- |
| `extractors/olefile/` | `extractor`: 레코드 순회, `streams`: 압축·스트림, `records`: 바이너리 해석, `tables`: 중첩 표 표현, `images`: 원본 그림 추출, `equations`: 수식 표현·치환 |
| `extractors/pdf/` | `source`: 파일과 페이지 좌표 읽기, `extractor`: 블록 생성, `layout`: 읽기 순서·반복 문구, `tables`: 셀 추출, `page_numbers`: 인쇄 번호 후보, `image_exclusions`·`image_masks`: 원본 배치 제외·마스크 합성 |
| `extractors/kordoc_extractor.py` | 비교 실험용 Kordoc 추출 |
| `postprocessing/hwp/` | `tables`: 꾸미기용 표 해체·중첩 표 분리 |
| `postprocessing/pdf/` | `blocks`: PDF 처리 순서, `page_numbers`: 인쇄 쪽번호·범위, `headings`: 책갈피 연결, `diagrams`: 도식 판별·대체, `table_cell_images`: 셀 이미지 연결, `table_join`: 이어지는 표 병합 |
| `images/` | `pdf`: 영역 PNG 렌더링, `storage`: 원본 보존·최종 이미지 폴더 교체와 복구, `processing`: 중복 제거·참조 갱신, `conversion`: BMP·WMF 변환, `captions`: 검색용 캡션 생성 |
| `inspection/` | `output`: 마크다운·통계·도식 구조 파일, `bookmark_review`: 책갈피 대조, `intermediate_export`: PDF 중간 결과 출력 |
| `postprocessing/` | `pipeline`: 순서 연결, `table_processing`: 격자 정리·분류, `block_processing`: 빈 글 제거·ID, `document_structure`: 표지·목차·섹션 경로, `heading_detection`: 규칙/모델 선택·모델 응답 적용, `heading_rules`: 제목 규칙 |
| `diagrams/` | `diagram_conversion`: 도식 판별·변환, `diagram_graph`: 상자·선·화살표 연결, `diagram_rendering`: 모델 입력용 셀 PNG |

PDF 중간 결과는 `uv run python -m src.parsing.inspection.intermediate_export --project-root . --output data/experiments/pdf_review F039`로 별도 폴더에 저장한다. 출력 폴더는 새 경로를 사용한다.

공유 문서 형식은 `src.common.schemas`, 로그 이벤트와 실행 관리는 `src.common.logging_utils`를 사용한다. 파싱 전용 설정과 모델 요청 캐시는 파싱 내부에서 관리한다.

## 주요 함수의 입출력

| 함수 | 입력 | 반환·부작용 |
| --- | --- | --- |
| `load_config(path, *, project_root, ...)` | YAML·선택적 경로 재정의 | 검증한 `ParsingConfig` |
| `load_metadata(csv_path, duplicates=...)` | 원본 목록 CSV | `{파일명: (document_id, metadata)}`. 기관명 병합 시 원래 ID 유지 |
| `discover_documents(config, document_ids=())` | 설정·선택 ID | `(작업 목록, 탐색 실패 수, 중복 건너뜀 수)` |
| `run_pipeline(config, document_ids=(), *, progress=None)` | 설정·범위·진행 콜백 | `ParsingResult`. JSON·이미지·로그 저장 |
| `parse_document(path, document_id, metadata, *, image_root, ...)` | 원본·ID·메타데이터·이미지 루트 | `ParsedDocument`. 이미지 추출과 필요 시 API 요청. 최종 JSON은 저장하지 않음 |
| `extract_olefile(path, image_dir=None, doc_id="doc")` / `extract_pdf(...)` | 원본·이미지 폴더·ID | 읽기 순서의 `list[ExtractedBlock]`. 이미지를 지정 폴더에 저장 |
| `read_pdf(path, image_dir, document_id)` | 원본 PDF·빈 이미지 폴더·ID | `with` 범위에서 블록·위치 기록·책갈피를 가진 `PdfSource` 제공 |
| `prepare_pdf_blocks(source, document_id)` | 열린 PDF의 추출 결과·ID | 블록·인쇄 쪽번호·그림 영역·검토 항목 |
| `parse_blocks(path, image_dir, document_id, *, headings, ...)` | 원본·임시 이미지 폴더·ID·제목 방식 | 공통 후처리된 `blocks`와 형식별 부가 정보 |
| `process_blocks(blocks, document_id, path, *, headings, ...)` | 추출 블록·ID·원본 경로 | 블록을 제자리 변경하고 **같은 목록** 반환. 이미지 중복 파일 정리 |
| `assign_headings(blocks, document_id, path, *, method, ...)` | part·block_id가 있는 블록 | 제목 속성을 제자리 부여하고 처리 요약 반환 |
| `build_document(blocks, document_id, source_path, metadata, image_dir, *, printed_pages=None)` | 후처리된 블록·최종 참조 경로 | 공유 `ParsedDocument`. 기존 블록 ID 사용, 입력 블록은 변경하지 않음 |
| `convert_diagrams(document, ...)` | 공통 문서 | 도식 content·attributes를 제자리 변경하고 같은 문서 반환 |
| `collect_document_errors(document, root=None, *, image_directory=None)` | 문서·선택적 파일 확인 위치 | 위반 문자열 목록. 정상이면 빈 목록 |
| `save_document(document, staged_images, staged_json, config)` | 검증한 문서·임시 결과·설정 | 최종 JSON `Path`. 이미지·JSON 교체 |
| `inspect_blocks(blocks, doc_id, out_dir=None, ..., heading_fn=None)` | 실험용 추출 블록·선택적 제목 함수 | 후처리 후 `(markdown, summary)` 반환. out_dir가 있으면 검수 파일 저장 |

`parse_document()`의 `image_root`는 실제 추출 위치, `image_reference_root`는 JSON에 남길 최종 이미지 루트다. `heading_log`·`diagram_log`는 노트북의 판단 결과 확인용 선택적 수집 객체이며 파일 로그와 별개다. PDF 검토 대상은 `pdf_log`에 수집하고 `pipeline.py`에서 `pdf_review_needed` 이벤트로 기록한다.

`process_blocks()`의 `heading_fn`·`summary`는 실험용 확장점이다. 사용자 정의 제목 함수와 처리 통계 수집에 사용한다. 운영 호출은 설정한 제목 판단 방식을 사용하고 검수용 문서를 생성하지 않는다. `inspect_blocks()`는 제목 함수를 생략하면 제목 판단을 추가하지 않는다.

`ExtractedBlock`은 추출기 내부의 dict다. 추출 직후 `type`은 text·table·image이며 표에는 cells·행열·서식이 들어 있다. 후처리는 part·block_id·제목 경로와 표 kind를 부여한다. 이 중간 형태와 최종 JSON의 필드 이름은 동일하지 않을 수 있다. 예를 들어 내부 text 값은 최종 content로 변환된다.

`DocumentSource`는 `(Path, document_id, metadata)`, `ParsingResult`는 `output_directory`, `succeeded`, `failed`, `skipped`를 가진다. 공유 TypedDict와 타입 힌트는 계약이며 자동 검증은 아니다. 파싱의 오류 수집 함수와 데이터 파이프라인의 `validate_document()`는 각각 자신의 단계에서 검증한다.

## 데이터 계약과 저장

- CSV 행 기준 F000~F099를 사용한다. F015→F053, F046→F021 중복은 기관명을 합치고 원본을 건너뛰며 번호를 다시 매기지 않는다.
- 파일명은 NFC로 정규화한다. 지정한 폴더 안의 등록 파일을 처리하며, CSV 미등록 파일과 같은 이름의 모호한 원본은 실패로 기록한다. 명시적으로 요청한 ID의 원본이 없으면 실패다.
- JSON은 `{output_directory}/{document_id}.json`, 이미지는 `{image_directory}/{document_id}/{filename}`에 저장한다.
- 문서 필드는 document_id·source_path·metadata·blocks다. 메타데이터 11개 키를 유지하고 값이 없으면 null, organization은 문자열 목록 또는 null이다.
- 최종 블록 타입은 text·table·schedule·diagram·image·cover·toc다. cover·toc는 각각 하나로 통합한다.
- 후처리에서 cover·toc에는 `{document_id}-cover`·`{document_id}-toc`, 본문에는 이미지도 포함해 `{document_id}-b0001`부터 ID를 부여한다. 제목 모델 입력과 최종 문서가 이 ID를 함께 사용한다.
- image의 content는 파일명, position.image_path는 프로젝트 기준 상대 경로다. 두 필드 모두 변환 후 파일명을 사용한다.
- BMP는 Pillow로 PNG로 바꾼다. 본문 이미지 블록에 쓰이는 WMF는 Windows PowerShell의 System.Drawing으로 PNG를 만든다. 표지·목차·표의 그림 표시로만 쓰이는 WMF는 원본을 유지한다. 빈 파일은 경고를 기록하며 본문 이미지가 비어 있으면 문서 처리를 중단한다.
- Mac에서는 본문 WMF가 있는 문서만 실패로 기록한다. 현재 원본 기준 F083·F099는 Windows에서 `uv run python -m src.parsing F083 F099`로 처리한 뒤 JSON과 해당 이미지 폴더를 함께 공유한다.
- `attributes["generated_image_caption"]`은 검색용 설명이다. 점·여백·로고로 판단한 경우에만 빈 문자열을 저장하고 청킹에서 제외한다. 캡션 실패는 문서 실패로 기록한다. 캡션을 끈 검수용 결과는 적재 전에 다시 파싱한다.
- HWP 쪽 번호를 확보하지 못하면 null을 유지한다. PDF의 `position.page_start`와 `position.page_end`는 파일 기준 1부터 시작한다. 인쇄 쪽번호는 `attributes.printed_page_range`의 `page_start`·`page_end`에 기록하며 판독이 어려운 값은 null로 둔다.

문서별 임시 폴더에서 추출·검증한 뒤 결과를 교체한다. 문서 실패 시 이전 결과를 유지하고 다음 문서를 처리한다. 이미지 교체 뒤 JSON을 마지막에 교체하며, 저장 중 예외·중단에는 기존 이미지를 복원한다. 프로세스 강제 종료나 시스템 장애까지 여러 파일을 한 번에 원자적으로 갱신하는 구조는 아니다.

## 모델 요청·로그·검증

제목 판단·도식 변환·캡션 생성은 공통 요청 함수를 사용한다. 캐시가 일치하면 API 요청과 셀 이미지 생성을 건너뛴다. Terra 캐시 경로는 `data/terra/llm_cache/{task}/{id}.json`이며 제목 task는 `sections`, 도식 task는 `diagrams_image_box2`, 캡션 task는 `image_captions`다. 구체적인 알고리즘과 키 구성은 [ALGORITHMS.md](ALGORITHMS.md)에 설명한다.

로그는 `artifacts/logs/parsing.jsonl`에 누적한다. `run_id`로 실행을 묶고 `parsing_document_failed`의 stage·document_id·source_path·reason으로 실패를 확인한다. 실제 API 요청만 `token_usage`에 집계하며 캐시 사용은 `parsing_llm_cache_hit`로 기록한다. 터미널은 진행·요약과 경고·오류를 표시한다.

```bash
uv run python -m pytest -q
uv run ruff check src/parsing tests experiments notebooks/baseline/parsing.ipynb
```

자동 검증은 합성 입력·가짜 모델 응답으로 실행 경로, 실패 보호, 블록 ID, 책갈피 재사용, 캐시와 토큰 집계를 확인한다. 실제 문서 비교는 동일 원본의 규칙 제목 모드·도식 변환·캡션 비활성 상태에서 JSON과 이미지 해시를 비교한다. 새 API 응답의 품질은 별도 검수가 필요하다.
