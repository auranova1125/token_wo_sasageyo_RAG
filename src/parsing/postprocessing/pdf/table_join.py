"""셀 이미지 연결 후, 기존 PDF 표 연결 규칙을 보수적으로 적용한다."""

import re
from copy import deepcopy

import pymupdf

from ...extractors.pdf.tables import append_table, fit_columns, new_form, same_table


def _preceding_table(blocks, traces):
    if not blocks:
        return None
    index = len(blocks) - 1
    while index >= 0 and blocks[index].get("type") == "image":
        index -= 1
    if index < 0 or blocks[index].get("type") != "table":
        return None
    table = blocks[index]
    for image in blocks[index + 1 :]:
        cell = image.get("_cell_source")
        if cell and cell.get("table_block_order") in table.get(
            "_source_table_orders", []
        ):
            continue
        page = image.get("page")
        match = re.search(r"_([0-9]+)\.[A-Za-z0-9]+$", image.get("file") or "")
        if not match or page not in traces:
            return None
        xref = int(match.group(1))
        placements = [
            x
            for x in traces[page]["images"]
            if x.get("xref") == xref and not x.get("excluded")
        ]
        if len(placements) != 1:
            return None
        image_box = pymupdf.Rect(placements[0]["bbox"])
        belongs = False
        for cell in table.get("cells", []):
            for source in cell.get("_sources", []):
                if source.get("page") == page and source.get("side") == image.get(
                    "side_start"
                ):
                    overlap = image_box & pymupdf.Rect(source["bbox"])
                    if not overlap.is_empty and overlap.get_area() > 0:
                        belongs = True
                        break
            if belongs:
                break
        if not belongs:
            return None
    return table


def join_pdf_tables(blocks, traces):
    """첫 읽기 항목과 원래 표 규칙을 사용하며, 불명확한 블록 사이 연결은 하지 않는다."""
    result = []
    for source in blocks:
        block = deepcopy(source)
        if block.get("type") != "table":
            result.append(block)
            continue
        prev = _preceding_table(result, traces)
        join = bool(
            block.get("_column_first")
            and prev
            and prev.get("_join_xs")
            and block.get("_join_xs")
            and prev.get("page_end", 0) >= block.get("page", 0) - 1
        )
        if join:
            prev["xs"] = prev["_join_xs"]
            block["xs"] = block["_join_xs"]
            join = same_table(prev, block)
            if join:
                xs = max(prev["xs"], block["xs"], key=len)
                fit_columns(prev, xs)
                fit_columns(block, xs)
                join = not new_form(prev, block)
            if join:
                append_table(prev, block, block["page"])
                prev["_join_xs"] = prev["xs"]
                prev["side_end"] = block.get("side_end")
                prev["_locations"].extend(block.get("_locations", []))
                prev.setdefault("_source_table_orders", []).extend(
                    block.get("_source_table_orders", [])
                )
                prev.pop("xs", None)
                continue
            prev["_join_xs"] = prev["xs"]
            block["_join_xs"] = block["xs"]
            prev.pop("xs", None)
            block.pop("xs", None)
        result.append(block)
    for block in result:
        if block.get("type") == "table":
            for key in ("_join_xs", "_column_first", "_source_table_orders"):
                block.pop(key, None)
    return result
