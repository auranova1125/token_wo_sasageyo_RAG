"""표지·목차·절 제목을 판별하고 블록별 제목 경로를 구성한다."""

import re

from .images import IMG_MARK
from .tables import cell_text, compact, to_grid

TOC_MARK = re.compile(
    r"^[\W_]*(목\s*차|차\s*례|contents|table\s+of\s+contents)(?![가-힣A-Za-z])[\W_]*(.*)$",
    re.IGNORECASE,
)


TOC_LINE = re.compile(r"\S.*(\t|[.·…‥ㆍ]{3,}|\s{3,})\s*-?\s*\d{1,3}\s*-?\s*$")


TOC_ENTRY = re.compile(r"[^\t\s][^\t]*?\t\s*-?\s*\d{1,3}\s*-?(?=\s|$)")


TOC_LINE_LOOSE = re.compile(r"\S.*\s-?\s*\d{1,3}\s*-?$")


TOC_MAX_BLOCKS, TOC_MAX_CHARS = 120, 8000


COVER_MAX_BLOCKS, COVER_MAX_CHARS = 30, 3000


def block_text(b):
    if b["type"] == "text":
        return b["text"]
    if b["type"] == "table":
        return "\n".join(
            " ".join(t for t in row if t) for row in to_grid(b, repeat=False)
        )
    return ""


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
    """앞부분을 표지(cover)·목차(toc)·본문(body)으로 나눠 블록마다 "part"를 붙인다.

    - 목차 시작: 앞쪽 300블록 안에서 "목차/차례/CONTENTS" 표시가 있는 블록 (toc_mark).
      꾸밈 기호(- 목 차 -, 【목차】, <목차>), 같은 줄의 그림 표시, 표시 뒤에 붙은 항목, "목"·"차"가 두 줄로
      나뉜 세로쓰기까지 허용한다 (mark_lines).
      표시 바로 앞 블록이 "제목⇥쪽" 항목 덩어리면(표 안 목차가 표시보다 먼저 나온 경우) 거기서부터 목차로 본다.
    - 목차 끝: 목차의 첫 항목 제목이 쪽 번호 없이 본문에 다시 나오기 직전까지.
      첫 항목 제목은 탭·점선 앞부분만 쓰고(예: "Ⅰ. 사업 개요⇥1" → "Ⅰ. 사업 개요"), 비교할 때는 문장부호·띄어쓰기를
      무시한다 ("Ⅰ. 사업 개요" = "Ⅰ 사업개요"). 쪽 번호가 없는 목차도 이 방법으로 끝을 찾는다.
      첫 항목이 다시 안 나오면, 표시 뒤로 쪽 번호 달린 줄(또는 항목 덩어리)만 이어지는 동안을 목차로 본다.
    - "목차" 표시가 없으면: 끝에 쪽 번호가 붙은 한 줄짜리 글이 3개 이상 이어지거나,
      한 블록에 "제목⇥쪽" 항목이 3개 이상 붙은 덩어리가 있는 첫 구간을 목차로 본다.
    - 안전장치: 목차로 잡힌 구간이 TOC_MAX_BLOCKS 블록이나 TOC_MAX_CHARS 글자를 넘거나, 그 앞(표지)이
      COVER_MAX_BLOCKS 블록이나 COVER_MAX_CHARS 글자를 넘으면 잘못 잡은 것으로 보고 다음 "목차" 표시를 본다
      (본문 속 "§ 목차"처럼 제안서 목차 양식을 목차로 잡아 앞쪽 본문을 표지로 만드는 일을 막음).
    - 표지: 목차 앞의 블록. 목차가 없으면 표지도 없는 것으로 둔다 (본문을 잘못 자르지 않도록).
    [결정] 표지는 본문 글에 남긴다 (사업명이 표지에 있음). 목차는 본문 글에서 빼고 따로 보관한다
    (제목을 한 번 더 적은 것이라 토큰만 늘어남).
    돌려주는 값: 기록용 정보 {"toc_found", "cover_blocks", "toc_blocks", "toc_end_by"}
    """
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


def add_heading_path(blocks):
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
    """목차(part=toc) 블록을 항목 목록으로 바꾼다.
    돌려주는 값: [{"title": 목차의 제목 글자, "shape": 번호 모양, "page": 인쇄 쪽 번호 또는 None, "level": 단계}]

    - 한 줄에 한 항목("Ⅰ. 사업 개요⇥1"), 쪽 번호 앞이 빈칸 하나("Ⅰ. 사업 개요 1"), 여러 항목이 한 줄에 붙은 경우
      ("Ⅰ. 사업 개요⇥1 1. 추진 개요⇥1 …", olefile에서 목차가 한 문단·한 칸일 때) 모두 읽는다.
    - 단계: 목차에 처음 나온 번호 모양 순서대로 1, 2, 3… [별지]·【붙임】 같은 괄호 항목은 1단계(부록).
      번호가 없는 항목(olefile에서 자동 번호가 빠진 경우)은 바로 앞 항목과 같은 단계, 앞이 1단계면 2단계로 본다."""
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


def toc_marker(t):
    """제목 앞 번호 부분 (예: "[별지 1]", "4."). 번호가 없으면 ""."""
    shape, rest = toc_shape(t.strip())
    return "" if shape == "없음" else t.strip()[: len(t.strip()) - len(rest)].strip()


def toc_same(entry_title, block_text):
    """목차 항목과 본문 글이 같은 제목인가 (그대로 비교 + 괄호 설명을 떼고 비교)."""
    ec = toc_core(entry_title) or title_key(entry_title)
    bc = toc_core(block_text) or title_key(block_text)
    return toc_match(ec, bc) or toc_match(
        toc_core(entry_title, True), toc_core(block_text, True)
    )


NOTE_TAIL = re.compile(r"\s+※|\s+:\s")


def drop_note(text):
    """본문 제목 뒤에 붙은 ※·: 안내문을 뗀 앞부분. 안내문이 없으면 그대로."""
    return NOTE_TAIL.split(text, maxsplit=1)[0].strip()


def toc_label(t):
    """별지·붙임·별첨 표시를 (종류, 번호)로. 표시로 시작하지 않으면 None. 예: "[별지 2-1] 가격제안서" → ("별지", "2-1")"""
    m = ATTACHMENT.match(t.strip())
    return attachment_label(m) if m else None


def toc_hit(entry_title, block_text, way):
    """[목차 항목 ↔ 본문 글 맞추기] toc_headings가 쓴다. way 방법으로 맞으면 True.
    - "글": toc_same (같은 제목)
    - "안내문 뗌": 본문 제목 뒤의 ※·: 안내문을 떼고 toc_same (D02 "5. 입찰서류 및 제안서 제출서류 ※ 자세한 사항은 …") (2026-12-22)
    - "번호": 목차 항목이 [별지 n]·[붙임 n]·[별첨 n]이면 종류와 번호가 같은 본문 줄 (2026-12-22)
       본문 서식 이름은 목차와 자주 다르다: 글자 사이를 띄운 "서 약 서", 가운뎃점 차이, "가격제안서 표지" ↔ "가 격 제 안 서",
       번호만 한 줄에 있고 이름은 다음 줄·표에 있는 경우 (D02 별지 7개, D10 붙임 2개).
    "안내문 뗌"과 "번호"는 "글"로 못 찾은 항목에만, 앞뒤 항목 사이에서만 쓴다 (toc_headings 2번)."""
    if way == "글":
        return toc_same(entry_title, block_text)
    if way == "안내문 뗌":
        cut = drop_note(block_text)
        return cut != block_text.strip() and toc_same(entry_title, cut)
    label = toc_label(entry_title)
    return bool(label) and toc_label(block_text) == label


def toc_match(entry_core, block_core):
    """목차 항목과 본문 글이 같은 제목인가. 같거나, 한쪽이 다른 쪽으로 시작하고 길이가 60% 이상 비슷하면
    같다고 본다 (목차 끝에서 잘린 항목, 본문에만 붙은 꼬리 글 등). 괄호 설명은 toc_same에서 따로 떼고 비교한다."""
    if not entry_core or not block_core:
        return False
    if entry_core == block_core:
        return True
    short, long_ = sorted((entry_core, block_core), key=len)
    return (
        len(short) >= 4 and long_.startswith(short) and len(short) / len(long_) >= 0.6
    )


ATTACHMENT = re.compile(
    r"^\s*(?:별지\s*서식|붙\s*임)?\s*([\[【〔<]\s*(별\s*지|붙\s*임|별\s*첨)\s*(?:서식|양식)?\s*(?:제\s*)?"
    r"(\d+(?:\s*-\s*\d+)?)\s*호?\s*(?:서식|양식)?\s*(?:\(계속\))?\s*[\]】〕>])\s*(.*)$"
)


NOT_TITLE_END = re.compile(r"(에|을|를|따름|참조|참고|준용)\s*$|\.{3,}|다\s*\.\s*$")


BLANK_DATE = re.compile(r"^\s*20\d{0,2}\s*\.?\s*년\s*\d{0,2}\s*월")


CHAPTER_OF_ATTACHMENTS = re.compile(r"별\s*지|붙\s*임|별\s*첨|첨\s*부|서\s*식")


def attachment_match(text):
    """글이 별지·붙임·별첨 제목 줄이면 정규식 결과를, 아니면 None을 돌려준다 (한 줄, 60자 이하, 문장 아님)."""
    text = text.strip()
    if (
        "\n" in text
        or len(text) > 60
        or NOT_TITLE_END.search(text)
        or SENTENCE_END_TOC.search(text)
    ):
        return None
    return ATTACHMENT.match(text)


def attachment_label(m):
    """별지 표시를 (종류, 번호)로. 괄호 모양과 "제·호·서식" 차이는 없앤다: 【별지 1】 = [별지 제1호 서식] = ("별지", "1")"""
    return compact(m.group(2)), compact(m.group(3))


def attachment_name(block):
    """표시만 있는 별지 줄 다음 블록에서 서식 이름을 찾는다. 짧은 글이거나, 표의 첫 줄 절반 이상을 차지한 칸의 첫 줄."""
    if block["type"] == "text":
        name = block["text"].strip()
    elif block["type"] == "table" and block["cells"]:
        first = min(block["cells"], key=lambda c: (c["row"], c["col"]))
        if first["colspan"] * 2 <= block["cols"] or block["rows"] < 2:
            return ""
        name = (cell_text(first).strip().splitlines() or [""])[0]
    else:
        return ""
    name = re.sub(r"\s+", " ", re.sub(r"^※\s*", "", name)) if "\n" not in name else ""
    ok = (
        2 <= len(name) <= 40
        and re.match(r"[가-힣A-Za-z0-9(「]", name)
        and not NOT_TITLE_END.search(name)
        and not SENTENCE_END_TOC.search(name)
        and not ATTACHMENT.match(name)
    )
    return name if ok else ""


def attachment_headings(blocks):
    """별지·붙임·별첨 줄을 제목으로 정한다. toc_headings가 목차 제목을 정한 뒤에 부른다. 돌려주는 값: 새로 정한 제목 수

    왜: 번호 규칙은 "1.", "가." 같은 모양만 알아서 "[별지 제1호 서식]"을 지나쳤고, 별지 내용이 모두 앞 절에 속한 것으로
        기록됐다 (F034는 별지 158블록이 전부 "제4장 작업중지… > 라. 사전승인…" 아래로 들어감).
    1. 목록은 뺀다: 별지 줄이 연달아 붙어 있고 같은 번호가 뒤에 또 나오면, 앞의 것은 "붙임 목록"이고 뒤의 것이 진짜다.
    2. 제목 글자: 표시만 있는 줄이면 바로 다음의 서식 이름을 붙인다 → "[별지 제8호 서식] 제안요구사항 수용 조견표"
    3. 단계는 위에서부터 처음 맞는 것:
       ① 같은 종류(별지끼리, 붙임끼리)가 목차에 있으면 그 단계
       ② 지금 장이 "10 별지서식 및 붙임"처럼 별지를 모은 장이거나, 뒤에 다른 장이 더 있으면 그 장 아래(2단계)
       ③ 본문이 다 끝나고 별지만 이어지면 마지막 장의 내용이 아니므로 1단계
       ②·③에서 같은 장 안에 "붙임 1 → 별지 1~11 → 붙임 2"처럼 다른 종류 사이에 끼어 있으면 앞의 것에 딸린 서식이므로 한 단계 더 아래.
    목차로 이미 제목이 된 줄은 그대로 둔다."""
    found = {
        i: m
        for i, b in enumerate(blocks)
        if b["type"] == "text"
        and b.get("part") == "body"
        and (m := attachment_match(b["text"]))
    }
    label = {i: attachment_label(m) for i, m in found.items()}
    found = {
        i: m
        for i, m in found.items()
        if not (
            (i - 1 in label or i + 1 in label)
            and any(label[k] == label[i] for k in label if k > i)
        )
    }
    toc = [
        (i, b["heading_level"], b.get("heading_text") or b["text"])
        for i, b in enumerate(blocks)
        if b.get("heading_from") == "toc"
    ]
    chapters = [(i, t) for i, lv, t in toc if lv == 1 and not ATTACHMENT.match(t)]
    toc_level = {}  # 종류 → 목차에서의 단계
    for _, lv, t in toc:
        if m := ATTACHMENT.match(t):
            toc_level.setdefault(attachment_label(m)[0], lv)
    order = [(i, label[i][0]) for i in found]
    n = 0
    for i, m in found.items():
        b = blocks[i]
        if b.get("heading_from") == "toc":
            continue
        nxt = blocks[i + 1] if i + 1 < len(blocks) else {"type": ""}
        same = (
            ATTACHMENT.match(nxt.get("heading_text") or "")
            if nxt.get("heading_from") == "toc"
            else None
        )
        text = re.sub(r"\s+", " ", b["text"].strip())
        if same and attachment_label(same) == label[i]:
            text = nxt["heading_text"]  # 다음 줄이 목차로 찾은 같은 별지의 이름
        elif not m.group(4) and i + 1 not in found and (name := attachment_name(nxt)):
            text += " " + name
        kind = label[i][0]
        if kind in toc_level:
            level = toc_level[kind]
        else:
            now = next((t for k, t in reversed(chapters) if k < i), None)
            level = (
                2
                if now is not None
                and (
                    CHAPTER_OF_ATTACHMENTS.search(now)
                    or any(k > i for k, _ in chapters)
                )
                else 1
            )
            start = max(
                (k for k, _ in chapters if k < i), default=-1
            )  # 같은 장 안의 별지끼리만 비교
            end = min((k for k, _ in chapters if k > i), default=len(blocks))
            here = [(k, t) for k, t in order if start < k < end]
            first = next(k for k, t in here if t == kind)
            if {t for k, t in here if k < first} & {
                t for k, t in here if k > i and t != kind
            }:
                level += 1
        b["heading_level"], b["heading_text"], b["heading_from"] = (
            level,
            text,
            "attachment",
        )
        n += 1
    return n


def toc_headings(blocks, rule_fn=None, extra_depth=2):
    """[제목 계층, 목차 사용] 목차 항목을 본문에서 차례로 찾아 제목으로 정하고, 목차에 없는 더 작은 제목은
    번호 모양 규칙(rule_fn, 예: olefile_extract.detect_headings)으로 그 아래 단계에 둔다.

    1. 도구가 붙여 온 제목(heading_level)은 모두 지운다 (kordoc 자체 판단도 지움 → 두 도구가 같은 규칙).
    2. 목차 항목마다, 앞 항목을 찾은 곳 다음부터 본문의 짧은 글(80자 이하, 문장 아님)을 훑어 처음 맞는 글을 제목으로.
       맞추는 방법은 toc_hit. 먼저 같은 글로만 맞추고, 못 찾은 항목은 앞뒤 항목을 찾은 자리 사이에서
       ※·: 안내문을 뗀 글 → [별지 n]·[붙임 n]은 같은 번호로 다시 찾는다.
       단계는 목차의 단계, 제목 글자(heading_text)는 본문 글자 (안내문은 떼고, 번호만 있는 별지 줄이면 목차의 글자).
    3. 목차로 못 정한 글 중 rule_fn이 제목으로 본 것은 바로 위 목차 제목 단계 + (그 아래에서 번호 모양이 처음 나온 순서)로,
       extra_depth 단계까지만.
    4. 별지·붙임·별첨 줄은 attachment_headings로 제목이 된다 (3번보다 먼저. 별지 안의 번호 제목은 별지 아래 단계).
    목차가 없거나 읽히지 않으면 rule_fn과 별지 제목만 쓴다.
    돌려주는 값: 기록용 {"toc_entries", "toc_found", "toc_missing"(못 찾은 목차 제목), "rule_headings"}"""
    for b in blocks:
        b.pop("heading_level", None)
        b.pop("heading_text", None)
        b.pop("heading_from", None)
    entries = parse_toc(blocks)
    rule_info = (rule_fn(blocks) or {}) if rule_fn else {}
    rule_level = {
        i: b.pop("heading_level")
        for i, b in enumerate(blocks)
        if b.get("heading_level")
    }
    if not entries:
        for i, lv in rule_level.items():
            blocks[i]["heading_level"], blocks[i]["heading_from"] = lv, "rule"
        return {
            "toc_entries": 0,
            "toc_found": 0,
            "toc_missing": [],
            "rule_headings": len(rule_level),
            "attachment_headings": attachment_headings(blocks),
            **rule_info,
        }
    cand = [
        (i, b["text"].replace("\n", " ").strip())
        for i, b in enumerate(blocks)
        if b["type"] == "text"
        and b.get("part") == "body"
        and len(compact(b["text"])) <= 80
        and not SENTENCE_END_TOC.search(b["text"].strip())
    ]

    # 본문 속 목록(예: D02 60쪽의 "【붙임 2】…【붙임 5】" 첨부 목록)은 제목 후보에서 뺀다:
    #  ① 같은 번호 모양의 짧은 글이 3줄 이상 붙어 있는 곳의 글, ② 맞춰 보니 같은 단계 항목이 내용 없이 3개 이상 연달아 붙은 곳
    def list_like(i):
        """본문 속 목록의 한 줄인가: 바로 다음 두 글(또는 앞·뒤 글)이 같은 번호 모양의 짧은 글.
        `1.3`과 `1.3.1`은 둘 다 "1.1" 모양이지만 점으로 나뉜 숫자 개수가 달라 다른 모양으로 본다
        (D07: `1.3 과업대상지역` 아래 `1.3.1`·`1.3.2`가 붙어 있어 목록으로 잘못 빠졌음)."""
        sh = toc_shape(blocks[i]["text"].strip())[0]
        if sh == "없음":
            return False
        depth = num_depth(blocks[i]["text"])

        def same(k):
            return (
                0 <= k < len(blocks)
                and blocks[k]["type"] == "text"
                and blocks[k].get("part") == "body"
                and len(compact(blocks[k]["text"])) <= 80
                and toc_shape(blocks[k]["text"].strip())[0] == sh
                and num_depth(blocks[k]["text"]) == depth
            )

        return (same(i + 1) and same(i + 2)) or (same(i - 1) and same(i + 1))

    banned = {i for i, _ in cand if list_like(i)}

    def label_only(k):
        """번호 표시만 있는 별지 줄인가 ("[별지4]"처럼 뒤에 이름이 없음)."""
        m = ATTACHMENT.match(cand[k][1])
        return bool(m) and not m.group(4).strip()

    def find(title, lo, hi, ways):
        for way in ways:
            k = next(
                (
                    k
                    for k in range(lo, hi)
                    if cand[k][0] not in banned and toc_hit(title, cand[k][1], way)
                ),
                None,
            )
            if k is not None:
                return k, way
        return None, None

    for _ in range(5):
        # ① 같은 글로만 차례대로 맞춘다 (그전 방식 그대로)
        pos, hits, how = 0, [], []
        for e in entries:
            hit, way = find(e["title"], pos, len(cand), ["글"])
            hits.append(hit)
            how.append(way)
            if hit is not None:
                pos = hit + 1
        # ② 못 찾은 항목만, 앞뒤 항목을 찾은 자리 사이에서 안내문 뗀 글 → 같은 번호 순으로 다시 찾는다.
        #  ①에서 찾은 자리는 건드리지 않는다. 처음부터 섞어 쓰면 뒤쪽 서식의 "1. 사 업 명 : …"(F031 b0403)이
        #  본문에 없던 목차 "1. 사업명"과 맞춰져, 그 뒤 목차 항목이 모두 빠졌다. 번호를 먼저 쓰면 번호 줄이 이름 줄보다 앞이라
        #  이름으로 잘 맞던 서식 제목이 번호 줄로 옮겨 갔다.
        lo = 0
        for j, e in enumerate(entries):
            if hits[j] is not None:
                lo = hits[j] + 1
                continue
            hi = next((h for h in hits[j + 1 :] if h is not None), len(cand))
            hit, way = find(e["title"], lo, hi, ["안내문 뗌", "번호"])
            if hit is not None:
                hits[j], how[j] = hit, way
                lo = hit + 1
                # 번호만 있는 줄과 맞췄으면 바로 다음 줄(서식 이름)은 다음 목차 항목의 후보에서 뺀다
                if (
                    way == "번호"
                    and label_only(hit)
                    and lo < len(cand)
                    and cand[lo][0] == cand[hit][0] + 1
                ):
                    lo += 1
        runs, cur = [], []
        for e, h in zip(entries, hits):
            if (
                h is not None
                and cur
                and cand[h][0] == cand[cur[-1][1]][0] + 1
                and e["level"] == cur[-1][0]
            ):
                cur.append((e["level"], h))
            else:
                if len(cur) >= 3:
                    runs.append(cur)
                cur = [(e["level"], h)] if h is not None else []
        if len(cur) >= 3:
            runs.append(cur)
        if not runs:
            break
        banned |= {cand[h][0] for run in runs for _, h in run}
    missing, found = [], 0
    for e, hit, h in zip(entries, hits, how):
        if hit is None:
            missing.append(e["title"])
            continue
        i, text = cand[hit]
        if h == "안내문 뗌":  # 제목 글자에서 안내문은 뺀다
            text = drop_note(text)
        elif h == "번호" and label_only(
            hit
        ):  # 본문에 번호만 있으면 서식 이름은 목차의 것을 쓴다
            text = e["title"].strip()
        # 제목 글자는 본문 글자. 본문에 번호가 없거나 모양이 다르면 목차의 번호를 앞에 붙인다
        # (olefile에서 빠진 자동 번호, 본문에 없는 [별지 1] 표시). 목차와 본문 번호가 다르면(D03 "3." / "4.") 본문을 따른다
        mark = toc_marker(e["title"])
        if mark and toc_shape(text)[0] != e["shape"]:
            text = f"{mark} {text}"
        (
            blocks[i]["heading_level"],
            blocks[i]["heading_text"],
            blocks[i]["heading_from"],
        ) = e["level"], text, "toc"
        found += 1
    n_attach = attachment_headings(blocks)
    # 목차로 못 정한 규칙 제목: 바로 위 목차 제목(또는 별지 제목)을 기준으로 단계를 매긴다.
    #  그 목차 제목 아래에서 처음 나온 번호 모양 = 목차 제목 단계 + 1, 그다음 모양 = + 2 (extra_depth개까지, 나머지는 버림).
    #  새 목차 제목이 나오면 모양 순서를 다시 센다. 문서 전체에서 1번만 나온 모양은 쓰지 않는다 (우연히 번호로 시작한 글).
    rest = {
        i: toc_shape(blocks[i]["text"].strip())[0]
        for i in rule_level
        if not blocks[i].get("heading_from") and not BLANK_DATE.match(blocks[i]["text"])
    }
    count = {}
    for sh in rest.values():
        count[sh] = count.get(sh, 0) + 1
    parent, seen, n_rule = 0, [], 0
    for i, b in enumerate(blocks):
        if b.get("heading_from") in ("toc", "attachment"):
            parent, seen = b["heading_level"], []
        elif i in rest and count[rest[i]] >= 2:
            sh = rest[i]
            if sh not in seen and len(seen) < extra_depth:
                seen.append(sh)
            if sh in seen:
                b["heading_level"], b["heading_from"] = (
                    parent + seen.index(sh) + 1,
                    "rule",
                )
                n_rule += 1
    return {
        "toc_entries": len(entries),
        "toc_found": found,
        "toc_missing": missing,
        "rule_headings": n_rule,
        "attachment_headings": n_attach,
        "toc_list_skipped": len(banned),
        **rule_info,
    }


NUM_PREFIX = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2})*)")


def num_depth(t):
    """글 앞 번호의 점으로 나뉜 숫자 개수: `1.3 …` → 2, `1.3.1 …` → 3, 번호 없음 → 0."""
    m = NUM_PREFIX.match(t)
    return len(m.group(1).split(".")) if m else 0


SENTENCE_END_TOC = re.compile(
    r"(다|함|음|임|됨|것)\s*[.。]\s*$|(습니다|한다|된다|이다|있다|없다)\s*[.。]?\s*$"
)


HEAD_PATTERNS = [  # 위에서부터 큰 제목 (정해진 순서)
    ("장", re.compile(r"^제\s*\d+\s*[장편]\s*\S")),
    ("로마자", re.compile(r"^([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|[IVX]{1,4}\.)\s*[.)]?\s*[가-힣A-Za-z]")),
    (
        "숫자",
        re.compile(r"^\d{1,2}(\.(?!\d)\s*|\s+)[가-힣A-Za-z(]"),
    ),  # "1. 개요" 또는 "1 개요"
    (
        "1.1",
        re.compile(r"^\d{1,2}\.\d{1,2}\.?\s+[가-힣A-Za-z(]"),
    ),  # "1.1. 개요" (소수점 번호)
    ("가.", re.compile(r"^[가-하]\.\s*[가-힣A-Za-z(]")),
    ("숫자)", re.compile(r"^\d{1,2}\)\s*[가-힣A-Za-z(]")),
    ("가)", re.compile(r"^[가-하]\)\s*[가-힣A-Za-z(]")),
]


SENTENCE_END = re.compile(
    r"(다|함|음|임|됨|것)\s*[.。]\s*$|(습니다|한다|된다|이다|있다|없다|바람)\s*[.。]?\s*$"
)


def detect_headings(blocks, max_depth=3):
    """[제목 계층] 직접 타이핑한 번호(Ⅰ. / 1. / 가. …)로 제목을 찾아 마크다운 #, ##, ###로 바꾼다.

    10개 문서 모두 한컴의 '개요' 기능을 거의 쓰지 않고 번호를 직접 쳤기 때문에, 글자 모양으로 판단한다.
    - 제목 후보: 본문(part=body)의 한 줄짜리 글, 40자 이하, ':'가 없고, 문장으로 끝나지 않음
      (꾸미기용 표에서 바뀐 글, 즉 제목 상자도 포함)
    - 단계: 정해진 순서(제n장 > Ⅰ > 1. > 1.1 > 가. > 1) > 가)) 중 그 문서에 2번 이상 나온 모양만 골라
      위에서부터 1·2·3단계로 둔다. 그보다 깊은 번호는 제목으로 보지 않는다 (목록으로 그대로 둠).
    한계: 글자 모양만 보므로 "1. 일반사항" 같은 목록 항목을 제목으로, 번호 없는 제목을 본문으로 볼 수 있다.
    """
    cands, count = [], {}
    for i, b in enumerate(blocks):
        if b["type"] != "text" or b.get("part") != "body":
            continue
        t = b["text"].strip()
        if "\n" in t or len(t) > 40 or ":" in t or "：" in t or SENTENCE_END.search(t):
            continue
        for name, pat in HEAD_PATTERNS:
            if pat.match(t):
                cands.append((i, name))
                count[name] = count.get(name, 0) + 1
                break
    order = [name for name, _ in HEAD_PATTERNS if count.get(name, 0) >= 2]
    level_of = {name: k + 1 for k, name in enumerate(order[:max_depth])}
    for i, name in cands:
        if name in level_of:
            blocks[i]["heading_level"] = level_of[name]
    return {"heading_order": order[:max_depth]}


def attachment_levels(blocks, starts):
    """붙임 문서 안의 제목 단계를 붙임 제목 아래로 맞춘다: 붙임 제목 > 제1장·[붙임 1] > 그 밖의 번호 제목.
    붙임 문서는 자기만의 번호(1.1, 2.1 …)를 새로 시작하므로, 본문의 3.1과 같은 단계로 두면 안 된다."""
    level = blocks[starts[0]]["heading_level"]
    for b in blocks[starts[0] + 1 :]:
        if (
            b in [blocks[s] for s in starts]
            or b["type"] != "text"
            or b["part"] != "body"
        ):
            continue
        if b.get("heading_from") == "attachment":
            b["heading_level"] = level + 1
        elif b.get("heading_level"):
            b["heading_level"] = (
                level + 1 if re.match(r"제\s*\d+\s*장", b["text"]) else level + 2
            )


def pdf_headings(blocks):
    """목차 + 번호 규칙으로 제목을 정한 뒤, 붙임 제목의 위치를 바로잡는다.
    "8.1 품질보증요구조건 / 8.2 사업관리요구조건"처럼 제목만 나란히 적고 실제 내용은 뒤에 따로 붙인 경우,
    뒤에서 같은 제목이 다시 나오는 곳을 진짜 제목으로 삼는다."""
    info = toc_headings(blocks, detect_headings)
    i = 0
    while i < len(blocks):
        run = [i]
        while (
            run[-1] + 1 < len(blocks)
            and blocks[i].get("heading_level")
            and blocks[run[-1] + 1].get("heading_level") == blocks[i]["heading_level"]
        ):
            run.append(run[-1] + 1)
        again, pos = [], run[-1] + 1
        for k in run if len(run) > 1 else []:
            hit = next(
                (
                    j
                    for j in range(pos, len(blocks))
                    if blocks[j]["type"] == "text"
                    and title_key(blocks[j]["text"]) == toc_core(blocks[k]["text"])
                ),
                None,
            )
            if hit is None:
                break
            again.append(hit)
            pos = hit + 1
        if len(run) > 1 and len(again) == len(run):
            for k, j in zip(run, again):
                blocks[j].update(
                    heading_level=blocks[k].pop("heading_level"),
                    heading_from=blocks[k].pop("heading_from"),
                    heading_text=blocks[k]["text"],
                )
            attachment_levels(blocks, again)
        i = run[-1] + 1
    return info
