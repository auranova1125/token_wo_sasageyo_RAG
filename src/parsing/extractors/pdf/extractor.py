"""PDF 페이지를 순회해 읽기 순서의 텍스트·표·이미지 블록을 구성한다."""

import re
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

import pymupdf

from .image_exclusions import exclusion_reason, load_exclusions
from .image_masks import combine_pdf_image_mask, composite_png_on_white
from .layout import (
    center,
    continues,
    find_repeated,
    join_rows,
    pdf_lines,
    split_columns,
)
from .tables import (
    append_table,
    fit_columns,
    form_labels,
    new_form,
    page_tables,
    same_table,
    split_forms,
)

CAPTION = re.compile(r"^\s*[<\[]?\s*표\s*\d+[.\]>:]?\s*\S")


def _previous_table_through_cell_images(blocks, all_images):
    """직전 표의 셀 이미지들만 표 뒤에 있으면 그 표를 이어붙이기 후보로 돌려준다.

    이미지 xref가 같은 페이지에 여러 번 등장하거나 셀 위치가 모호하면 연결하지 않는다.
    실제 이미지 블록은 유지하며 기본 파싱 경로의 동작은 바꾸지 않는다.
    """
    if not blocks or blocks[-1].get("type") != "image":
        return blocks[-1] if blocks else None
    i = len(blocks) - 1
    while i >= 0 and blocks[i].get("type") == "image":
        i -= 1
    if i < 0 or blocks[i].get("type") != "table":
        return blocks[-1]
    table = blocks[i]
    for image in blocks[i + 1 :]:
        page_no = image.get("page")
        match = re.search(r"_([0-9]+)\.[A-Za-z0-9]+$", image.get("file") or "")
        if (
            not match
            or not isinstance(page_no, int)
            or not 1 <= page_no <= len(all_images)
        ):
            return blocks[-1]
        placements = [
            x for x in all_images[page_no - 1] if x["xref"] == int(match.group(1))
        ]
        if len(placements) != 1:
            return blocks[-1]
        image_box = pymupdf.Rect(placements[0]["bbox"])
        belongs = False
        for cell in table.get("cells", []):
            for source in cell.get("_sources", []):
                if source.get("page") != page_no or source.get("side") != image.get(
                    "side_start"
                ):
                    continue
                overlap = image_box & pymupdf.Rect(source["bbox"])
                if not overlap.is_empty and overlap.get_area() > 0:
                    belongs = True
                    break
            if belongs:
                break
        if not belongs:
            return blocks[-1]
    return table


def extract_pdf(
    path,
    image_dir,
    doc_id,
    *,
    trace=None,
    capture_cell_sources=False,
    defer_table_join=False,
    document=None,
):
    """PDF를 읽는 순서대로 공통 블록 목록(글·표·그림)으로 바꾼다.

    page / page_end는 1부터 시작하는 물리 페이지이며, side_start / side_end는
    해당 페이지의 읽기 면(전체·왼쪽·오른쪽)이다. 인쇄 쪽번호는 여기서 추정하지 않는다.
    capture_cell_sources=True는 표 셀에 페이지·면별 원본 bbox를 추가한다.
    """
    image_dir = Path(image_dir)
    image_dir.mkdir(parents=True, exist_ok=True)
    blocks, last = [], None  # last: 이어 붙일 수 있는 바로 앞 글 블록의 줄 정보
    source = pymupdf.open(path) if document is None else nullcontext(document)
    with source as pdf:
        pages = [(pdf_lines(p), p.rect.height) for p in pdf]
        all_tables = [
            page_tables(p, lines, include_cell_bboxes=True)
            if capture_cell_sources
            else page_tables(p, lines)
            for p, (lines, _) in zip(pdf, pages)
        ]
        repeated = find_repeated(pages, all_tables)
        exclusions = load_exclusions(path, doc_id, pdf)
        # 원래 get_image_info의 배치 번호를 보존해야 제외 목록과 정확히 맞는다.
        images = [
            [
                {**item, "_placement": index}
                for index, item in enumerate(p.get_image_info(xrefs=True), 1)
                if item["xref"]
            ]
            for p in pdf
        ]

        def image_key(i):
            return i["xref"], tuple(round(v / 3) for v in i["bbox"])

        image_count = Counter(image_key(i) for infos in images for i in infos)

        for page, (lines, _), rep, tables, infos in zip(
            pdf, pages, repeated, all_tables, images
        ):
            no = page.number + 1
            listed = {
                i["_placement"]: exclusion_reason(exclusions, no, i["_placement"], i)
                for i in infos
            }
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
            items = []  # (종류, 내용, 단의 첫 항목인가, 단의 오른쪽 끝, 읽기 면)
            columns = split_columns(page, body, tables)
            if trace is not None:
                trace[no] = {
                    "areas": [tuple(rect) for rect in columns],
                    "lines": [
                        {"bbox": tuple(line["box"]), "excluded": bool(flag)}
                        for line, flag in zip(lines, rep)
                    ],
                    "images": [
                        {
                            "xref": info["xref"],
                            "bbox": tuple(info["bbox"]),
                            "placement": info["_placement"],
                            "excluded": image_count[image_key(info)] >= 3
                            or bool(listed[info["_placement"]]),
                            "excluded_repeated": image_count[image_key(info)] >= 3,
                            "excluded_by_rule": bool(listed[info["_placement"]]),
                            "exclusion_reason": listed[info["_placement"]],
                        }
                        for info in infos
                    ],
                }
            for column_index, column in enumerate(columns):
                side = (
                    "전체"
                    if len(columns) == 1
                    else ("왼쪽" if column_index == 0 else "오른쪽")
                )
                rows = join_rows([l for l in body if center(l["box"]) in column])
                right = max((r["box"].x1 for r in rows), default=0)
                part = [(r["box"].y0, "text", r, tuple(r["box"])) for r in rows]
                part += [
                    (box.y0, "table", t, tuple(box))
                    for box, t in tables
                    if center(box) in column
                ]
                part += [
                    (i["bbox"][1], "image", i, tuple(i["bbox"]))
                    for i in infos
                    if image_count[image_key(i)] < 3
                    and center(pymupdf.Rect(i["bbox"])) in column
                ]  # 반복 로고는 뺀다
                if capture_cell_sources:
                    for _, kind, table, _ in part:
                        if kind != "table":
                            continue
                        for cell in table["cells"]:
                            cell["_sources"] = [
                                {"page": no, "side": side, "bbox": cell.pop("_bbox")}
                            ]
                items += [
                    (kind, item, k == 0, right, side, bbox)
                    for k, (_, kind, item, bbox) in enumerate(
                        sorted(part, key=lambda x: x[0])
                    )
                ]
            for kind, item, first, right, side, bbox in items:
                location = {"page": no, "side": side, "bbox": bbox, "source": kind}
                if kind == "text":
                    if last and continues(last, item, last["right"]):
                        blocks[-1]["text"] += item[
                            "text"
                        ]  # 줄 끝에 빈칸이 있으면 띄고, 없으면 낱말 중간이라 붙인다
                        blocks[-1]["page_end"] = no
                        blocks[-1]["side_end"] = side
                        blocks[-1]["_locations"].append(location)
                    else:
                        blocks.append(
                            {
                                "type": "text",
                                "text": item["text"],
                                "page": no,
                                "page_end": no,
                                "side_start": side,
                                "side_end": side,
                                "_locations": [location],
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
                    if listed[item["_placement"]]:
                        # 원래 이미지 블록이 문단·표 사이 경계였던 효과는 유지한다.
                        blocks.append({"type": "_excluded_image"})
                        continue
                    xref = item["xref"]
                    try:
                        mask_kind, mask_value = pdf.xref_get_key(xref, "SMask")
                        explicit_kind, explicit_value = pdf.xref_get_key(xref, "Mask")
                        if mask_kind == "xref" or explicit_kind == "xref":
                            data = composite_png_on_white(
                                combine_pdf_image_mask(pdf, xref)["png"]
                            )
                            ext = "png"
                        elif (
                            mask_kind == "null"
                            or (mask_kind == "name" and mask_value == "/None")
                        ) and (
                            explicit_kind == "null"
                            or (explicit_kind == "name" and explicit_value == "/None")
                        ):
                            raw = pdf.extract_image(xref)
                            data, ext = raw["image"], raw["ext"]
                        else:
                            raise ValueError(
                                f"지원하지 않는 마스크 값: SMask={mask_kind} {mask_value}, Mask={explicit_kind} {explicit_value}"
                            )
                    except Exception as error:
                        raise RuntimeError(
                            f"PDF 이미지 추출 실패: 문서 {doc_id}, 물리 페이지 {no}, "
                            f"배치 {item['_placement']}, xref {xref}: {error}"
                        ) from error
                    name = f"{doc_id}_p{no:03d}_{xref}.{ext}"
                    (image_dir / name).write_bytes(data)
                    blocks.append(
                        {
                            "type": "image",
                            "name": name,
                            "file": name,
                            "page": no,
                            "page_end": no,
                            "side_start": side,
                            "side_end": side,
                            "_locations": [location],
                        }
                    )
                    continue
                prev = blocks[-1] if blocks else None
                if capture_cell_sources:
                    prev = _previous_table_through_cell_images(blocks, images)
                joined = (
                    not defer_table_join
                    and first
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
                if defer_table_join:
                    item["_column_first"] = first
                rest = [
                    {
                        **t,
                        "page": no,
                        "page_end": no,
                        "side_start": side,
                        "side_end": side,
                        "_locations": [dict(location)],
                        **({"_column_first": False} if defer_table_join else {}),
                    }
                    for t in rest
                ]
                if joined and not new_form(prev, item):
                    append_table(prev, item, no)
                    prev["_locations"].append(location)
                    prev["side_end"] = side
                    blocks += rest
                    continue
                caption_locations = []
                if (
                    prev
                    and prev["type"] == "text"
                    and CAPTION.match(prev["text"])
                    and len(prev["text"]) <= 60
                ):
                    caption_block = blocks.pop()
                    item["caption"] = caption_block["text"].strip()
                    caption_locations = caption_block["_locations"]
                blocks += [
                    {
                        **item,
                        "page": no,
                        "page_end": no,
                        "side_start": side,
                        "side_end": side,
                        "_locations": caption_locations + [location],
                    },
                    *rest,
                ]
    # 처리 순서용 임시 경계는 사용자에게 전달하지 않는다.
    blocks = [b for b in blocks if b["type"] != "_excluded_image"]
    n = 0
    for b in blocks:
        if b["type"] == "text":
            b["text"] = re.sub(
                r"[ \t]{2,}", lambda m: "\t" if "\t" in m.group() else "  ", b["text"]
            ).strip()
        elif b["type"] == "table":
            n += 1
            b["id"] = str(n)
            if defer_table_join:
                b["_join_xs"] = b.pop("xs")
            else:
                b.pop("xs")
            b.pop("boxes")
    return blocks
