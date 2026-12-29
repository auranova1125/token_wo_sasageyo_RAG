"""PDF 줄·문단·다단 배치와 반복 머리말·꼬리말을 판별한다."""

import re
from collections import Counter

import pymupdf

from ...postprocessing.heading_rules import attachment_match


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
    """페이지별 줄에서 반복 머리말·꼬리말 여부를 반환한다. 표 내부 줄은 보호한다."""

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
    """가로 쪽 중앙을 가로지르는 본문·표·이미지·벡터가 없으면 좌우로 나눈다.

    한쪽이 비어 있어도 분리한다. 이미지와 벡터는 원본 배치를 검사하며,
    벡터는 실제 선이 아니라 경로 전체의 bbox를 사용하므로 보수적인 판정이다.
    """
    rect = page.rect
    if rect.width <= rect.height:
        return [rect]
    middle = (rect.x0 + rect.x1) / 2
    boxes = [line["box"] for line in lines] + [box for box, _ in tables]
    boxes += [pymupdf.Rect(info["bbox"]) for info in page.get_image_info(xrefs=True)]
    boxes += [pymupdf.Rect(drawing["rect"]) for drawing in page.get_drawings()]
    if any(box.x0 < middle < box.x1 for box in boxes):
        return [rect]
    return [
        pymupdf.Rect(rect.x0, rect.y0, middle, rect.y1),
        pymupdf.Rect(middle, rect.y0, rect.x1, rect.y1),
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
