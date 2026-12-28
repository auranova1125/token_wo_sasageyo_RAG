"""LLM으로 절 제목을 정한다 (A안: 목차·별지·번호 규칙 대신 LLM이 제목과 level을 모두 정함).

finalize의 heading_fn 자리에 규칙(hwp_headings·pdf_headings) 대신 make_llm_headings(...)를 넣는다.
LLM은 블록을 나누거나 합치지 않고 제목 정보(heading_level·heading_text)만 붙인다.
그래서 청크는 규칙 방식과 같고 position.section만 달라진다.
LLM에 주는 것: 목차(toc 블록) + 책갈피(PDF, 있을 때만) + blocks 표(block_id | type | page_start | content 앞부분).
실험·결과: notebooks/ai_section.ipynb
"""

import re
from pathlib import Path

from pydantic import BaseModel

from parsing.llm import call_llm
from parsing.sections import block_text

TEXT_CHARS = (
    80  # LLM에게 보내는 text 블록은 앞 80자 (제목을 고르는 데는 앞부분이면 충분)
)
TABLE_CHARS = 60  # table·schedule·diagram 블록은 캡션 + 첫 줄 60자

INSTRUCTIONS = """너는 공공 제안요청서(RFP)의 구조를 분석한다. 한글(HWP)·PDF 문서에서 추출한 blocks를 보고 절 제목인 블록을 고른다.

[입력]
- 목차: 문서의 toc 블록 원문. toc 블록이 없으면 "(목차 없음)".
- 책갈피: PDF에만 있다. PDF 파일에 저장된 장·절 구조로, 열은 level, 제목, 쪽. 없으면 이 부분이 빠진다.
- blocks: 본문 블록 표. 열은 block_id, type, page_start(PDF만), content.
  - type은 text(본문 글), table(일반 표), schedule(일정표), diagram(조직도·흐름도 같은 도식형 표) 중 하나다.
  - content는 앞부분만 보인다: text는 앞 80자, table·schedule·diagram은 표 캡션과 첫 줄 60자까지.

[할 일]
절 제목인 text 블록마다 block_id, level(가장 큰 장이 1), title(제목 글자)을 문서 순서대로 답한다. table·schedule·diagram 블록은 고르지 않는다.

[규칙]
1. 목차가 있으면 목차 항목을 blocks에서 찾아 절 제목으로 고른다. 목차 항목은 본문에 목차 순서대로 나온다. level은 목차의 번호 체계를 따른다.
1-1. 책갈피가 있으면 목차와 함께 기준으로 쓴다. 책갈피의 level과 쪽은 파일에 저장된 값이라 믿을 만하다. 책갈피 항목은 적힌 쪽(또는 바로 앞뒤 쪽)이 page_start인 블록에서 찾는다. 목차와 책갈피가 다르면 본문에 실제로 있는 글을 따른다.
2. 목차에 없는 더 작은 제목(예: 가., 1), (1))도 고른다. level은 바로 위 제목보다 깊게 하되, 바로 위 목차 제목보다 최대 2단계 아래까지만.
3. 별지·붙임·별첨·서식·별표·첨부·양식 같은 부록 표시 줄(예: [별지 제1호 서식], 【붙임 2】, [서식 3호])도 절 제목이다. 표시 줄 바로 다음 text 블록이나 다음 table 블록 첫 줄에 서식 이름이 있으면 title에 "표시 이름" 형태로 함께 적는다. level은 목차에 같은 종류가 있으면 그 level, 부록을 모은 장 안이면 그 장 바로 아래.
4. 한 text 블록이 제목으로 시작하고 뒤에 다른 글이 이어지면(상자 안 글이 한 블록으로 합쳐진 경우) 그 블록을 고르고 title에는 제목 부분만 적는다. 예: "제안사 일반현황 가. 회사 개요 회사명:" → "제안사 일반현황".
5. 절 제목이 아닌 것: 문장으로 끝나는 글, 쌍점(:) 뒤에 값이 오는 항목(예: "사업기간: 6개월"), 비슷한 짧은 항목이 사이 내용 없이 3개 이상 이어지는 목록, 서식의 빈칸(날짜·서명란), 쪽 번호.
6. title은 문서에 있는 글자로만 쓴다. 새 말을 지어내지 않는다. 본문 제목에 번호가 없고 목차·책갈피에 번호가 있으면 그 번호를 앞에 붙인다. 제목 뒤의 ※ 안내문이나 쌍점 뒤 설명은 뺀다.
7. cover·toc·image 블록은 이미 빠져 있다. block_id에는 blocks에 있는 type이 text인 블록의 block_id만 쓴다."""


class Heading(BaseModel):
    """LLM 답 하나: block_id 블록이 level단계 절 제목, 제목 글자는 title."""

    block_id: str
    level: int
    title: str


class Headings(BaseModel):
    """LLM 답 전체. responses.parse에 넘기면 이 모양의 JSON으로만 답한다."""

    headings: list[Heading]


def one_line(s, n):
    """글을 한 줄로 펴고 앞 n자만 남긴다 (잘리면 끝에 …).
    입력: s 글(str), n 글자 수(int) / 출력: str"""
    s = re.sub(r"\s+", " ", s or "").strip()
    return s[:n] + ("…" if len(s) > n else "")


def toc_text(blocks):
    """LLM 입력의 목차: 목차로 분류된 블록의 글을 이어 붙인다.
    입력: blocks 블록 list / 출력: str (목차 없으면 빈 문자열)"""
    return "\n".join(
        block_text(b).strip()
        for b in blocks
        if b.get("part") == "toc" and b["type"] in ("text", "table")
    ).strip()


def bookmarks(path):
    """PDF 파일에 저장된 책갈피(장·절 구조)를 읽는다.
    입력: path 원본 파일 경로 / 출력: list [[level, 제목, 쪽], ...] (HWP·책갈피 없음이면 [])"""
    path = Path(path)
    if path.suffix.lower() != ".pdf":
        return []
    import pymupdf

    with pymupdf.open(path) as doc:
        return [
            [lv, title.strip(), page] for lv, title, page in doc.get_toc(simple=True)
        ]


def bookmark_text(path):
    """LLM 입력의 책갈피: '| level | 제목 | 쪽 |' 마크다운 표.
    입력: path 원본 파일 경로 / 출력: str (책갈피 없으면 빈 문자열)"""
    bm = bookmarks(path)
    if not bm:
        return ""
    rows = [f"| {lv} | {t.replace('|', '/')} | {p} |" for lv, t, p in bm]
    return "\n".join(["| level | 제목 | 쪽 |", "|---|---|---|"] + rows)


def body_ids(blocks, document_id):
    """본문 블록에 to_spec과 같은 방식으로 block_id를 매긴다 (본문 블록마다 1부터).
    입력: blocks 블록 list, document_id / 출력: dict {블록 위치(int): "F099-b0001", ...}"""
    ids, n = {}, 0
    for i, b in enumerate(blocks):
        if b.get("part") == "body":
            n += 1
            ids[i] = f"{document_id}-b{n:04d}"
    return ids


def blocks_table(blocks, document_id, with_page=False):
    """LLM 입력의 blocks: 본문 블록을 'block_id | type | (page_start |) content' 마크다운 표로. cover·toc·image는 뺀다.
    입력: blocks 블록 list, document_id, with_page page_start 열을 넣을지(PDF면 True) / 출력: str"""
    ids = body_ids(blocks, document_id)
    head = ["block_id", "type"] + (["page_start"] if with_page else []) + ["content"]
    rows = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for i, b in enumerate(blocks):
        if i not in ids or b["type"] not in ("text", "table"):
            continue
        if b["type"] == "text":
            kind, content = "text", one_line(b["text"], TEXT_CHARS)
        else:
            kind = (
                b["kind"] if b.get("kind") in ("diagram", "schedule") else "table"
            )  # 도식은 서식 없이 글자만
            first = next(
                (line for line in block_text(b).split("\n") if line.strip()), ""
            )
            content = one_line((b.get("caption") or "") + " " + first, TABLE_CHARS)
        page = [str(b.get("page") or "")] if with_page else []
        rows.append(
            "| "
            + " | ".join([ids[i], kind] + page + [content.replace("|", "/")])
            + " |"
        )
    return "\n".join(rows)


def build_input(blocks, document_id, path):
    """LLM에 보낼 입력 전체 = 목차 + 책갈피(PDF, 있을 때만) + blocks 표.
    입력: blocks 블록 list, document_id, path 원본 파일 경로 / 출력: str"""
    is_pdf = Path(path).suffix.lower() == ".pdf"
    parts = [f"## 목차\n{toc_text(blocks) or '(목차 없음)'}"]
    if bookmark_text(path):
        parts.append(f"## 책갈피\n{bookmark_text(path)}")
    parts.append("## blocks\n" + blocks_table(blocks, document_id, with_page=is_pdf))
    return "\n\n".join(parts)


# 제목에서 낱말(한글·영문·숫자·로마 숫자)만 뽑는 패턴
WORD = re.compile(r"[가-힣A-Za-z0-9ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+")


def grounded(title, blocks, i, guide):
    """지어낸 제목인지 검사: 제목의 낱말이 모두 그 블록·다음 두 블록·목차·책갈피에 있는가 (띄어쓰기 무시).
    입력: title 제목, blocks, i 블록 위치, guide 목차+책갈피 글 / 출력: bool (False면 버린다)"""
    near = (
        [blocks[i]["text"]] + [block_text(b) for b in blocks[i + 1 : i + 3]] + [guide]
    )
    pool = re.sub(r"\s+", "", " ".join(near))
    return all(w in pool for w in WORD.findall(title))


def make_llm_headings(document_id, path, force=False, log=None):
    """finalize에 넘길 heading_fn을 만든다. 검사를 통과한 LLM 답으로 블록에 제목 정보를 붙인다.
    입력: document_id, path 원본 파일 경로, force True면 LLM을 다시 부름, log 기록을 받을 dict(선택)
    출력: 함수 llm_headings(blocks) → {"llm_headings": 쓴 답 수} (blocks는 제자리 수정)"""

    def llm_headings(blocks):
        # 1. 남아 있던 제목 정보 지우기
        for b in blocks:
            for k in ("heading_level", "heading_text", "heading_from"):
                b.pop(k, None)
        # 2. LLM에 묻기 (저장한 답이 있으면 그것)
        saved = call_llm(
            "sections",
            document_id,
            INSTRUCTIONS,
            build_input(blocks, document_id, path),
            Headings,
            force,
        )
        heads = saved["answer"]["headings"]
        guide = toc_text(blocks) + "\n" + bookmark_text(path)
        where = {
            bid: i for i, bid in body_ids(blocks, document_id).items()
        }  # block_id → 블록 위치
        kept, dropped = 0, []
        # 3. 답 검사: 있는 text 블록인가, level ≥ 1인가, 지어내지 않았나 → 통과한 것만 붙인다
        for h in heads:
            i, ok = where.get(h["block_id"], -1), False
            if i >= 0 and blocks[i]["type"] == "text" and h["level"] >= 1:
                ok = grounded(h["title"], blocks, i, guide)
            if ok:
                blocks[i].update(
                    heading_level=h["level"],
                    heading_text=h["title"].strip(),
                    heading_from="llm",
                )
                kept += 1
            else:
                dropped.append(
                    {
                        **h,
                        "블록 글": one_line(blocks[i]["text"], 60)
                        if i >= 0 and blocks[i]["type"] == "text"
                        else None,
                    }
                )
        # 4. 토큰 수·버린 답 기록
        if log is not None:
            log[document_id] = {
                **saved["usage"],
                "답": len(heads),
                "쓴 답": kept,
                "버린 답": dropped,
            }
        return {"llm_headings": kept}

    return llm_headings
