"""목차·번호·붙임 규칙으로 HWP와 PDF의 제목 계층을 판단한다."""

import re

from .document_structure import parse_toc, title_key, toc_core, toc_shape
from .table_processing import cell_text, compact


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
    """[목차 항목 ↔ 본문 글 맞추기] toc_headings가 쓴다. way 방법으로 맞으면 True."""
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
    """별지·붙임·별첨 줄을 제목으로 정한다. toc_headings가 목차 제목을 정한 뒤에 부른다. 돌려주는 값: 새로 정한 제목 수"""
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
    """목차와 번호 규칙으로 제목 정보를 블록에 붙이고 처리 요약을 반환한다."""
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
    """본문의 번호 모양으로 제목 계층을 판별해 블록에 붙이고 요약을 반환한다."""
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
    """목차·번호 규칙으로 제목을 붙이고 PDF의 반복 제목·붙임 계층을 보정한다."""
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


def hwp_headings(blocks):
    """HWP 블록에 목차와 번호 규칙으로 제목을 붙이고 처리 요약을 반환한다."""
    return toc_headings(blocks, detect_headings)
