"""표지·목차를 구분하고 목차 항목과 블록별 섹션 경로를 구성한다."""

import re

from ..block_text_conversion import IMG_MARK, block_text
from .table_processing import compact

TOC_MARK = re.compile(
    r"^[\W_]*(목\s*차|차\s*례|contents|table\s+of\s+contents)(?![가-힣A-Za-z])[\W_]*(.*)$",
    re.IGNORECASE,
)

TOC_LINE = re.compile(r"\S.*(\t|[.·…‥ㆍ]{3,}|\s{3,})\s*-?\s*\d{1,3}\s*-?\s*$")

TOC_ENTRY = re.compile(r"[^\t\s][^\t]*?\t\s*-?\s*\d{1,3}\s*-?(?=\s|$)")

TOC_LINE_LOOSE = re.compile(r"\S.*\s-?\s*\d{1,3}\s*-?$")

TOC_MAX_BLOCKS, TOC_MAX_CHARS = 120, 8000

COVER_MAX_BLOCKS, COVER_MAX_CHARS = 30, 3000


def lines_of(b):
    """블록의 글 줄 목록 (빈 줄과 [그림: …] 표시는 뺀다)."""
    return [
        l
        for l in (IMG_MARK.sub("", x) for x in block_text(b).split("\n"))
        if compact(l)
    ]


def toc_mark(line):
    """줄이 "목차" 표시면 표시 뒤에 붙은 나머지 글(없으면 "")을, 아니면 None을 돌려준다.
    "제안서 목차를 따른다"처럼 문장 속 "목차"는 표시로 보지 않는다 (줄 맨 앞이어야 하고, 뒤에 글이 있으면
    그 글이 쪽 번호 달린 목차 항목이어야 함)."""
    m = TOC_MARK.match(line.strip())
    if not m:
        return None
    rest = m.group(2).strip()
    if rest and not (TOC_ENTRY.search(rest) or TOC_LINE.search(rest)):
        return None
    return rest


def many_entries(b, n=3):
    """한 블록 안에 "제목⇥쪽" 항목이 n개 이상 붙어 있으면 목차 덩어리로 본다."""
    return (
        b["type"] in ("text", "table")
        and sum(len(TOC_ENTRY.findall(l)) for l in lines_of(b)) >= n
    )


def title_key(s):
    """제목 비교용: 글자·숫자만 남긴다 (문장부호·띄어쓰기 무시)."""
    return "".join(ch for ch in s if ch.isalnum())


def entry_key(line):
    """목차 항목 한 줄에서 첫 제목만 떼어 비교용으로 (탭·점선·긴 공백 뒤는 쪽 번호라 버림).
    kordoc처럼 쪽 번호 앞이 빈칸 하나인 경우("Ⅰ. 사업 개요 1")도 끝의 쪽 번호를 뗀다."""
    head = re.split(r"\t|[.·…‥ㆍ]{3,}|\s{3,}", IMG_MARK.sub("", line).strip())[0]
    return title_key(re.sub(r"\s+-?\s*\d{1,3}\s*-?\s*$", "", head))


def mark_lines(b):
    """블록 앞부분의 "목차" 표시가 몇 줄인지 (없으면 0). "목", "차"가 두 줄로 나뉜 경우(세로쓰기)는 2줄로 본다.
    돌려주는 값: (표시가 끝나는 줄 번호, 표시 뒤 같은 줄에 붙은 나머지 글)"""
    if b["type"] not in ("text", "table"):
        return 0, ""
    ls = lines_of(b)[:3]
    for i, l in enumerate(ls[:2]):
        if (rest := toc_mark(l)) is not None:
            return i + 1, rest
        if (
            i + 1 < len(ls)
            and len(compact(l)) == 1
            and (rest := toc_mark(l + ls[i + 1])) is not None
        ):
            return i + 2, rest
    return 0, ""


def loose_toc_block(b):
    """kordoc식 목차 덩어리인가: kordoc은 쪽 번호 앞을 빈칸 하나로 내보낸다 ("Ⅰ. 사업 개요 4").
    세 줄 이상, 80% 이상의 줄이 번호로 시작하고(Ⅰ. / 1. / 가. / [별지 1] …), 그중 절반 이상이 끝에 쪽 번호가 있으면 목차로 본다.
    (2026-12-18: kordoc 94개 중 11개에서 이 모양의 목차가 본문에 섞여 있었음. "목차" 표시 바로 앞뒤 블록에만 쓴다)"""
    if b["type"] not in ("text", "table"):
        return False
    ls = [
        l.strip() for l in lines_of(b) if not re.fullmatch(r"\[표 [\d-]+\]", l.strip())
    ]
    shaped = [l for l in ls if toc_shape(l)[0] != "없음"]
    paged = [l for l in shaped if TOC_LINE_LOOSE.search(l)]
    return (
        len(ls) >= 3
        and len(shaped) / len(ls) >= 0.8
        and len(paged) >= max(3, len(shaped) / 2)
    )


def split_cover_toc(blocks):
    """앞부분을 표지(cover)·목차(toc)·본문(body)으로 나눠 블록마다 "part"를 붙인다."""
    for b in blocks:
        b["part"] = "body"
    none = {"toc_found": False, "cover_blocks": 0, "toc_blocks": 0, "toc_end_by": ""}

    def looks_toc(b):
        ls = lines_of(b)
        if not ls:
            return False
        return (
            many_entries(b) or all(TOC_LINE.search(l) for l in ls) or loose_toc_block(b)
        )

    def is_mark(b):
        return mark_lines(b)[0] > 0

    def still_toc(k):
        """k번째 블록이 목차의 이어짐인가: 항목 줄·항목 덩어리, 다음 쪽의 "목차" 표시 반복,
        또는 쪽 번호 없는 장 제목 한 줄(예: "Ⅱ. 과업의 범위") 바로 뒤에 항목 줄이 오는 경우."""
        if k >= len(blocks):
            return False
        b = blocks[k]
        if b["type"] == "image":
            return k + 1 < len(blocks) and (
                looks_toc(blocks[k + 1]) or is_mark(blocks[k + 1])
            )
        if looks_toc(b) or is_mark(b):
            return True
        ls = lines_of(b)
        return (
            b["type"] == "text"
            and len(ls) == 1
            and len(compact(ls[0])) <= 30
            and k + 1 < len(blocks)
            and looks_toc(blocks[k + 1])
        )

    def accept(start, end, end_by):
        while still_toc(end):  # 목차가 여러 쪽·여러 표로 나뉜 경우 뒤쪽 조각까지
            end += 1
        size = sum(len(block_text(b)) for b in blocks[start:end])
        if end - start > TOC_MAX_BLOCKS or size > TOC_MAX_CHARS:
            return None
        if (
            start > COVER_MAX_BLOCKS
            or sum(len(block_text(b)) for b in blocks[:start]) > COVER_MAX_CHARS
        ):
            return None
        for b in blocks[:start]:
            b["part"] = "cover"
        for b in blocks[start:end]:
            b["part"] = "toc"
        return {
            "toc_found": True,
            "cover_blocks": start,
            "toc_blocks": end - start,
            "toc_end_by": end_by,
        }

    for mark in (i for i, b in enumerate(blocks[:300]) if is_mark(b)):
        start = mark
        while (
            start > 0
            and blocks[start - 1]["type"] != "image"
            and (many_entries(blocks[start - 1]) or loose_toc_block(blocks[start - 1]))
        ):
            start -= 1
        # 첫 항목 제목: 목차 구간 첫 블록부터 차례로, "목차" 표시 줄은 표시 뒤 나머지만 본다
        first_key, i = None, start
        while first_key is None and i < min(len(blocks), mark + 50):
            ls = lines_of(blocks[i])
            if i == mark:  # "목차" 표시 줄은 빼고, 표시 뒤에 붙은 글만 본다
                n, rest = mark_lines(blocks[i])
                ls = [rest] + ls[n:]
            for l in ls:
                if k := entry_key(l):
                    first_key = k
                    break
            i += 1
        end = None
        for j in range(max(i, mark + 1), min(len(blocks), mark + 400)):
            ls = lines_of(blocks[j])
            if (
                ls
                and title_key(ls[0]) == first_key
                and not TOC_LINE.search(ls[0])
                and not many_entries(blocks[j])
            ):
                end = j  # 첫 항목 제목이 쪽 번호 없이 다시 나오면 본문 시작
                break
        end_by = "첫 항목 재등장"
        if end is None:
            # 첫 항목이 본문에 같은 모양으로 다시 안 나오면(예: 본문 제목이 제목 상자에 두 줄로 들어 있음),
            # "목차" 블록 뒤로 쪽 번호가 붙은 줄만 이어지는 동안을 목차로 본다
            end = mark + 1  # 뒤쪽 항목 줄은 accept에서 이어 붙인다
            end_by = "쪽 번호 줄"
        got = accept(start, end, end_by)
        if got:
            return got

    # "목차" 표시가 없거나 그림인 문서: 끝에 쪽 번호가 붙은 한 줄짜리 글(예: "1. 사업 개요⇥1")이
    # 3개 이상 이어지거나, 항목이 3개 이상 붙은 덩어리가 있는 첫 구간을 목차로 본다
    run = []
    for i, b in enumerate(blocks[:300]):
        t = block_text(b).strip()
        if (
            b["type"] == "text" and "\n" not in t and TOC_LINE.search(t)
        ) or many_entries(b):
            run.append(i)
            continue
        if len(run) >= 3 or any(many_entries(blocks[k]) for k in run):
            break
        run = []
    if run and (len(run) >= 3 or any(many_entries(blocks[k]) for k in run)):
        return accept(run[0], run[-1] + 1, "쪽 번호 줄(표시 없음)") or none
    return none


def assign_section_paths(blocks):
    """블록마다 자기가 속한 제목들의 목록(예: ["Ⅲ. 제안요청", "2. 기능 요구사항"])을 붙인다.
    청크를 나눌 때 "이 내용이 문서 어디에 있는지"를 함께 넘기려는 것이다 (쪽 번호를 대신함)."""
    path = []  # [(단계, 제목 글자), ...]
    for b in blocks:
        lv = b.get("heading_level") if b["type"] == "text" else None
        if lv and b.get("part") == "body":
            # 같은 단계이거나 더 깊은 제목은 지우고 새 제목을 넣는다 (단계를 건너뛰어도 형제가 부모·자식으로 붙지 않음)
            # 목차로 찾은 제목은 heading_text(목차 번호를 붙인 글자)를 쓴다
            path = [p for p in path if p[0] < lv] + [
                (lv, (b.get("heading_text") or b["text"]).strip())
            ]
        b["heading_path"] = [t for _, t in path]


TOC_SHAPES = [
    (
        "괄호",
        re.compile(
            r"^(\[[^\]]{1,20}\]|【[^】]{1,20}】|〔[^〕]{1,20}〕|<[^>]{1,12}>)\s*"
        ),
    ),  # [별지 1], 【붙임】
    ("장", re.compile(r"^제\s*\d+\s*[장편]\s*")),
    ("로마자", re.compile(r"^([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|[IVX]{1,4}(?=\s*[.)]))\s*[.)]?\s*")),
    ("1.1", re.compile(r"^\d{1,2}\.\d{1,2}\.?\s*")),
    ("숫자)", re.compile(r"^\d{1,2}\)\.?\s*")),
    ("숫자", re.compile(r"^\d{1,2}(\.\s*|\s+)(?=[가-힣A-Za-z(\[【])")),
    (
        "가.",
        re.compile(r"^[가-하](\.\s*|\s+(?=\S))"),
    ),  # 제목 상자에서는 "가 추진조직"처럼 점이 빠지기도 함
    ("가)", re.compile(r"^[가-하]\)\s*")),
]

TOC_SPLIT = re.compile(r"\t|\s*\|\s*|[.·…‥ㆍ]{3,}|\s{3,}")

TOC_JOINED = re.compile(r"\s+(?=[\[【〔]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]\s*\.|\d{1,2}\.\s+[가-힣])")


def toc_shape(t):
    """제목 앞 번호 모양과 번호를 뗀 나머지. 번호가 없으면 ("없음", t)."""
    for name, pat in TOC_SHAPES:
        m = pat.match(t)
        if m:
            return name, t[m.end() :]
    return "없음", t


def toc_core(t, drop_paren=False):
    """목차 항목과 본문 제목을 맞춰 보는 글자: 앞 번호(최대 2개, 예: "【별지 1】 1.")를 떼고 글자·숫자만.
    drop_paren=True면 괄호 설명도 뗀다 (본문에만 붙은 "(mtrace.go.kr)", "(A4)" 등)."""
    rest = t.strip()
    if drop_paren:
        rest = re.sub(r"\([^)]*\)", "", rest)
    for _ in range(2):
        shape, r = toc_shape(rest)
        if shape == "없음" or not title_key(r):
            break
        rest = r.strip()
    return title_key(rest)


def parse_toc(blocks):
    """목차(part=toc) 블록을 항목 목록으로 바꾼다."""
    entries = []
    for b in blocks:
        if b.get("part") != "toc":
            continue
        for line in lines_of(b):
            rest = toc_mark(line)
            line = rest if rest is not None else line
            for seg in TOC_SPLIT.split(line):
                seg = seg.strip()
                m = re.match(r"^-?\s*(\d{1,3})\s*-?(?:\s+(.*))?$", seg)
                if (
                    m
                    and entries
                    and entries[-1]["page"] is None
                    and (m.group(2) is None or toc_shape(m.group(2))[0] != "없음")
                ):
                    entries[-1]["page"] = int(
                        m.group(1)
                    )  # 앞 항목의 쪽 번호 (+ 같은 칸에 붙은 다음 항목)
                    seg = (m.group(2) or "").strip()
                for part in TOC_JOINED.split(seg):
                    part = part.strip()
                    if not title_key(part):
                        continue
                    page = None
                    mm = re.match(
                        r"^(.*\S)\s+-?\s*(\d{1,3})\s*-?$", part
                    )  # "Ⅰ. 사업 개요 1"
                    if mm and toc_core(mm.group(1)):
                        part, page = mm.group(1), int(mm.group(2))
                    shape, _ = toc_shape(part)
                    if not toc_core(part) and shape != "괄호":
                        continue
                    entries.append({"title": part, "shape": shape, "page": page})
    order = []
    for e in entries:
        if e["shape"] not in ("괄호", "없음") and e["shape"] not in order:
            order.append(e["shape"])
    prev = 0
    for e in entries:
        if e["shape"] == "괄호":
            e["level"] = 1
        elif e["shape"] == "없음":
            e["level"] = (2 if prev <= 1 else prev) if order else 1
        else:
            e["level"] = order.index(e["shape"]) + 1
        prev = e["level"]
    return entries
