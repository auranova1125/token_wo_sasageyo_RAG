"""PDF 페이지를 순회해 읽기 순서의 텍스트·표·이미지 블록을 구성한다."""

import re
from collections import Counter
from pathlib import Path

import pymupdf

from .pdf_layout import (
    center,
    continues,
    find_repeated,
    join_rows,
    pdf_lines,
    split_columns,
)
from .pdf_tables import (
    append_table,
    fit_columns,
    form_labels,
    new_form,
    page_tables,
    same_table,
    split_forms,
)

CAPTION = re.compile(r"^\s*[<\[]?\s*표\s*\d+[.\]>:]?\s*\S")


def extract_pdf(path, image_dir, doc_id):
    """PDF를 읽기 순서의 본문·표·이미지 블록으로 반환한다.

    이미지를 image_dir에 저장하며 page·page_end는 PDF의 실제 쪽 번호다."""
    image_dir = Path(image_dir)
    image_dir.mkdir(parents=True, exist_ok=True)
    blocks, last = [], None  # last: 이어 붙일 수 있는 바로 앞 글 블록의 줄 정보
    with pymupdf.open(path) as pdf:
        pages = [(pdf_lines(p), p.rect.height) for p in pdf]
        all_tables = [page_tables(p, lines) for p, (lines, _) in zip(pdf, pages)]
        repeated = find_repeated(pages, all_tables)
        images = [[i for i in p.get_image_info(xrefs=True) if i["xref"]] for p in pdf]

        def image_key(i):
            return i["xref"], tuple(round(v / 3) for v in i["bbox"])

        image_count = Counter(image_key(i) for infos in images for i in infos)

        for page, (lines, _), rep, tables, infos in zip(
            pdf, pages, repeated, all_tables, images
        ):
            no = page.number + 1
            # 머리말로만 된 표는 버리고, 표의 칸에 들어가지 않은 줄은 글로 남긴다
            tables = [
                (box, t)
                for box, t in tables
                if not all(r for l, r in zip(lines, rep) if center(l["box"]) in box)
            ]
            body = [
                l
                for l, r in zip(lines, rep)
                if not r
                and not any(
                    center(l["box"]) in c for _, t in tables for c in t["boxes"]
                )
            ]
            items = []  # (종류, 내용, 단의 첫 항목인가, 단의 오른쪽 끝)
            for column in split_columns(page, body, tables):
                rows = join_rows([l for l in body if center(l["box"]) in column])
                right = max((r["box"].x1 for r in rows), default=0)
                part = [(r["box"].y0, "text", r) for r in rows]
                part += [
                    (box.y0, "table", t) for box, t in tables if center(box) in column
                ]
                part += [
                    (i["bbox"][1], "image", i)
                    for i in infos
                    if image_count[image_key(i)] < 3
                    and center(pymupdf.Rect(i["bbox"])) in column
                ]  # 반복 로고는 뺀다
                items += [
                    (kind, item, k == 0, right)
                    for k, (_, kind, item) in enumerate(
                        sorted(part, key=lambda x: x[0])
                    )
                ]
            for kind, item, first, right in items:
                if kind == "text":
                    if last and continues(last, item, last["right"]):
                        blocks[-1]["text"] += item[
                            "text"
                        ]  # 줄 끝에 빈칸이 있으면 띄고, 없으면 낱말 중간이라 붙인다
                        blocks[-1]["page_end"] = no
                    else:
                        blocks.append(
                            {
                                "type": "text",
                                "text": item["text"],
                                "page": no,
                                "page_end": no,
                            }
                        )
                    last = {
                        "x0": item["box"].x0,
                        "x1": item["box"].x1,
                        "right": right,
                        "open": bool(re.search(r"[가-힣]$", item["text"])),
                    }
                    continue
                last = None
                if kind == "image":
                    raw = pdf.extract_image(item["xref"])
                    name = f"{doc_id}_p{no:03d}_{item['xref']}.{raw['ext']}"
                    (image_dir / name).write_bytes(raw["image"])
                    blocks.append(
                        {
                            "type": "image",
                            "name": name,
                            "file": name,
                            "page": no,
                            "page_end": no,
                        }
                    )
                    continue
                prev = blocks[-1] if blocks else None
                joined = (
                    first
                    and prev
                    and prev["type"] == "table"
                    and prev["page_end"] >= no - 1
                    and same_table(prev, item)
                )
                if joined:
                    xs = max(prev["xs"], item["xs"], key=len)
                    fit_columns(prev, xs)
                    fit_columns(item, xs)
                item, *rest = split_forms(
                    item, (form_labels(prev) if joined else None) or form_labels(item)
                )
                rest = [{**t, "page": no, "page_end": no} for t in rest]
                if joined and not new_form(prev, item):
                    append_table(prev, item, no)
                    blocks += rest
                    continue
                if (
                    prev
                    and prev["type"] == "text"
                    and CAPTION.match(prev["text"])
                    and len(prev["text"]) <= 60
                ):
                    item["caption"] = blocks.pop()["text"].strip()
                blocks += [{**item, "page": no, "page_end": no}, *rest]
    n = 0
    for b in blocks:
        if b["type"] == "text":
            b["text"] = re.sub(
                r"[ \t]{2,}", lambda m: "\t" if "\t" in m.group() else "  ", b["text"]
            ).strip()
        elif b["type"] == "table":
            n += 1
            b["id"] = str(n)
            b.pop("xs")
            b.pop("boxes")
    return blocks
