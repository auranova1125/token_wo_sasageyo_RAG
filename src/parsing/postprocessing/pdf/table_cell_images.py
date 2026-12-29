"""PDF 표 셀 이미지 추출 및 원본 이미지 배치별 중복 처리.

이 모듈은 중간 블록의 복사본과 PNG 바이트를 반환한다. 기존 파일을 지우지 않으며,
최종 JSON 변환이나 디스크 저장을 수행하지 않는다.
"""

import re
from collections import defaultdict
from copy import deepcopy
from pathlib import Path

import pymupdf

from ...extractors.pdf.source import read_image_placements
from ...images.pdf import render_region


def _valid_rect(value, description):
    rect = pymupdf.Rect(value)
    if rect.is_empty or not rect.is_valid or rect.get_area() <= 0:
        raise ValueError(f"{description} bbox가 비어 있거나 올바르지 않습니다.")
    return rect


def _reading_side(index, areas):
    if len(areas) == 1 and index == 0:
        return "전체"
    if len(areas) == 2 and index in (0, 1):
        return ("왼쪽", "오른쪽")[index]
    raise ValueError("읽기 영역은 한 면 또는 왼쪽·오른쪽이어야 합니다.")


def _without_bbox(cell):
    return {k: deepcopy(v) for k, v in cell.items() if k != "_bbox"}


def build_cell_image_plan(
    page, document_id, table_number, table, page_trace, area_index, *, dpi=130
):
    """한 페이지의 일반 표에 대해 셀 이미지와 제외할 원본 배치 계획을 만든다.

    table은 page_tables(..., include_cell_bboxes=True)의 표이며, 일반 표임을
    호출자가 먼저 확인해야 한다. 번호·읽기 영역은 해당 파서 trace 기준이다.
    반환되는 PNG는 메모리 바이트다. 제외 대상은 (물리 쪽, 원본 배치 번호)다.
    """
    if not re.fullmatch(r"F0[0-9]{2}", document_id):
        raise ValueError("문서 ID는 F000~F099여야 합니다.")
    if not isinstance(table_number, int) or table_number < 1:
        raise ValueError("표 번호는 1 이상의 정수여야 합니다.")
    if page.rotation:
        raise ValueError("회전된 페이지의 셀 좌표는 아직 지원하지 않습니다.")
    areas = page_trace.get("areas", [])
    side = _reading_side(area_index, areas)
    area = _valid_rect(areas[area_index], "읽기 영역")
    if area & page.rect != area:
        raise ValueError("읽기 영역이 PDF 페이지를 벗어났습니다.")
    if table.get("type") != "table" or not table.get("cells"):
        raise ValueError("셀 위치가 보존된 일반 표가 필요합니다.")
    if not isinstance(dpi, int) or not 36 <= dpi <= 600:
        raise ValueError("dpi는 36~600 사이 정수여야 합니다.")

    # 추적 정보가 현재 페이지의 이미지 배치와 같은지 확인해 잘못된 블록 제외를 막는다.
    actual_images = read_image_placements(page)
    trace_images = page_trace.get("images")
    if not isinstance(trace_images, list):
        raise TypeError("파서 이미지 추적 정보가 필요합니다.")
    available = []
    for item in trace_images:
        placement = item.get("placement")
        if not isinstance(placement, int) or not 1 <= placement <= len(actual_images):
            raise ValueError("이미지 배치 번호가 현재 페이지와 맞지 않습니다.")
        actual = actual_images[placement - 1]
        if int(item.get("xref") or 0) != int(actual.get("xref") or 0):
            raise ValueError("이미지 xref가 현재 페이지와 맞지 않습니다.")
        box = _valid_rect(item["bbox"], "이미지")
        if any(abs(float(a) - float(b)) > 0.01 for a, b in zip(box, actual["bbox"])):
            raise ValueError("이미지 bbox가 현재 페이지와 맞지 않습니다.")
        if not item.get("excluded"):
            available.append((item, box))

    table_copy = deepcopy(table)
    original_cells = [_without_bbox(cell) for cell in table["cells"]]
    crops, image_blocks, excluded = [], [], {}
    page_no = page.number + 1
    for index, cell in enumerate(table_copy["cells"], 1):
        if "_bbox" not in cell:
            raise ValueError(
                "셀 bbox가 없습니다. include_cell_bboxes=True로 표를 다시 탐지해 주세요."
            )
        cell_rect = _valid_rect(cell["_bbox"], "셀")
        clip = cell_rect & area & page.rect
        if clip.is_empty:
            continue
        members = []
        for image, image_box in available:
            part = image_box & clip
            if not part.is_empty and part.get_area() > 0:
                members.append(image)
                excluded[image["placement"]] = image["xref"]
        if not members:
            continue
        filename = f"{document_id}-page{page_no:03d}-r{area_index + 1}-t{table_number:03d}-c{index:03d}.png"
        png = render_region(page, clip, dpi)
        original_text = cell.get("text") or ""
        cell["text"] = (original_text + "\n" + f"[그림: {filename}]").strip()
        placements = sorted(item["placement"] for item in members)
        crops.append(
            {
                "filename": filename,
                "png": png,
                "cell_index": index,
                "row": cell["row"],
                "col": cell["col"],
                "bbox": tuple(clip),
                "source_placements": placements,
            }
        )
        image_blocks.append(
            {
                "type": "image",
                "name": filename,
                "file": filename,
                "page": page_no,
                "page_end": page_no,
                "side_start": side,
                "side_end": side,
                "_cell_source": {
                    "table_number": table_number,
                    "row": cell["row"],
                    "col": cell["col"],
                    "placements": placements,
                },
            }
        )
    return {
        "document_id": document_id,
        "page": page_no,
        "side": side,
        "table_number": table_number,
        "original_rows": table["rows"],
        "original_cols": table["cols"],
        "original_cells": original_cells,
        "table": table_copy,
        "crops": crops,
        "image_blocks": image_blocks,
        "exclude_placements": [
            (page_no, number, excluded[number]) for number in sorted(excluded)
        ],
    }


def bind_image_placements(blocks, traces, document_id):
    """원본 중간 이미지 블록을 (페이지, 배치 번호)에 연결한다.

    extract_pdf 직후의 블록과 같은 실행의 trace만 허용한다. 한쪽 읽기 면 내에서는
    기존 파서와 같이 y좌표·배치 순으로 일치시키고 개수가 다르면 즉시 중단한다.
    """
    positions = defaultdict(list)
    for page_no, trace in traces.items():
        areas = trace.get("areas", [])
        for item in trace.get("images", []):
            if item.get("excluded"):
                continue
            center = (
                _valid_rect(item["bbox"], "이미지").tl + pymupdf.Rect(item["bbox"]).br
            ) / 2
            indices = [
                i for i, area in enumerate(areas) if center in pymupdf.Rect(area)
            ]
            if len(indices) != 1:
                raise ValueError(
                    f"{page_no}쪽 이미지 {item.get('placement')}의 읽기 면이 유일하지 않습니다."
                )
            side = _reading_side(indices[0], areas)
            positions[(page_no, side, item["xref"])].append(
                (item["bbox"][1], item["placement"])
            )
    by_block = defaultdict(list)
    for index, block in enumerate(blocks, 1):
        if block.get("type") != "image":
            continue
        filename = block.get("file") or ""
        pattern = rf"{re.escape(document_id)}_p([0-9]+)_([0-9]+)\.[A-Za-z0-9]+"
        match = re.fullmatch(pattern, Path(filename).name)
        if (
            not match
            or int(match.group(1)) != block.get("page")
            or block.get("page") != block.get("page_end")
        ):
            raise ValueError(f"이미지 블록 {index}의 원본 배치를 확인할 수 없습니다.")
        by_block[(block["page"], block.get("side_start"), int(match.group(2)))].append(
            index
        )
    if set(positions) != set(by_block):
        raise ValueError("원본 이미지 블록과 파서 이미지 추적의 그룹이 다릅니다.")
    bindings = {}
    for key, ordered_positions in positions.items():
        indices = by_block[key]
        ordered_positions.sort(key=lambda x: (x[0], x[1]))
        if len(indices) != len(ordered_positions):
            raise ValueError(f"원본 이미지 블록과 배치 수가 다릅니다: {key}")
        for index, (_, placement) in zip(indices, ordered_positions):
            bindings[(key[0], placement)] = index
    return bindings


def apply_cell_image_plans(blocks, plans, traces):
    """여러 (표 블록 순서, 셀 계획)을 원본 중간 블록 복사본에 원자적으로 반영한다.

    같은 파일의 다른 배치와 기존 파일 자체는 보존한다. 페이지·면을 넘는 표나
    셀 구조가 달라진 표는 자동 연결하지 않고 오류로 알린다. JSON 변환은 하지 않는다.
    """
    plans = list(plans)
    if not plans:
        return {
            "blocks": deepcopy(blocks),
            "removed_image_block_orders": [],
            "crops": [],
            "source_files_deleted": False,
        }
    did = plans[0][1]["document_id"]
    if any(plan["document_id"] != did for _, plan in plans):
        raise ValueError("서로 다른 문서의 계획을 함께 적용할 수 없습니다.")
    bindings = bind_image_placements(blocks, traces, did)
    table_plans, remove, crops = {}, set(), []
    used = {b.get("file") for b in blocks if b.get("type") == "image" and b.get("file")}
    names = set()
    for table_block_order, plan in plans:
        if not isinstance(table_block_order, int) or not 1 <= table_block_order <= len(
            blocks
        ):
            raise ValueError("표 블록 순서가 올바르지 않습니다.")
        if table_block_order in table_plans:
            raise ValueError("한 표 블록에 여러 계획을 자동으로 적용하지 않습니다.")
        target = blocks[table_block_order - 1]
        if target.get("type") != "table":
            raise ValueError("선택한 블록은 표가 아닙니다.")
        if plan.get("block_plan"):
            if plan.get("table_block_order") != table_block_order:
                raise ValueError("원본 표 블록과 계획의 순서가 다릅니다.")
            target_cells = deepcopy(target.get("cells", []))
        else:
            if (
                target.get("page") != plan["page"]
                or target.get("page_end") != plan["page"]
                or target.get("side_start") != plan["side"]
                or target.get("side_end") != plan["side"]
            ):
                raise ValueError(
                    "페이지·면을 넘거나 위치가 다른 표는 자동 연결하지 않습니다."
                )
            target_cells = [_without_bbox(cell) for cell in target.get("cells", [])]
        if (
            target.get("rows") != plan["original_rows"]
            or target.get("cols") != plan["original_cols"]
            or target_cells != plan["original_cells"]
        ):
            raise ValueError(
                "페이지 표와 중간 표 블록의 셀 구조가 달라 자동 연결하지 않습니다."
            )
        for page_no, placement, _xref in plan["exclude_placements"]:
            key = (page_no, placement)
            if key not in bindings:
                raise ValueError(f"원본 이미지 블록을 찾을 수 없습니다: {key}")
            remove.add(bindings[key])
        for crop in plan["crops"]:
            name = crop["filename"]
            if name in names or name in used:
                raise ValueError("셀 이미지 파일명이 중복됩니다.")
            names.add(name)
            crops.append(crop)
        table_plans[table_block_order] = plan
    if remove.intersection(table_plans):
        raise ValueError("표 블록이 이미지 제외 목록과 충돌합니다.")
    result = []
    for index, block in enumerate(blocks, 1):
        if index in remove:
            continue
        if index in table_plans:
            plan = table_plans[index]
            new_table = deepcopy(block)
            new_table["cells"] = [
                _without_bbox(cell) for cell in plan["table"]["cells"]
            ]
            result.append(new_table)
            result.extend(deepcopy(plan["image_blocks"]))
        else:
            result.append(deepcopy(block))
    return {
        "blocks": result,
        "removed_image_block_orders": sorted(remove),
        "crops": crops,
        "source_files_deleted": False,
    }


def apply_cell_image_plan(blocks, plan, traces, table_block_order):
    """한 표에 대한 계획을 적용한다. 여러 표는 apply_cell_image_plans를 사용한다."""
    return apply_cell_image_plans(blocks, [(table_block_order, plan)], traces)


def build_block_cell_image_plan(
    pdf, document_id, table_block_order, table, traces, *, table_kind, dpi=130
):
    """페이지를 넘는 표도 지원하는 셀 이미지 계획. 최종 JSON 변환은 하지 않는다.

    extract_pdf(..., trace=..., capture_cell_sources=True) 직후의 일반 표 블록만
    사용한다. 표의 각 셀에 보존된 페이지·면별 원본 bbox를 이용한다.
    """
    if table_kind != "data":
        raise ValueError("일반 표(data)로 확인된 블록만 처리할 수 있습니다.")
    if not re.fullmatch(r"F0[0-9]{2}", document_id):
        raise ValueError("문서 ID는 F000~F099여야 합니다.")
    if not isinstance(table_block_order, int) or table_block_order < 1:
        raise ValueError("표 블록 순서는 1 이상의 정수여야 합니다.")
    if table.get("type") != "table" or not table.get("cells"):
        raise ValueError("셀 위치가 보존된 일반 표 블록이 필요합니다.")
    if not isinstance(dpi, int) or not 36 <= dpi <= 600:
        raise ValueError("dpi는 36~600 사이 정수여야 합니다.")
    table_copy = deepcopy(table)
    original_cells = deepcopy(table["cells"])
    cache, crops, image_blocks, excluded = {}, [], [], {}
    for cell_number, cell in enumerate(table_copy["cells"], 1):
        sources = cell.get("_sources")
        if not isinstance(sources, list) or not sources:
            raise ValueError(
                "셀 위치가 없습니다. capture_cell_sources=True로 다시 추출해 주세요."
            )
        filenames = []
        for source_number, source in enumerate(sources, 1):
            page_no = source.get("page")
            if (
                not isinstance(page_no, int)
                or not 1 <= page_no <= pdf.page_count
                or page_no not in traces
            ):
                raise ValueError("셀의 PDF 페이지 또는 추적 정보가 올바르지 않습니다.")
            trace = traces[page_no]
            areas = trace.get("areas", [])
            matching = [
                i
                for i in range(len(areas))
                if _reading_side(i, areas) == source.get("side")
            ]
            if len(matching) != 1:
                raise ValueError("셀의 읽기 면을 찾을 수 없습니다.")
            area_index = matching[0]
            page = pdf[page_no - 1]
            if page.rotation:
                raise ValueError("회전된 페이지의 셀 좌표는 아직 지원하지 않습니다.")
            area = _valid_rect(areas[area_index], "읽기 영역")
            if area & page.rect != area:
                raise ValueError("읽기 영역이 PDF 페이지를 벗어났습니다.")
            cell_box = _valid_rect(source.get("bbox"), "셀")
            clip = cell_box & area & page.rect
            if clip.is_empty:
                raise ValueError("셀 bbox가 읽기 영역과 겹치지 않습니다.")
            if page_no not in cache:
                actual_images = read_image_placements(page)
                available = []
                for image in trace.get("images", []):
                    placement = image.get("placement")
                    if not isinstance(placement, int) or not 1 <= placement <= len(
                        actual_images
                    ):
                        raise ValueError("이미지 배치 번호가 원본과 다릅니다.")
                    actual = actual_images[placement - 1]
                    box = _valid_rect(image["bbox"], "이미지")
                    if int(image.get("xref") or 0) != int(
                        actual.get("xref") or 0
                    ) or any(
                        abs(float(a) - float(b)) > 0.01
                        for a, b in zip(box, actual["bbox"])
                    ):
                        raise ValueError(
                            "이미지 추적 정보가 현재 원본 페이지와 다릅니다."
                        )
                    if not image.get("excluded"):
                        available.append((image, box))
                cache[page_no] = available
            members = []
            for image, box in cache[page_no]:
                part = box & clip
                if not part.is_empty and part.get_area() > 0:
                    members.append(image)
                    excluded[(page_no, image["placement"])] = image["xref"]
            if not members:
                continue
            filename = (
                f"{document_id}-page{page_no:03d}-r{area_index + 1}-"
                f"b{table_block_order:04d}-c{cell_number:03d}-s{source_number:02d}.png"
            )
            placements = sorted(image["placement"] for image in members)
            crops.append(
                {
                    "filename": filename,
                    "png": render_region(page, clip, dpi),
                    "page": page_no,
                    "side": source["side"],
                    "bbox": tuple(clip),
                    "cell_index": cell_number,
                    "row": cell["row"],
                    "col": cell["col"],
                    "source_placements": placements,
                }
            )
            image_blocks.append(
                {
                    "type": "image",
                    "name": filename,
                    "file": filename,
                    "page": page_no,
                    "page_end": page_no,
                    "side_start": source["side"],
                    "side_end": source["side"],
                    "_cell_source": {
                        "table_block_order": table_block_order,
                        "row": cell["row"],
                        "col": cell["col"],
                        "placements": placements,
                    },
                }
            )
            filenames.append(filename)
        if filenames:
            cell["text"] = (
                (cell.get("text") or "")
                + "\n"
                + "\n".join(f"[그림: {f}]" for f in filenames)
            ).strip()
    return {
        "document_id": document_id,
        "block_plan": True,
        "table_block_order": table_block_order,
        "original_rows": table["rows"],
        "original_cols": table["cols"],
        "original_cells": original_cells,
        "table": table_copy,
        "crops": crops,
        "image_blocks": image_blocks,
        "exclude_placements": [
            (page, placement, excluded[(page, placement)])
            for page, placement in sorted(excluded)
        ],
    }
