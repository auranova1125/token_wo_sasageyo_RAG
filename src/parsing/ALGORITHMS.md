# 파싱 알고리즘

현재 운영 경로의 처리 순서와 판단 기준을 설명한다. 실행·입출력 계약은 [MODULE_GUIDE.md](MODULE_GUIDE.md)에 정리한다. 이 문서는 품질 보장을 뜻하지 않으며 원문 대조가 필요한 한계도 함께 기록한다.

## 1. HWP 레코드와 블록

코드: `extractors/olefile_streams.py`, `olefile_records.py`, `olefile_extractor.py`, `olefile_tables.py`, `olefile_images.py`, `olefile_equations.py`

1. olefile로 HWP를 열어 FileHeader에서 압축 여부를 읽는다. 지원하지 않는 암호화·배포용 문서는 실패로 처리한다.
2. DocInfo의 `BORDER_FILL`에서 셀 배경색·테두리 정의를, `BIN_DATA`에서 등록 이미지와 저장 데이터를 연결한다. 본문 이미지 번호는 BinData 파일명 숫자가 아니라 **DocInfo 등록 순서**다.
3. BodyText 섹션을 번호순으로 읽는다. 레코드 헤더의 태그·깊이·크기를 해석하고 크기가 확장 표시이면 뒤의 길이 값을 사용한다.
4. 깊이와 스택으로 표·머리말·꼬리말의 범위를 구분한다. 반복 장식은 제외하고 본문·표 셀·이미지 위치를 블록으로 구성한다.
5. 수식은 자리 표시를 남긴 뒤 대응하는 수식 레코드의 표현으로 치환한다. 특수 문자 영역의 알려진 화살표를 표준 문자로 변환한다.
6. 중첩 표는 독립 블록으로 꺼내고 바깥 셀에 `[표 n-k]` 참조를 남긴다. 원본 위치 기준 번호는 꾸미기 표를 펼치기 전에 부여한다.
7. 꾸미기 표의 문단·안쪽 표를 원래 읽기 순서대로 펼친다. 본문에서 쓰지 않은 추출 이미지는 제거한다.

테두리는 왼·오·위·아래 표시 여부로 보존하며 선 없음과 순백색 선은 보이지 않는 것으로 판단한다. 진한 배경 위 흰 선과 여러 셀에 따로 적용된 영역 테두리는 정확히 반영하지 못한다. HWP의 실제 쪽 번호는 확보되지 않을 수 있어 `null`을 유지한다.

스트림 읽기·압축 해제는 `olefile_streams`, 고정 위치 바이트 해석은 `olefile_records`가 담당한다. `olefile_extractor`는 해석한 값을 받아 읽기 순서·표 중첩 상태를 관리한다. 수식 표현과 자리 치환은 `olefile_equations`에 있다.

검증: `test_olefile_streams.py`, `test_box_unwrap.py`, `test_equation_and_thin_rows.py`, `test_parsing_diagrams.py`.

## 2. PDF 배치·표·페이지 연결

코드: `extractors/pdf_extractor.py`, `pdf_layout.py`, `pdf_tables.py`

- PyMuPDF의 글자·줄·도형 좌표에서 읽기 순서를 구성한다. 표와 본문을 분리하고 다단 배치를 고려한다.
- 페이지 위·아래 12% 영역에서 같은 높이에 반복되는 글을 머리말·꼬리말 후보로 본다. 기본적으로 3쪽 이상 반복되어야 하며 쪽 번호 형태는 별도로 처리한다. 표 내부의 반복 머리글과 붙임 번호는 보호한다.
- 선 기반 표 탐지 결과를 셀 격자로 변환한다. 페이지 너비 85%·높이 70%를 넘는 셀은 페이지 테두리 후보로 제외한다. 여백 행·열, 병합셀, 배경색을 보정한다.
- 다음 페이지 첫 표가 직전 표의 연속인지 열 배치와 양식·머리글을 비교한다. 이어진 표는 열을 맞추고 반복 머리글을 제거한 뒤 연결한다.
- 페이지 경계에서 끊긴 일부 빈 병합셀은 앞 셀의 범위를 늘린다. 다른 요구사항 번호로 시작하는 같은 양식은 새 표로 분리한다.
- 직전의 짧은 `표 n` 형태 문장을 표 캡션으로 연결하고 이미지도 읽기 순서에 넣는다.

PDF의 `page_start`·`page_end`는 인쇄 쪽 번호가 아닌 파일의 실제 쪽 번호다. 선 없는 표, 복잡한 다단, 이미지에 포함된 글자는 별도 품질 검토가 필요하다. PDF에서는 HWP 수준의 셀 테두리 정보를 확보하지 못한다.

검증: `test_pdf_extract.py`, `test_parsing_cli.py`.

## 3. 셀 격자 정리

코드: `postprocessing/table_processing.py`, 공통 순서: `postprocessing/pipeline.process_blocks()`

1. 셀 높이가 있으면 **500 HWP 단위 미만**의 가짜 얇은 행을 찾는다. 해당 행에 독립 셀이 없고 안전하게 합칠 수 있을 때만 제거한다. 높이를 모르는 행, 이어진 얇은 행의 합이 기준 이상인 경우, 셀이 사라질 수 있는 경우는 합치지 않는다.
2. 셀이 시작되지 않는 격자 행·열을 제거하고 셀 좌표·병합 범위를 다시 계산한다.
3. 격자를 펼칠 때 셀 글자는 **해당 병합 범위에만** 반복한다. 도식용 글자 표현은 반복을 끌 수 있다.

얇은 행 판단에 사용한 `height`는 최종 셀 정보에서 제거한다. 새 내용을 추론해 채우는 과정은 아니다.

검증: `test_equation_and_thin_rows.py`.

## 4. 일반 표·일정표·도식 분류

코드: `postprocessing/table_processing.classify_table()`, `find_bars()`; 문자열 표현: `block_text_conversion.py`

순서대로 판단한다.

| 종류 | 기준·표현 |
| --- | --- |
| 꾸미기용 `layout` | 1칸짜리이거나 서로 다른 비어 있지 않은 글이 2개 이하. 본문으로 펼침 |
| 일정표 `schedule` | 월·기간 형태의 머리글과 배경색 막대를 인식. 해당 칸을 `■`로 표시하고 행별 수행 기간 요약 추가 |
| 도식 `diagram` | 셀 4개 이상이며 화살표가 든 셀 2개 이상, 또는 셀 6개 이상·테두리 없는 셀 30% 이상·빈 셀 40% 이상 |
| 일반 표 `data` | 나머지. 마크다운 표로 표현 |

신청서 양식은 절차 화살표가 있어도 도식에서 제외한다. 일정 막대 색은 흰색·색 없음과 구별하고 의미 있는 머리글·행 이름과 연결한다. 색과 모양에 근거한 휴리스틱이므로 색으로 꾸민 일반 표나 테두리를 모두 그린 도식을 오분류할 수 있다.

검증: `test_parsing_diagrams.py`, `test_parsing_spec.py`.

## 5. 표지·목차와 제목 계층

코드: `postprocessing/document_structure.py`, `heading_detection.py`, `heading_rules.py`, `block_processing.py`

- 표지·목차 구분은 공통 규칙으로 수행한다. 목차 표시, 항목과 쪽 번호의 나열, 첫 항목의 본문 재등장 등을 사용하며 과도한 범위를 목차로 잡지 않도록 제한한다.
- 표지·목차 구분 후 블록 ID를 한 번 부여한다. 본문 이미지도 번호에 포함하며 제목 모델 입력과 최종 JSON이 같은 ID를 사용한다.
- 기본 제목 판별은 LLM이다. 목차·PDF 책갈피와 본문 블록 표를 전달한다. 본문 텍스트는 앞 80자, 표는 캡션·첫 줄 60자까지만 제공한다.
- PDF 책갈피는 제목 판단 한 번에 한 번 읽고 입력 구성과 응답 검사에서 재사용한다.
- LLM은 블록 분할·병합을 하지 않고 제목 블록 ID·계층·제목만 답한다. 존재하는 본문 text 블록인지, 계층이 1 이상인지, 제목 낱말이 인접 블록·목차·책갈피에 근거하는지 검사해 부적절한 답은 버린다.
- 제목 계층 스택에서 같은 깊이 이하의 기존 경로를 정리하고 새 제목을 붙여 `position.section`으로 변환한다.
- 비교용 `rule` 모드는 목차 대응과 번호 모양을 사용한다. 별지·붙임의 제목과 PDF에서 반복 등장하는 제목 위치를 보정한다.

LLM 입력은 블록 전체 본문이 아니므로 제목 판단에 필요한 글이 뒤에 있거나 목차·본문 표현이 크게 다르면 누락될 수 있다. 원문에 없는 쪽 번호를 만들지 않는다.

검증: `test_llm_headings.py`, `test_parsing_postprocessing.py`, `test_attachment_headings.py`, `test_toc_hit.py`, `test_parsing_cli.py`.

## 6. 도식의 Mermaid 변환

코드: `diagrams/diagram_conversion.py`, `diagram_graph.py`, `diagram_rendering.py`

1. 분류된 도식 후보의 셀 위치·병합·테두리·글자로 검수용 칸 그림을 메모리에서 만든다. 실제 원본 이미지를 렌더링한 것은 아니다.
2. LLM에 칸 그림과 좌표별 원문 글자를 주어 연결 관계가 있는 도식인지 판별한다. 도식이 아니면 일반 표로 되돌린다.
3. 코드 규칙은 테두리 상자·선·화살표의 접점을 추적해 그래프를 만든다. 상자가 한 덩어리로 연결되고 상자 밖 설명 글자가 없을 때 이 연결을 사용한다. 그렇지 않으면 LLM 연결을 사용한다.
4. `content`에 캡션과 `flowchart TD` Mermaid를 넣고, `attributes`에 종류·판단 이유·연결 생성 방식을 남긴다.

후보 분류에서 빠지면 LLM이 도식을 검토하지 않는다. 재구성 그림의 셀 크기는 원본과 다르고, 이미지 화살표·복잡한 분기·상자 밖 라벨은 잘못 연결되거나 글자가 누락될 수 있다. 시각 검수는 `notebooks/diagram_check.ipynb`에서 수행한다.

검증: `test_parsing_diagrams.py`, `test_parsing_cli.py`.

## 7. 이미지·캐시·재현성

코드: `postprocessing/image_deduplication.py`, `model_requests.py`, `storage.py`, `pipeline.py`

- 추출 이미지의 내용 해시가 같으면 읽기 순서의 첫 파일을 남기고 뒤 참조를 갱신한다. 같은 그림이 여러 위치에 등장한 블록 자체는 유지한다.
- LLM 캐시 키는 기존 방식대로 모델·지시문·입력으로 생성한다. 도식은 그림 바이트 대신 원래 셀 정보와 글자를 사용해 글꼴·렌더링 차이로 캐시가 불필요하게 바뀌지 않게 한다.
- 캐시는 `data/processed/llm_sections/{task}/{id}.json`에 저장한다. 제목은 `sections`, 도식은 `diagrams_image_box2` task를 사용한다. 캐시가 일치하면 API 요청뿐 아니라 모델 입력용 PNG 생성도 건너뛴다. 새 API 응답의 사용량만 합산하고 캐시 재사용은 별도 이벤트로 기록한다.
- 파싱 결과 재현은 원본·설정·코드·모델·캐시가 같다는 조건에서 비교한다. 새 LLM 요청의 답이 이전과 같다는 보장은 없다.
- 정상 결과 저장과 실패 보호는 알고리즘과 분리해 검증한다. JSON과 이미지의 여러 파일을 시스템 장애까지 하나의 원자적 작업으로 갱신하는 구조는 아니다.

검증: `test_parsing_llm_cache.py`, `test_parsing_pipeline.py`, 실제 문서의 블록·메타데이터·추출 이미지 해시 비교.

## 8. 운영 결과와 검수 출력

코드: `document_format.py`, `block_text_conversion.py`, `inspection_output.py`

운영 파싱은 후처리 블록을 JSON 규격으로 바꾸고 도식을 변환한다. 검수용 마크다운·통계·표 구조 파일은 `inspect_blocks()`에서 명시적으로 만든다. 표 본문의 텍스트 변환은 공통 함수를 사용하고, 검수용 표 번호·도식 안내 표시는 검수 출력에서 추가한다.

검증: `test_parsing_postprocessing.py`.
