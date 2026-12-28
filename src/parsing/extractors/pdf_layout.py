"""PDF 줄·문단·다단 배치와 반복 머리말·꼬리말을 판별한다."""

import re
from collections import Counter

import pymupdf

from ..sections import attachment_match


def pdf_lines(page):
    """한 쪽의 글자를 줄 단위로 읽는다: [{"box": Rect, "text": 글자}] (가로로 떨어진 조각은 따로 둔다)."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            text = "".join(s["text"] for s in l["spans"])
            if text.strip():
                out.append({"box": pymupdf.Rect(l["bbox"]), "text": text})
    return out


def find_repeated(pages, tables=None, min_pages=3, band=0.12):
    """머리말·꼬리말 찾기: 쪽 위·아래 12% 안에서 같은 글이 같은 높이에 3쪽 이상 나오면 장식으로 본다.
    - 숫자·기호뿐인 글(5/19)은 숫자가 달라도 같은 글로 본다. "- 18 -" 모양의 쪽 번호는 한 번만 나와도 뺀다.
    - "[붙임 1]"과 "[붙임 2]"는 다른 글이므로 빼지 않는다.
    - 본문까지 이어지는 표 안의 글(쪽 맨 위에 온 "요구사항번호" 등)은 여러 번 나와도 빼지 않는다.
    pages: [(줄 목록, 쪽 높이)], tables: 쪽마다 [(표 영역, 표)]. 돌려주는 값: 쪽마다 줄마다 True(장식)/False."""

    def key(line, height, boxes):
        y0, y1 = line["box"].y0, line["box"].y1
        if y1 > height * band and y0 < height * (1 - band):
            return None
        if any(
            center(line["box"]) in b
            and b.y1 > height * band
            and b.y0 < height * (1 - band)
            for b in boxes
        ):
            return None
        text = line["text"].strip()
        if not re.search(r"[^\W\d_]", text):
            text = re.sub(r"\d+", "#", text)
        return (
            ("쪽 번호", 0)
            if re.fullmatch(r"-\s*#\s*-", text)
            else (text, round(y0 / 3))
        )

    boxes = [[b for b, _ in t] for t in tables] if tables else [[] for _ in pages]
    keys = [
        [key(l, height, bs) for l in lines] for (lines, height), bs in zip(pages, boxes)
    ]
    count = Counter(k for ks in keys for k in set(ks) if k)
    return [
        [k is not None and (count[k] >= min_pages or k[0] == "쪽 번호") for k in ks]
        for ks in keys
    ]


def join_rows(lines):
    """같은 높이에 있는 글 조각을 왼쪽부터 이어 한 줄로 만든다."""
    rows = []
    for l in sorted(lines, key=lambda l: (l["box"].y0 + l["box"].y1) / 2):
        mid = (l["box"].y0 + l["box"].y1) / 2
        if rows and abs(mid - rows[-1]["mid"]) < 0.4 * l["box"].height:
            rows[-1]["parts"].append(l)
        else:
            rows.append({"mid": mid, "parts": [l]})
    out = []
    for r in rows:
        parts = sorted(r["parts"], key=lambda l: l["box"].x0)
        box, text = pymupdf.Rect(parts[0]["box"]), parts[0]["text"]
        for p in parts[1:]:
            text += (
                " " if p["box"].x0 - box.x1 > 2 and not text.endswith(" ") else ""
            ) + p["text"]
            box |= p["box"]
        out.append(
            {"box": box, "text": text.replace("□√", "☑")}
        )  # 네모와 체크가 따로 찍힌 것을 한 글자로
    return out


def center(box):
    return (box.tl + box.br) / 2


NEW_ITEM = re.compile(
    r"^\s*([-–•●○◦▪■□☐☑☒▶※*ㅇ]|\d{1,2}(\.\d{1,2})+\.?\s|\(?\d{1,2}[.)]\s*\D|\(?[가-하][.)]\s"
    r"|제\s*\d+\s*[장절조]|[<【(]|주\d\)|[①-⑳])"
)


def split_columns(page, lines, tables):
    """가로로 넓은 쪽에서 가운데를 가로지르는 글·표가 없으면 두 쪽이 나란히 찍힌 것으로 보고 왼쪽, 오른쪽으로 나눈다."""
    middle = page.rect.width / 2
    boxes = [l["box"] for l in lines] + [b for b, _ in tables]
    sides = {b.x0 > middle for b in boxes}
    if (
        page.rect.width <= page.rect.height
        or len(sides) < 2
        or any(b.x0 < middle < b.x1 for b in boxes)
    ):
        return [page.rect]
    return [
        pymupdf.Rect(0, 0, middle, page.rect.height),
        pymupdf.Rect(middle, 0, page.rect.width, page.rect.height),
    ]


def continues(prev, row, right):
    """row가 앞 줄에서 이어지는 줄인가: 앞 줄이 오른쪽 끝까지 찼고, 새 문단 모양(들여쓰기·글머리)이 아니어야 한다."""
    word_cut = prev["open"] and re.match(
        r"다\.\s", row["text"]
    )  # "한" / "다. 계약자는": 가나다 번호가 아니라 잘린 낱말
    return (
        prev["x1"] >= right - 20
        and (word_cut or not NEW_ITEM.match(row["text"]))
        and not attachment_match(row["text"])
        and not row["text"].startswith(" ")
        and row["box"].x0 <= prev["x0"] + 25
    )
