"""PDF 선·상자 좌표로 도식 후보를 분류하고 해당 영역의 블록을 대체한다."""

from copy import deepcopy

import pymupdf

from ...block_text_conversion import table_markdown
from ...extractors.pdf.layout import center
from ...extractors.pdf.source import PageGeometry
from ...extractors.pdf.tables import grid_index
from ...images.pdf import render_region

td78_min_cluster_width_pt = 20.0
td78_min_cluster_height_pt = 15.0
td78_max_region_ratio = 0.60
td78_tolerance_pt = 2.0
td78_min_box_gap_pt = 2.0


def td78_intersection(a, b):
    r = pymupdf.Rect(a) & pymupdf.Rect(b)
    return max(r.width, 0) * max(r.height, 0)


def td78_edge_distance(point, box):
    """점에서 사각형 경계까지의 최소 거리."""
    import math

    p = pymupdf.Point(point)
    r = pymupdf.Rect(box)

    def segment(a, b):
        dx, dy = b.x - a.x, b.y - a.y
        length = dx * dx + dy * dy
        if not length:
            return math.hypot(p.x - a.x, p.y - a.y)
        t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length))
        return math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy))

    return min(
        segment(a, b)
        for a, b in [(r.tl, r.tr), (r.tr, r.br), (r.br, r.bl), (r.bl, r.tl)]
    )


def td78_shapes_and_lines(box, drawings, words):
    """표 영역의 텍스트 포함 사각형과 실제 stroke 직선. 곡선 등은 개수만 기록."""
    box = pymupdf.Rect(box)
    shapes, lines, skipped = [], [], 0
    seen_shapes, seen_lines = set(), set()
    for drawing in drawings:
        for item in drawing.get("items", []):
            if item[0] == "re":
                rect = pymupdf.Rect(item[1])
                area = rect.get_area()
                if area <= 16 or td78_intersection(rect, box) / area < 0.98:
                    continue
                if not any(center(pymupdf.Rect(w[:4])) in rect for w in words):
                    continue
                key = tuple(round(v, 2) for v in rect)
                if key not in seen_shapes:
                    seen_shapes.add(key)
                    shapes.append(
                        {
                            "bbox": tuple(rect),
                            "채우기": drawing.get("fill") is not None,
                            "선 유형": drawing.get("type"),
                        }
                    )
            elif item[0] == "l" and "s" in (drawing.get("type") or ""):
                a, b = pymupdf.Point(item[1]), pymupdf.Point(item[2])
                expanded = pymupdf.Rect(
                    box.x0 - td78_tolerance_pt,
                    box.y0 - td78_tolerance_pt,
                    box.x1 + td78_tolerance_pt,
                    box.y1 + td78_tolerance_pt,
                )
                if a not in expanded or b not in expanded or a == b:
                    continue
                key = tuple(
                    sorted(
                        ((round(a.x, 2), round(a.y, 2)), (round(b.x, 2), round(b.y, 2)))
                    )
                )
                if key not in seen_lines:
                    seen_lines.add(key)
                    lines.append({"시작": (a.x, a.y), "끝": (b.x, b.y)})
            elif item[0] not in ("l", "re"):
                skipped += 1
    return shapes, lines, skipped


def td78_connections(shapes, lines):
    """서로 떨어진 상자에 선의 끝이나 분기가 이어지는지 확인한다.
    내부끼리의 단순 교차, 화살표 방향과 관계 의미는 해석하지 않는다.
    """
    import math

    def follows_box_edge(line, shape):
        a, b = line["시작"], line["끝"]
        r = pymupdf.Rect(shape["bbox"])
        tol = td78_tolerance_pt
        if abs(a[0] - b[0]) <= 0.1 and min(abs(a[0] - r.x0), abs(a[0] - r.x1)) <= tol:
            overlap = max(0.0, min(max(a[1], b[1]), r.y1) - max(min(a[1], b[1]), r.y0))
            return overlap >= 0.8 * min(abs(a[1] - b[1]), r.height)
        if abs(a[1] - b[1]) <= 0.1 and min(abs(a[1] - r.y0), abs(a[1] - r.y1)) <= tol:
            overlap = max(0.0, min(max(a[0], b[0]), r.x1) - max(min(a[0], b[0]), r.x0))
            return overlap >= 0.8 * min(abs(a[0] - b[0]), r.width)
        return False

    def point_segment(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        den = dx * dx + dy * dy
        if not den:
            return math.hypot(p[0] - a[0], p[1] - a[1])
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / den))
        return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))

    candidates = [
        line for line in lines if not any(follows_box_edge(line, s) for s in shapes)
    ]
    if len(candidates) > 500:
        return None  # 과도한 연결 탐색은 자동 확정하지 않는다.
    visited = set()
    evidence = []
    for start in range(len(candidates)):
        if start in visited:
            continue
        pending = [start]
        component = []
        while pending:
            i = pending.pop()
            if i in visited:
                continue
            visited.add(i)
            component.append(i)
            a = candidates[i]
            for j, b in enumerate(candidates):
                if j in visited or j == i:
                    continue
                gap = min(
                    point_segment(a["시작"], b["시작"], b["끝"]),
                    point_segment(a["끝"], b["시작"], b["끝"]),
                    point_segment(b["시작"], a["시작"], a["끝"]),
                    point_segment(b["끝"], a["시작"], a["끝"]),
                )
                if gap <= td78_tolerance_pt:
                    pending.append(j)
        attached = []
        for k, shape in enumerate(shapes):
            matches = [
                (td78_edge_distance(point, shape["bbox"]), point)
                for i in component
                for point in (candidates[i]["시작"], candidates[i]["끝"])
            ]
            if matches:
                distance, point = min(matches, key=lambda x: x[0])
                if distance <= td78_tolerance_pt:
                    attached.append((k, distance, point))
        for idx, (a, da, pa) in enumerate(attached):
            for b, db, pb in attached[idx + 1 :]:
                ra, rb = (
                    pymupdf.Rect(shapes[a]["bbox"]),
                    pymupdf.Rect(shapes[b]["bbox"]),
                )
                dx = max(ra.x0 - rb.x1, rb.x0 - ra.x1, 0)
                dy = max(ra.y0 - rb.y1, rb.y0 - ra.y1, 0)
                if max(dx, dy) < td78_min_box_gap_pt:
                    continue
                evidence.append(
                    {
                        "상자 A": a + 1,
                        "상자 B": b + 1,
                        "선 시작": pa,
                        "선 끝": pb,
                        "연결 선분": [candidates[i] for i in component],
                        "선분 수": len(component),
                        "최대 간격 pt": round(max(da, db), 3),
                    }
                )
    return evidence


def td78_classify(table, shapes, links):
    """검증 전 실험 규칙. 한 개 연결도 확정이 아닌 후보로 기록."""
    if len(shapes) >= 2 and links:
        return "diagram 후보", "텍스트가 있는 떨어진 상자 사이 선 연결"
    cells = table["cells"]
    nonempty = sum(bool(str(c.get("text") or "").strip()) for c in cells)
    if table["rows"] >= 2 and table["cols"] >= 2 and len(cells) >= 4 and nonempty >= 2:
        return "table 후보", "반복 행·열과 내용이 있는 셀이 있으나 도식 미탐지 가능"
    return "판단 보류", "표와 도식 분류 근거 부족"


def td78_map_cells(table):
    """원래 bbox와 가공 셀의 안전한 일대일 연결만 반환한다."""
    boxes, cells = table.get("boxes", []), table.get("cells", [])
    if len(boxes) != len(cells):
        return None, "원래 bbox와 가공 셀 개수가 달라 연결 보류"
    for bbox, cell in zip(boxes, cells):
        if grid_index(table["xs"], pymupdf.Rect(bbox).x0) != cell["col"]:
            return None, "원래 bbox와 가공 셀의 열 위치가 달라 연결 보류"
    return list(zip(boxes, cells)), None


def td78_coverage(inner, outer):
    inner = pymupdf.Rect(inner)
    return td78_intersection(inner, outer) / max(inner.get_area(), 1e-9)


def td78_line_first_page(page: PageGeometry, trace, did, page_no):
    """벡터 클러스터를 먼저 만들고 이후 표 셀 후보와 연결한다."""
    areas = [pymupdf.Rect(a) for a in trace["areas"]]
    lines = page.lines
    trace_lines = trace["lines"]
    if len(lines) != len(trace_lines) or not all(
        all(abs(float(a) - float(b)) < 0.01 for a, b in zip(t["bbox"], l["box"]))
        for t, l in zip(trace_lines, lines)
    ):
        raise ValueError("파서 추적과 텍스트 좌표가 다릅니다.")
    excluded = [pymupdf.Rect(t["bbox"]) for t in trace_lines if t["excluded"]]
    words = [
        w
        for w in page.words
        if not any(center(pymupdf.Rect(w[:4])) in e for e in excluded)
    ]
    # 같은 xref·좌표라도 서로 다른 배치일 수 있으므로 원래 배치 번호로 연결한다.
    if trace["images"] and "placement" not in trace["images"][0]:
        raise RuntimeError(
            "이전 파서가 메모리에 남았습니다. 커널을 재시작하고 0절부터 실행해 주세요."
        )
    trace_images = {v["placement"]: v for v in trace["images"]}
    images = []
    for n, item in enumerate(page.images, 1):
        b = pymupdf.Rect(item["bbox"])
        xref = int(item.get("xref") or 0)
        match = trace_images.get(n)
        area = next((i for i, a in enumerate(areas) if center(b) in a), None)
        if match is not None and not match["excluded"] and area is not None:
            images.append({"번호": n, "xref": xref, "bbox": tuple(b), "면 순서": area})

    # 후보 영역은 표 탐지 호출 전에 벡터 그리기에서 독립적으로 생성한다.
    drawings = page.drawings
    discovered = []
    small = 0
    for i, area in enumerate(areas):
        clusters = page.clusters[i]
        for raw in clusters:
            original = pymupdf.Rect(raw)
            box = original & area & page.rect
            if box.is_empty:
                continue
            if (
                box.width < td78_min_cluster_width_pt
                or box.height < td78_min_cluster_height_pt
            ):
                small += 1
                continue
            partial = td78_coverage(original, area) < 0.98
            discovered.append(
                {
                    "면 순서": i,
                    "bbox": tuple(box),
                    "원래 벡터 bbox": tuple(original),
                    "읽기 영역 잘림": partial,
                }
            )

    # 표 후보는 벡터 영역을 만든 뒤 셀·Markdown 생성에만 사용한다.
    table_error = page.table_error
    tables = []
    for n, (box, table) in enumerate(page.tables, 1):
        flags = [
            t["excluded"]
            for t, line in zip(trace_lines, lines)
            if center(line["box"]) in box
        ]
        if all(flags):
            continue
        area_idx = next((i for i, a in enumerate(areas) if center(box) in a), None)
        if area_idx is not None:
            tables.append(
                {"번호": n, "bbox": tuple(box), "table": table, "면 순서": area_idx}
            )

    rows = []
    for n, candidate in enumerate(discovered, 1):
        i = candidate["면 순서"]
        area = areas[i]
        box = pymupdf.Rect(candidate["bbox"])
        candidate_words = [w for w in words if center(pymupdf.Rect(w[:4])) in box]
        candidate_images = [
            img
            for img in images
            if img["면 순서"] == i and td78_intersection(img["bbox"], box) > 0
        ]
        shapes, strokes, skipped = td78_shapes_and_lines(
            box, drawings=drawings, words=words
        )
        links = td78_connections(shapes, strokes)
        limited = links is None
        if limited:
            links = []
        matches = [
            t
            for t in tables
            if t["면 순서"] == i and td78_coverage(t["bbox"], box) >= 0.80
        ]
        reasons = []
        if candidate["읽기 영역 잘림"]:
            reasons.append("벡터 묶음이 읽기 영역 경계를 넘음")
        if box.get_area() / max(area.get_area(), 1) > td78_max_region_ratio:
            reasons.append("읽기 영역 대비 후보가 큼")
        if limited:
            reasons.append("직선 연결 수 제한")
        if len(matches) > 1:
            reasons.append("여러 표 후보와 겹침")
        if not candidate_words and not candidate_images:
            reasons.append("파서가 유지한 글자·이미지 없음")
        if table_error:
            reasons.append("셀 탐지 실패: " + table_error)
        if reasons:
            classification = "판단 보류"
        elif len(shapes) >= 2 and links:
            classification = "diagram 후보"
        elif len(matches) == 1:
            table = matches[0]["table"]
            classification, _ = td78_classify(table, shapes, links)
        else:
            classification = "판단 보류"
            reasons.append("표 또는 다이어그램 근거 부족")
        table = matches[0]["table"] if len(matches) == 1 else None
        table_no = matches[0]["번호"] if len(matches) == 1 else None
        crops = []
        map_error = None
        markdown = None
        if table is not None:
            draft = deepcopy(table)
            mapped, map_error = td78_map_cells(table)
            if map_error:
                reasons.append(map_error)
            if mapped is not None and classification == "table 후보":
                for cell_index, (cell_box, cell) in enumerate(mapped):
                    cell_rect = pymupdf.Rect(cell_box) & area & page.rect
                    if cell_rect.is_empty:
                        continue
                    members = [
                        v
                        for v in images
                        if v["면 순서"] == i
                        and td78_intersection(v["bbox"], cell_rect) > 0
                    ]
                    if not members:
                        continue
                    filename = (
                        f"{did}-page{page_no:03d}-v{n:03d}-c{cell_index + 1:03d}.png"
                    )
                    block = {
                        "block_id": f"{did}-p{page_no:03d}-v{n:03d}-c{cell_index + 1:03d}",
                        "type": "image",
                        "content": filename,
                        "position": {"page_start": page_no, "page_end": page_no},
                        "attributes": {},
                    }
                    crops.append(
                        {
                            "셀 번호": cell_index + 1,
                            "row": cell["row"],
                            "col": cell["col"],
                            "셀 bbox": tuple(cell_rect),
                            "이미지 번호": [v["번호"] for v in members],
                            "파일명 제안": filename,
                            "이미지 블록 예시": block,
                        }
                    )
                    original = draft["cells"][cell_index].get("text") or ""
                    draft["cells"][cell_index]["text"] = (
                        original + "\n[실험 이미지: " + filename + "]"
                    ).strip()
            markdown = table_markdown(draft)
        if map_error and classification == "table 후보":
            classification = "판단 보류"
        # 연결된 도식의 PNG 영역은 벡터 묶음을 출발점으로 이미지/글자를 포함하고 읽기 영역에 제한한다.
        expanded = pymupdf.Rect(box)
        for img in candidate_images:
            if center(pymupdf.Rect(img["bbox"])) in box:
                expanded |= pymupdf.Rect(img["bbox"])
        for word in candidate_words:
            expanded |= pymupdf.Rect(word[:4])
        expanded &= area
        expanded &= page.rect
        rows.append(
            {
                "문서 ID": did,
                "PDF 쪽": page_no,
                "후보 ID": f"{did}-p{page_no:03d}-v{n:03d}",
                "면 순서": i,
                "읽기 영역": tuple(area),
                "벡터 bbox": tuple(box),
                "PNG bbox": tuple(expanded),
                "분류": classification,
                "보류 사유": reasons,
                "텍스트 상자": shapes,
                "직선": strokes,
                "연결 단서": links,
                "미지원 그리기 수": skipped,
                "글자 수": len(candidate_words),
                "이미지 번호": [v["번호"] for v in candidate_images],
                "관련 표 번호": [t["번호"] for t in matches],
                "표 번호": table_no,
                "원래 Markdown": table_markdown(table) if table is not None else None,
                "실험 Markdown": markdown,
                "셀 이미지": crops,
                "매핑 보류": map_error,
            }
        )
    return rows, {
        "소형 벡터 묶음 제외": small,
        "표 탐지 오류": table_error,
        "벡터 묶음": len(discovered),
        "표 후보": len(tables),
    }


def analyze_page(page: PageGeometry, trace, document_id, page_no):
    """기존 파서의 읽기 영역과 제외 판정을 사용해 후보와 분류 근거를 반환한다."""
    rows, stats = td78_line_first_page(page, trace, document_id, page_no)
    excluded = [pymupdf.Rect(x["bbox"]) for x in trace["lines"] if x["excluded"]]
    words = [
        pymupdf.Rect(w[:4])
        for w in page.words
        if not any(center(pymupdf.Rect(w[:4])) in x for x in excluded)
    ]
    for row in rows:
        box = pymupdf.Rect(row["벡터 bbox"])
        overlapping = []
        for image in trace["images"]:
            img = pymupdf.Rect(image["bbox"])
            intersection = img & box
            if (
                image["excluded"]
                or intersection.is_empty
                or intersection.get_area() <= 0
            ):
                continue
            included = [tuple(w) for w in words if img.contains(w) and center(w) in box]
            overlapping.append(
                {
                    "배치 번호": image["placement"],
                    "xref": image["xref"],
                    "bbox": tuple(img),
                    "완전 포함 텍스트 수": len(included),
                }
            )
        row["이미지 내 텍스트 근거"] = overlapping
        blocked = [
            reason for reason in row["보류 사유"] if reason != "여러 표 후보와 겹침"
        ]
        if len(row["텍스트 상자"]) >= 2 and row["연결 단서"] and not blocked:
            row["자동 분류"] = "diagram"
            row["자동 분류 근거"] = "텍스트 상자 2개 이상과 상자 간 선 연결"
        elif blocked:
            row["자동 분류"] = "판단 보류"
            row["자동 분류 근거"] = ", ".join(blocked)
        else:
            row["자동 분류"] = "table" if row["분류"] == "table 후보" else "판단 보류"
            row["자동 분류 근거"] = (
                "표 후보"
                if row["자동 분류"] == "table"
                else "상자 간 선 연결 근거 부족"
            )
    return rows, stats


def render_diagram_png(page, candidate, dpi=130):
    """diagram 후보를 읽기 영역 내부로 제한해 PNG 바이트를 반환한다."""
    if candidate.get("자동 분류") != "diagram":
        raise ValueError("diagram으로 분류된 후보만 렌더링할 수 있습니다.")
    crop = (
        pymupdf.Rect(candidate["PNG bbox"])
        & pymupdf.Rect(candidate["읽기 영역"])
        & page.rect
    )
    if crop.is_empty:
        raise ValueError("다이어그램 이미지 영역이 비어 있습니다.")
    return render_region(page, crop, dpi)


def replace_diagram_blocks(
    blocks, candidate, page, side, bbox=None, threshold=0.98, dpi=130
):
    """위치가 기록된 중간 블록에서 한 diagram 후보를 대체한 복사본을 반환한다.

    페이지·면별 _locations의 모든 bbox가 98% 이상 포함된 블록만 대체한다.
    일부 겹침·다른 페이지/면의 블록은 유지하며, 파일을 읽거나 쓰지 않는다.
    반환 데이터는 실험용 중간 블록이지 최종 파이프라인 JSON이 아니다.
    """
    import re

    if not 0 < threshold <= 1:
        raise ValueError("포함 비율 기준은 0보다 크고 1 이하여야 합니다.")
    if candidate.get("자동 분류") != "diagram":
        raise ValueError("diagram으로 분류된 후보가 필요합니다.")
    candidate_id = candidate.get("후보 ID", "")
    if not re.fullmatch(r"F0[0-9]{2}-p[0-9]+-v[0-9]+", candidate_id):
        raise ValueError("후보 ID 형식이 올바르지 않습니다.")
    page_no = candidate.get("PDF 쪽")
    if page_no != page.number + 1:
        raise ValueError("후보와 전달한 PDF 페이지가 다릅니다.")
    if side not in ("전체", "왼쪽", "오른쪽"):
        raise ValueError("읽기 면은 전체·왼쪽·오른쪽 중 하나여야 합니다.")
    requested = pymupdf.Rect(candidate["PNG bbox"] if bbox is None else bbox)
    area = requested & pymupdf.Rect(candidate["읽기 영역"]) & page.rect
    if area.is_empty or area != requested:
        raise ValueError("다이어그램 bbox가 비어 있거나 읽기 영역을 벗어났습니다.")

    comparisons = []
    for order, block in enumerate(blocks, 1):
        locations = block.get("_locations")
        if not isinstance(locations, list) or not locations:
            raise ValueError(
                f"블록 {order}의 페이지·면별 위치가 없어 안전하게 비교할 수 없습니다."
            )
        details = []
        for loc in locations:
            if (
                not isinstance(loc, dict)
                or loc.get("side") not in ("전체", "왼쪽", "오른쪽")
                or not isinstance(loc.get("page"), int)
                or loc.get("bbox") is None
            ):
                raise ValueError(f"블록 {order}의 위치 정보가 올바르지 않습니다.")
            box = pymupdf.Rect(loc["bbox"])
            if box.is_empty or box.get_area() <= 0:
                raise ValueError(f"블록 {order}에 비어 있는 bbox가 있습니다.")
            same = loc["page"] == page_no and loc["side"] == side
            intersection = box & area if same else pymupdf.Rect()
            ratio = (
                intersection.get_area() / box.get_area()
                if same and not intersection.is_empty
                else 0.0
            )
            details.append({**loc, "동일 페이지·면": same, "포함 비율": ratio})
        if not any(d["동일 페이지·면"] for d in details):
            continue
        ratios = [d["포함 비율"] for d in details]
        if all(d["동일 페이지·면"] for d in details) and all(
            r >= threshold for r in ratios
        ):
            decision = "중복 처리 검토 후보"
        elif any(r > 0 for r in ratios):
            decision = "유지·검토"
        else:
            decision = "유지"
        comparisons.append(
            {
                "블록 순서": order,
                "유형": block["type"],
                "위치 목록": details,
                "판정": decision,
            }
        )

    remove = {r["블록 순서"] for r in comparisons if r["판정"] == "중복 처리 검토 후보"}
    if not remove:
        raise ValueError("중복 후보가 없어 다이어그램의 삽입 위치를 정할 수 없습니다.")
    contained_images = [
        r
        for r in comparisons
        if r["유형"] == "image" and r["판정"] == "중복 처리 검토 후보"
    ]
    partial_images = [
        r
        for r in comparisons
        if r["유형"] == "image"
        and r["판정"] == "유지·검토"
        and any(x["동일 페이지·면"] and x["포함 비율"] > 0 for x in r["위치 목록"])
    ]
    if partial_images and not contained_images:
        raise ValueError("이미지 객체가 일부만 겹쳐 블록 유형을 확정할 수 없습니다.")
    block_type = "image" if contained_images else "diagram"
    used_names = {
        b.get("file") for b in blocks if b.get("type") == "image" and b.get("file")
    }
    stem = candidate_id + "-preview"
    filename = stem + ".png"
    number = 1
    while filename in used_names:
        filename = f"{stem}-{number}.png"
        number += 1

    if block_type == "diagram":
        content_parts = []
        for order in sorted(remove):
            original = blocks[order - 1]
            if original["type"] == "table":
                content_parts.append(table_markdown(original))
            elif original["type"] == "text" and original.get("text"):
                content_parts.append(original["text"])
        content = "\n\n".join(content_parts)
    else:
        content = filename
    new_block = {
        "type": block_type,
        "content": content,
        "page": page_no,
        "page_end": page_no,
        "side_start": side,
        "side_end": side,
        "_locations": [
            {
                "page": page_no,
                "side": side,
                "bbox": tuple(area),
                "source": "diagram_preview",
            }
        ],
        "_preview_kind": "diagram",
        "_preview_candidate": candidate_id,
    }
    if block_type == "image":
        new_block.update({"name": filename, "file": filename})
    png = render_diagram_png(page, {**candidate, "PNG bbox": tuple(area)}, dpi=dpi)
    result = []
    for order, block in enumerate(blocks, 1):
        if order == min(remove):
            result.append(deepcopy(new_block))
        if order not in remove:
            result.append(deepcopy(block))
    removed = [
        {"블록 순서": i, "블록": deepcopy(blocks[i - 1])} for i in sorted(remove)
    ]
    retained_files = {
        b.get("file") for b in result if b.get("type") == "image" and b.get("file")
    }
    shared_files = sorted(
        {
            item["블록"].get("file")
            for item in removed
            if item["블록"].get("file") and item["블록"]["file"] in retained_files
        }
    )
    return {
        "blocks": result,
        "new_block": new_block,
        "removed": removed,
        "comparisons": comparisons,
        "review": [r for r in comparisons if r["판정"] == "유지·검토"],
        "png": png,
        "bbox": tuple(area),
        "preview_filename": filename,
        "shared_files": shared_files,
    }
