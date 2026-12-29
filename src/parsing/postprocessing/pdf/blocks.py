"""PDF 전용 중간 블록 처리. JSON 변환은 수행하지 않는다."""

import warnings
from copy import deepcopy

import pymupdf

from ...extractors.pdf.source import PdfSource
from .diagrams import analyze_page, replace_diagram_blocks
from .page_numbers import collect_printed_pages
from .table_cell_images import apply_cell_image_plans, build_block_cell_image_plan
from .table_join import join_pdf_tables


def _collect_candidates(source, document_id):
    """페이지별 도식 후보와 인쇄 쪽번호를 수집한다."""
    trace = source.trace
    candidates, review = [], []
    page_candidates = {}
    for number, geometry, numbers in source.pages():
        page_candidates.update(numbers)
        rows, stats = analyze_page(geometry, trace[number], document_id, number)
        candidates.extend(rows)
        if stats.get("표 탐지 오류"):
            review.append({"page": number, "reason": stats["표 탐지 오류"]})
    printed, page_review = collect_printed_pages(page_candidates)
    review.extend(
        {"candidate": c["후보 ID"], "reason": c["자동 분류 근거"]}
        for c in candidates
        if c["자동 분류"] == "판단 보류"
    )
    return candidates, review, printed, page_review


def _attach_cell_images(source, document_id, candidates, diagrams, review):
    """도식과 겹치지 않는 일반 표에 셀 이미지를 연결한다."""
    blocks = source.blocks
    trace = source.trace
    pdf = source.document
    plans = []
    for order, block in enumerate(blocks, 1):
        if block["type"] != "table":
            continue
        locations = block.get("_locations", [])

        def touches(c, locations=locations):
            box = pymupdf.Rect(c["PNG bbox"])
            return any(
                loc["page"] == c["PDF 쪽"]
                and not (pymupdf.Rect(loc["bbox"]) & box).is_empty
                for loc in locations
            )

        if any(touches(c) for c in diagrams):
            continue
        matching = [c for c in candidates if c["자동 분류"] == "table" and touches(c)]
        if not matching:
            continue
        try:
            plan = build_block_cell_image_plan(
                pdf, document_id, order, block, trace, table_kind="data"
            )
            if plan["crops"]:
                plans.append((order, plan))
        except (ValueError, RuntimeError) as exc:
            review.append({"block": order, "reason": str(exc)})
    cell_result = apply_cell_image_plans(blocks, plans, trace)
    blocks = cell_result["blocks"]
    crops = list(cell_result["crops"])
    for _, plan in plans:
        for image, crop in zip(plan["image_blocks"], plan["crops"]):
            # apply_cell_image_plans returns copies: identify by unique filename.
            for block in blocks:
                if block.get("file") == image["file"]:
                    block["_locations"] = [
                        {
                            "page": crop["page"],
                            "side": crop["side"],
                            "bbox": crop["bbox"],
                            "source": "cell_image",
                        }
                    ]
    return blocks, crops


def _replace_diagrams(source, blocks, diagrams, crops, review):
    """도식 영역을 마크다운 또는 그림 블록으로 바꾼다."""
    pdf = source.document
    trace = source.trace
    for candidate in diagrams:
        page = pdf[candidate["PDF 쪽"] - 1]
        side = (
            "전체"
            if len(trace[candidate["PDF 쪽"]]["areas"]) == 1
            else ("왼쪽" if candidate["면 순서"] == 0 else "오른쪽")
        )
        try:
            result = replace_diagram_blocks(blocks, candidate, page, side)
            new = result["new_block"]
            if new["type"] == "diagram":
                removed = [item["블록"] for item in result["removed"]]
                if len(removed) != 1 or removed[0].get("type") != "table":
                    review.append(
                        {
                            "candidate": candidate["후보 ID"],
                            "reason": "도식에 대응하는 표가 하나로 확정되지 않음",
                        }
                    )
                    continue
                diagram = deepcopy(removed[0])
                diagram.update(
                    type="diagram",
                    content=new["content"],
                    _pdf_diagram_markdown=new["content"],
                    _preview_candidate=candidate["후보 ID"],
                )
                result["blocks"] = [
                    diagram
                    if block.get("_preview_candidate") == candidate["후보 ID"]
                    else block
                    for block in result["blocks"]
                ]
            else:
                crops.append(
                    {
                        "filename": result["preview_filename"],
                        "png": result["png"],
                        "page": candidate["PDF 쪽"],
                        "side": side,
                        "bbox": result["bbox"],
                    }
                )
            blocks = result["blocks"]
            review.extend(
                {"candidate": candidate["후보 ID"], "detail": x}
                for x in result["review"]
            )
        except (ValueError, RuntimeError) as exc:
            review.append({"candidate": candidate["후보 ID"], "reason": str(exc)})
    return blocks


def prepare_pdf_blocks(source: PdfSource, document_id: str):
    """추출한 페이지 정보를 바탕으로 표·도식·이미지 연결과 인쇄 번호를 결정한다."""
    for order, block in enumerate(source.blocks, 1):
        if block.get("type") == "table":
            block["_source_table_orders"] = [order]
    candidates, review, printed, page_review = _collect_candidates(source, document_id)
    diagrams = [c for c in candidates if c["자동 분류"] == "diagram"]
    blocks, crops = _attach_cell_images(
        source, document_id, candidates, diagrams, review
    )
    blocks = _replace_diagrams(source, blocks, diagrams, crops, review)
    blocks = join_pdf_tables(blocks, source.trace)
    for block in blocks:
        if block.get("type") == "diagram" and block.get("_pdf_diagram_markdown"):
            block["type"] = "table"
    if review:
        warnings.warn(f"PDF 후보 {len(review)}건은 검토가 필요합니다.", RuntimeWarning)
    return {
        "blocks": blocks,
        "trace": source.trace,
        "printed_pages": printed,
        "page_review": page_review,
        "crops": crops,
        "review": review,
    }
