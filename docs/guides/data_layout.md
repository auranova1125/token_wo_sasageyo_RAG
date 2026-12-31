# 데이터 경로와 파일 규격

원본 문서·파싱 JSON·추출 이미지·Chroma DB를 연결하기 위한 폴더와 파일명 규칙이다.
모든 경로는 프로젝트 루트를 기준으로 한다. 실제 데이터와 생성된 DB는 Git 추적에서 제외하며, `data/synthetic_examples/`의 합성 예시 원본과 이 규격 문서는 Git으로 관리한다.

## 폴더 구조

```text
data/
├── raw/
│   ├── documents/
│   │   ├── 원본파일명.hwp
│   │   └── 원본파일명.pdf
│   ├── data_list.csv
│   └── data_list.xlsx
├── parsed/
│   └── {document_id}.json
├── images/
│   └── {document_id}/
│       └── {image_filename}
├── questions.json             # 선택: RAG 노트북용 질문 문자열 배열
├── vector_store_04_split_tables/  # 실제 데이터의 기본 Chroma DB
└── synthetic_examples/        # 합성 예시 원본은 Git으로 공유
    ├── questions.json         # 예시 질문 문자열 배열
    ├── F000.html              # 긴 텍스트·다중 섹션 예시의 열람용 문서
    ├── F001.html              # 블록 타입별 예시의 열람용 문서
    ├── parsed/
    │   ├── F000.json
    │   └── F001.json
    ├── images/
    │   └── F001/
    │       └── system_architecture.png
    └── vector_store/          # 합성 예시의 Chroma DB 전체 (Git 제외)
```

| 경로 | 저장 내용 |
| --- | --- |
| `data/raw/documents/` | 원본 HWP·PDF. 원래 파일명과 확장자 유지 |
| `data/raw/data_list.csv`, `data/raw/data_list.xlsx` | 원천 문서 목록과 메타데이터 |
| `data/parsed/` | 실제 문서 한 건당 파싱 JSON 한 개 |
| `data/images/{document_id}/` | 해당 실제 문서에서 추출한 이미지와 연결된 렌더링 이미지 |
| `data/vector_store_04_split_tables/` | 기본 검색용 Chroma DB. 본문 500자·중첩 50자, 일반 표 최대 3,000자. 표·일정표·도식에 섹션 벡터를 섞음 |
| `data/vector_store_03_section/` | 긴 일반 표를 분할하기 전의 섹션 벡터 비교용 DB |
| `data/vector_store_02_text500/` | 섹션 벡터를 섞지 않은 500자·중첩 50자 DB. `guided_search: false`에서 사용 |
| `data/vector_store_01_baseline/` | 기존 1,500자 DB. 독립 검색 실험에서 사용 |
| `data/synthetic_examples/` | 합성 예시의 JSON·이미지·DB·질문 목록. 실제 데이터와 독립적으로 사용 |

## 실행 결과

| 경로 | 저장 내용 |
| --- | --- |
| `artifacts/logs/` | 파싱 `parsing.jsonl`, 적재 `data_pipeline.jsonl`, 질답 `rag.jsonl`, 평가 `evaluation.jsonl` |
| `artifacts/agent/checkpoints.sqlite3` | 웹 UI와 에이전트 CLI의 대화방별 이력과 인용 출처 |
| `artifacts/experiments/{실험 ID}/answers/` | 질문별 답변과 출처 기록인 `answers.json`과 `answers.md` |
| `artifacts/experiments/{실험 ID}/evaluations/{평가 ID}/` | 채점 결과와 판정 이유를 담은 `evaluations.json`과 `evaluations.md` |

질답 로그는 웹 UI·CLI·노트북에서 같은 파일에 누적하며 질문별 `run_id`로 구분한다. 실험별 저장 구조는 [평가 모듈 가이드](../../src/evaluation/MODULE_GUIDE.md)에서 확인할 수 있다.
로그 형식과 조회는 [공통 모듈 가이드](../../src/common/MODULE_GUIDE.md)를 따른다.
실행별 검색·컨텍스트·답변·오류를 추적하는 절차는 [로그 조회·분석 가이드](logging_guide.md)에 정리한다.

## git 추적 범위

`artifacts/` 전체는 Git 추적에서 제외한다.

`data/` 아래에서는 `synthetic_examples/`의 합성 JSON·HTML·질문 목록·이미지만 공유한다. 실제 원본·문서 목록·파싱 결과·추출 이미지와 모든 벡터 DB는 공유 대상에서 제외한다.

`.gitignore`는 `/data/*`로 하위 디렉터리를 제외하고 `!/data/synthetic_examples/`로 예시 폴더를 허용한다. `/data/synthetic_examples/vector_store/`는 다시 제외한다. 부모인 `data/` 자체를 제외하면 그 안의 예외를 적용할 수 없으므로 이 구조를 유지한다.

Git 추적 예외는 파일을 추가할 수 있게 하는 설정이며 자동 스테이징·커밋을 뜻하지 않는다. 이미 제외 규칙과 별개로 추적 중인 파일이 있다면 규칙 변경만으로 추적이 해제되지는 않는다.

## 문서 id와 파일명

`document_id`는 `F000`~`F099` 범위의 문자열이다. 형식은 `F0[0-9]{2}`이다.
각 ID와 실제 원본의 대응은 팀에서 확정한 목록을 따른다.
현재 목록 100건 중 중복 두 쌍을 통합한 파싱 대상은 98건이다.
`F015`는 `F053`, `F046`은 `F021`로 통합하고 빠진 번호는 비워 둔다.
남기는 문서의 `metadata.organization`에는 두 기관명을 각각 리스트 원소로 보존한다.
파일명·공고번호·행의 정렬 순서로 ID를 임의 생성하거나 재배정하지 않는다.

문서 ID는 공고번호인 `metadata.notice_id`와 별개의 식별자다.
파싱 JSON의 파일명과 이미지 폴더명은 JSON의 `document_id`와 일치해야 한다.

```text
document_id: F001
파싱 JSON: data/parsed/F001.json
이미지 폴더: data/images/F001/
```

이 문서의 `F001`은 이름 규격을 설명하는 예시이며 특정 실제 원본에 ID를 배정한 것이 아니다.
데이터 파이프라인의 JSON 입력 검증은 ID 범위와 JSON 파일명의 일치를 검사하며 목록의 원본 대응까지 확인하지 않는다. 파싱 파이프라인은 CSV와 원본 파일명을 매칭하고 목록에 등록되지 않은 파일은 실패로 기록한다.

## json 안의 파일 참조

파일 참조는 프로젝트 루트 기준 상대 경로와 `/` 구분자를 사용한다.
각자의 컴퓨터에만 유효한 절대 경로와 파싱 JSON 파일 위치 기준의 상대 경로는 사용하지 않는다.
이미지 블록의 `content`는 경로가 아닌 파일명이며, 실제 상대 경로는 RAG 컨텍스트에서 조합한다.

| 필드 | 실제 데이터의 경로 규칙 |
| --- | --- |
| 문서의 `source_path` | `data/raw/documents/{원본파일명}` |
| 이미지 블록의 `content` | `image-001.png`처럼 디렉터리·드라이브가 없는 파일명 |
| RAG의 `context.image_directory` | 실제 데이터는 `data/images`, 합성 예시는 `data/synthetic_examples/images` |
| 블록의 `position.image_path` | 파서는 최종 상대 경로를 기록하고 파일명 일치를 검증한다. 데이터 준비·RAG에서는 선택 필드다. |

이미지는 문서별 폴더에 저장하고, 서로 다른 이미지의 파일명은 그 폴더 안에서 고유하게 지정한다.
파일명과 확장자는 파서가 실제로 저장한 파일과 일치해야 한다.
RAG는 `{image_directory}/{document_id}/{content}`를 조합하고 파일을 읽을 때 현재 프로젝트 루트와 결합한다.
데이터 파이프라인은 파일명 규격을 검증하고 청크·DB에 그대로 보존하며, 실제 이미지 파일은 읽지 않는다.

실제 문서의 경로 표현 예시는 다음과 같다.

```json
{
  "document_id": "F001",
  "source_path": "data/raw/documents/원본파일명.hwp",
  "blocks": [
    {
      "block_id": "image-001",
      "type": "image",
      "content": "image-001.png",
      "attributes": {
        "generated_image_caption": "검색에 사용할 이미지 설명"
      }
    }
  ]
}
```

위 JSON은 경로 필드의 발췌 예시다. 전체 입력에는 `metadata`의 필수 필드도 필요하다.
입력 형식은 [data_pipeline 모듈 가이드](../../src/data_pipeline/MODULE_GUIDE.md)를 따른다.
파싱 시 변환된 파일명을 기록하고 본문 이미지에 검색용 캡션을 생성한다. 빈 문자열은 의도적인 검색 제외를 뜻한다.

파싱 JSON의 `source_path`는 원본 파일을 가리키며, 검색 결과의 `parsed_document_file`은 `{document_id}.json`이다.
실제 데이터의 검색 결과에서는 `data/parsed/` 아래에서 해당 JSON을 찾는다.
`block_id`로 JSON 내부의 블록을 참조하고 이미지 루트·문서 ID·`content`의 파일명으로 이미지 파일을 찾는다.
컨텍스트에서 조합한 이미지 상대 경로는 반환 출처와 로그에 남기며 모델용 텍스트에는 포함하지 않는다.

## 합성 예시와 실행 설정

합성 예시에도 같은 ID·파일명 규칙을 사용하되 `data/synthetic_examples/` 아래에 보관한다.
예시 ID가 실제 문서 ID와 같아도 데이터와 DB를 서로 섞지 않는다.
예시의 이미지 경로는 `data/synthetic_examples/images/{document_id}/{image_filename}`이다.
이미지 블록의 `content`는 실제 데이터와 동일하게 파일명만 포함한다.
`F001.json`은 표지·목차·본문·일반 표·일정표(`schedule`)·흐름도(`diagram`)·이미지 중 각 종류를 한 블록씩 포함한다.
일정표는 `■` 표시와 기간 설명을, 흐름도는 `flowchart TD` 콘텐츠를 사용하며 원시 셀 서식 없이 전달한다.

`F000.json`은 가상도서관 사업의 합성 문서다. 제출 안내·데이터 이관 및 품질 검증·시범 운영 및 교육을 각각 별도의 텍스트 블록과 `position.section`으로 전달한다. 각 텍스트 블록은 기본 `chunk_size=1500`보다 길어 재귀 분할과 섹션 정보 보존을 확인할 수 있다. 표지·목차·일반 표·일정표·검수 흐름도도 포함하며 실제 이미지 블록은 없다.

F000은 F001과 기관·예산·제출 기한·제출 방식·검수 조건이 다르므로 여러 문서가 함께 검색될 때 근거를 구분하는지 확인하는 데 사용할 수 있다. 각 HTML은 같은 ID의 JSON을 읽기 쉽게 재구성한 열람용 문서다. HTML은 파이프라인 입력으로 사용하지 않는다.

`data/synthetic_examples/questions.json`은 예시 질문 문자열을 나열한 JSON 배열이다.
`notebooks/baseline/rag.ipynb`는 `data/questions.json` 또는 셀의 기본 질문 목록에서 0부터 시작하는 `question_index`로 질문을 선택한다.
이 파일은 합성 예시 JSON·HTML과 함께 Git으로 공유한다.

합성 예시를 따로 실행할 때는 `configs/data_pipeline.yaml`에서 다음 경로를 사용한다.

```yaml
input_path: data/synthetic_examples/parsed

storage:
  persist_directory: data/synthetic_examples/vector_store
  collection_name: rfp_chunks
```

기본 설정은 실제 데이터를 사용한다.

```yaml
input_path: data/parsed

storage:
  persist_directory: data/vector_store_04_split_tables
  collection_name: rfp_chunks
```

위 설정은 경로 항목의 발췌다. 청킹·임베딩 설정은 설정 파일의 값을 사용한다.
`configs/rag.yaml`의 `context.image_directory`도 예시 실행에서는 `data/synthetic_examples/images`, 실제 실행에서는 `data/images`로 지정한다.
디렉터리를 지정하면 하위 `.json` 파일을 재귀 탐색해 파일 경로순으로 처리한다. 각 JSON의 파일명은 하위 폴더에서도 `{document_id}.json`이어야 하며, 전체 입력에서 문서 ID가 고유해야 한다. 모든 문서를 검증한 뒤 임베딩하므로 잘못된 파일이나 ID 중복은 API 호출 전에 입력 오류로 알린다.
합성 예시 디렉터리를 입력으로 지정하면 F000과 F001을 함께 처리한다. 특정 문서만 재처리하려면 `data/synthetic_examples/parsed/F000.json`처럼 파일 경로를 지정한다. 입력 문서의 청크만 교체하고 나머지 문서의 저장본은 유지한다. JSON·HTML 파일을 만드는 것만으로 DB가 갱신되지는 않는다.
노트북도 같은 설정을 사용하며 실행 셀을 실행하면 실제 임베딩 API를 호출하고 지정한 DB를 갱신한다.

합성 예시의 원본·이미지 경로는 규격 확인용 참조일 수 있다. 현재 입력 검증은 참조 파일의 존재 여부를 검사하지 않는다.
실제 데이터를 공유할 때는 참조된 파일이 규격의 위치에 존재해야 한다.

## 공유 규칙

- 파싱 결과는 JSON과 그 JSON에서 참조하는 이미지를 함께 전달한다. 원본 열람이 필요하면 대응하는 `raw/documents/`와 목록도 포함한다.
- DB 공유본에는 생성에 사용한 파싱 JSON·이미지와 실행 설정을 함께 전달한다. 합성 예시 DB와 실제 데이터 DB를 구분한다.
- Chroma의 쓰기가 종료된 상태에서 DB 디렉터리 전체를 복사한다. 내부 파일을 개별적으로 선택하거나 이름을 변경하지 않는다.
- 받은 데이터는 프로젝트 루트의 `data/` 아래에 같은 구조로 배치한다. JSON에 기록한 상대 경로를 유지한다.
- JSON의 ID·콘텐츠·참조 경로를 바꿨다면 해당 입력으로 DB를 다시 생성해 저장된 청크와 원본의 연결을 맞춘다.

수신자는 목록의 ID, JSON 파일명과 `document_id`, 이미지 경로가 서로 일치하는지 확인한다.
사용한 코드 커밋과 설정을 공유본에 함께 기록해 생성 조건을 추적할 수 있게 한다.
