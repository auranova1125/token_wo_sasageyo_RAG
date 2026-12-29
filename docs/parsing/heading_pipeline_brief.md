# llm 절 제목 판별 흐름도 설계안

> 2026년 12월 23일에 작성한 A안의 도식 요청 기록이다. 당시 함수명과 실험 조건을 기준으로 작성했다. 현재 구조와 실행 방법은 [파싱 모듈 설명](../../src/parsing/MODULE_GUIDE.md)에서 확인할 수 있다.

이 파일은 **지금 짜여진 파이프라인을 도식으로 그리기 위한 배경 설명**이다. 아래 내용만 보고 그릴 수 있도록 구조, 오가는 자료의 모양, 함수 이름을 정리했다.
관련 코드와 실험은 [절 제목 판별 노트북](../../notebooks/experiments/section/ai_section.ipynb), [파싱 모듈](../../src/parsing/), [데이터 파이프라인](../../src/data_pipeline/)에서 확인할 수 있다.

> ⚠️ RFP 원문은 비밀유지 대상이다. 도식에는 원문 문장을 쓰지 말고 `글 A`, `표 X`, `Ⅲ. 제안요청 내용`처럼 짧은 표시나 기호만 써 주면 좋겠다.
> ⚠️ 이 문서에 없는 단계나 기능을 지어내지 말아 주면 좋겠다. 확실하지 않으면 "?"로 남겨 두면 된다.

---

## 1. 설계 배경

- 공공입찰 제안요청서(RFP) 100개(HWP 96, PDF 4)로 RAG Q&A 시스템을 만드는 팀 프로젝트의 **파싱 단계**다. 원본 파일을 팀 공통 규격 JSON(블록 목록)으로 바꾼다.
- 블록마다 붙는 **절 경로**(`position.section`, 예: `Ⅲ. 제안요청 내용 > 2. 장비 요구사항`)를 지금까지는 규칙(목차·별지·번호 모양)으로 정했다. 규칙으로 못 잡는 경우가 계속 나와서, **그 자리에 LLM(`gpt-6-luna`)을 넣어 보는 실험**을 하고 있다. 이것이 A안이다.
- 핵심은 **파이프라인의 한 칸(제목 판단)만 바꿔 끼운다**는 점이다. 앞뒤 단계는 그대로다.

---

## 2. 파싱과 데이터 준비 흐름

```
원본 파일  data/raw/documents/*.hwp | *.pdf      (+ 메타데이터 data/raw/data_list.csv)
  │
  ├─ HWP ─▶ [1] 추출  extract_hwp_rich  (olefile로 한글 파일 내부 레코드를 읽음: 문단·표·칸·그림·수식)
  └─ PDF ─▶ [1] 추출  extract_pdf       (PyMuPDF: 글·표·그림, 쪽 번호)
  │
  ▼  블록 list  (블록 = 글 / 표 / 그림 하나, dict)
[2] 공통 정리  finalize   (HWP·PDF 공통, 순서대로)
  ① 표 다듬기: 보이지 않는 얇은 줄 합치기, 빈 행·열 지우기
  ② 표 종류 구분 classify_table: 꾸미기용 상자 / 일정표(schedule) / 도식(diagram, 조직도·흐름도) / 일반 표
     - 꾸미기용 상자는 글 블록으로 바꿔 제목 판단 대상에 넣는다
  ③ 표지·목차 분리 split_cover_toc: 블록마다 part = cover / toc / body
  ④ ★ 제목 판단 heading_fn   ← 여기를 바꿔 끼운다
       규칙 방식: hwp_headings / pdf_headings (목차 맞추기 + 별지 규칙 + 번호 모양 규칙)
       LLM 방식:  make_llm_headings(did)  (3절)
     결과: 제목인 글 블록에 heading_level(단계), heading_text(제목 글자)가 붙는다
  ⑤ 절 경로 add_heading_path: 위의 제목들을 쌓아 블록마다 heading_path를 만든다
  ⑥ 중복 그림 정리 dedup_images
  │
  ▼
[3] 규격 변환  to_spec
  블록마다 block_id(F084-b0012), type(cover/toc/text/table/schedule/diagram/image), content,
  position {section(=절 경로), page_start, page_end, image_path}, attributes
  │
  ▼
[4] 규격 검사  validate   (위반 목록이 비어 있어야 정상)
  │
  ▼
data/parsed/{문서}.json  +  data/images/{문서}/*.png
  │   ─────────── 여기부터 팀의 다른 사람 담당 (main 브랜치 src/data_pipeline) ───────────
  ▼
[5] 청킹 chunk_document : 블록 하나씩 처리, 블록끼리 합치지 않음
     - 표지·목차 블록은 뺀다
     - 표·일정표·도식·그림: 블록 하나 = 청크 하나
     - 글: 1500자로 자르고 150자 겹침 (짧으면 그대로 청크 하나)
     - 청크마다 원래 블록의 position(절 경로 포함)을 복사
  ▼
[6] 임베딩 (text-embedding-3-small, 청크 content만 임베딩)  →  [7] Chroma 벡터 DB (data/vector_store/)
```

**도식에서 강조할 점**
- ④ 한 칸만 규칙 ↔ LLM으로 바뀐다. LLM은 블록을 나누거나 합치지 않고 제목 표시만 붙이므로, 뒤의 청크 수·내용은 같고 **절 경로 값만 달라진다**.
- 절 경로는 ⑤ → [3] `position.section` → [5] 청크마다 복사, 이렇게 흘러간다.

---

## 3. llm 제목 판별과 결과 검증

```
블록 list (part가 나뉜 상태)
  │
  ▼
(1) 남아 있던 제목 표시 지우기
  │
  ▼
(2) LLM 입력 만들기  build_input
     [목차]      toc_text       : part == toc 블록의 글. 없으면 "(목차 없음)"
     [책갈피]    bookmark_text  : PDF에 저장된 장·절 구조 (PDF 중 F012·F039만 있음). HWP는 없음
     [본문 블록] block_lines    : 블록마다 한 줄 "번호⇥종류⇥(p쪽⇥)앞부분"
                                   종류 = T(글) / 표 / 도식
                                   앞부분 = 글 80자, 표·도식 60자까지만 (토큰 절약: 전문이면 문서당 약 5.4만 → 약 1.5만 토큰)
                                   PDF만 쪽 번호를 붙임 (책갈피 쪽과 맞춰 보게)
                                   표지·목차·그림 블록은 넣지 않음
  │
  ▼
(3) LLM 호출  call_llm(task="sections")
     - 지시문 INSTRUCTIONS(규칙 7개: 목차 우선, 책갈피 활용, 작은 제목, 별지·서식, 상자 안 제목, 제목 아닌 것, 지어내지 않기)
     - 답 형식을 강제: Headings = [{block: 번호, level: 단계, title: 제목}, ...]  (structured output)
     - store=False: OpenAI 쪽에 응답을 남기지 않음
     - 캐시: 모델+지시문+입력의 해시(key)가 같으면 저장한 답을 씀
             저장 위치 data/processed/llm_sections/sections/{문서}.json
  │
  ▼
(4) 답 검사 (답 하나씩)
     - block이 본문 글 블록 번호인가?     아니면 버림
     - level ≥ 1 인가?                   아니면 버림
     - grounded: 제목의 낱말이 모두 그 블록·다음 두 블록·목차·책갈피 글 안에 있는가?   아니면 버림 (지어낸 제목)
  │
  ├─ 통과 ─▶ 그 블록에 heading_level, heading_text, heading_from="llm" 붙이기  → finalize ⑤ 절 경로로
  └─ 버림 ─▶ LOG[문서]["버린 답"]에 기록 (토큰 수도 함께)
```

**같은 `call_llm`을 나중에 도식 작업에도 쓴다** (아직 안 함, 점선으로 그려 주면 좋겠다)
- `task="diagrams"`: ② 에서 도식(diagram)으로 분류된 표를 Mermaid `flowchart TD`로 바꾸는 작업.
- 도식으로 바꿀 때는 서식(칸 위치·테두리)을 쓰고, 절 제목을 정하는 LLM에게는 서식을 빼고 `도식` 표시와 글자만 준다.

---

## 4. 규칙 방식과 llm 방식의 비교

```
문서 하나 (예: F084)
  ├─▶ 추출 → finalize(heading_fn = 규칙) → to_spec → validate → 결과 "규칙"
  └─▶ 추출 → finalize(heading_fn = LLM)  → to_spec → validate → 결과 "LLM"
        (두 번 추출하는 이유: finalize가 블록과 그림 파일을 고치므로 서로 섞이지 않게)
  │
  ▼
비교 (같은 채점 함수를 두 결과에 똑같이)
  - toc_score: 목차 항목을 본문 제목과 차례대로 맞춰 "목차 찾음 n/N", "단계 맞음"
  - 경로 다른 블록 수 (block_id가 같으므로 블록끼리 절 경로를 비교)
  - 제목 수, 규격 위반 수, LLM이 버린 답 수, 입력·출력 토큰
  - section_diff / around: 절 경로가 다른 곳을 나란히 보기
  │
  ▼
순서: F084 한 문서로 먼저 확인 → 18개 실험 문서 → (결과가 좋으면) 100개
  18개 = 실험 문서 10개(D01~D10) + 상자 서식 3개(F002, F084, F094) + 목차 없음 1개(F017) + PDF 4개(F007, F012, F039, F050)
```

실험 결과 JSON은 `data/parsed`에 저장하지 않는다. 비교만 하고, 채택이 결정되면 파이프라인에 넣는다.

---

## 5. 도식 구성과 표기 규칙

1. **전체 파이프라인** (2절): 원본 → 추출(HWP/PDF 갈래) → finalize 칸들 → to_spec → validate → JSON → 청킹 → 임베딩 → 벡터 DB.
   - ④ 제목 판단 칸을 눈에 띄게 하고, "규칙 / LLM" 두 부품 중 하나를 끼우는 모양으로.
   - 파싱 담당 범위와 팀의 다른 담당 범위(청킹 이후)를 구역으로 나눠 주면 좋겠다.
2. **LLM 제목 판단 확대** (3절): 입력 세 덩어리(목차 / 책갈피 / 본문 블록) → call_llm(캐시 갈림길: 저장한 답 있음 → 바로 / 없음 → API) → 답 검사 갈림길(통과 / 버림) → 블록에 제목 표시.
   - HWP와 PDF의 입력 차이(책갈피, 쪽 번호)가 보이게.
   - 나중의 도식 작업(`task="diagrams"`)이 같은 call_llm을 쓰는 것을 점선으로.
3. **실험 비교 흐름** (4절): 한 문서가 두 갈래로 처리되어 같은 채점으로 비교되는 모양.

형식은 Mermaid(`flowchart TD` / `flowchart LR`)면 좋겠다. 깃허브와 노션에 그대로 붙일 수 있다. 칸 안의 글은 한국어로, 함수 이름은 괄호 안에 작게 넣어 주면 된다.
