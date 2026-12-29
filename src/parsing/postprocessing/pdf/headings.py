"""PDF 책갈피와 목차·번호 규칙의 본문 제목 연결."""

import re
import unicodedata

from ..document_structure import (
    parse_toc,
    title_key,
    toc_core,
    toc_shape,
)
from ..heading_rules import pdf_headings


def pdf_headings_with_bookmarks(blocks, bookmarks):
    """기존 목차·번호 결과에 PDF 책갈피를 연결하고 본문 제목의 계층을 조정한다.

    책갈피 제목과 본문 제목의 비교 결과가 대상 페이지에서 하나로 확정되는 경우에만
    책갈피를 적용한다. 나머지는 기존 목차·번호 판별을 유지하고 검토 목록에 남긴다.
    """
    info = pdf_headings(blocks)

    # PDF 추출에서 Ⅱ.가 II(마침표 없음)로 바뀌는 경우를 본문과 정확히 비교한다.
    def roman_key(text):
        normalized = unicodedata.normalize("NFKC", text or "").strip()
        match = re.match(
            r"^([IVXLCDM]{1,7})(?:[.)]\s*|\s+)(?=[가-힣])(.+)$", normalized
        )
        return (match.group(1), title_key(match.group(2))) if match else None

    entries = parse_toc(blocks)
    roman_matches = 0
    matched_roman_titles = set()
    for entry in entries:
        key = roman_key(entry.get("title"))
        if not key:
            continue
        hits = [
            block
            for block in blocks
            if block.get("type") == "text"
            and block.get("part") == "body"
            and roman_key(block.get("text")) == key
        ]
        if len(hits) == 1:
            block = hits[0]
            if not block.get("heading_level") or block.get("heading_from") != "toc":
                block["heading_level"] = entry["level"]
                block["heading_text"] = block["text"].strip()
                block["heading_from"] = "toc_pdf_roman"
                roman_matches += 1
                matched_roman_titles.add(entry["title"])
    if isinstance(info.get("toc_missing"), list):
        old_missing = info["toc_missing"]
        info["toc_missing"] = [
            title for title in old_missing if title not in matched_roman_titles
        ]
        if isinstance(info.get("toc_found"), int):
            info["toc_found"] += len(old_missing) - len(info["toc_missing"])
    info["pdf_roman_matches"] = roman_matches
    matches = []
    review = []
    used = set()

    def comparison_key(text):
        # 문자 표현과 번호 모양은 비교에서만 정리하고 원본 제목은 그대로 둔다.
        text = unicodedata.normalize("NFKC", text or "").strip()
        text = re.sub(r"^[IVXLCDM]{1,7}(?:\s*[.)]\s*|\s+)(?=[가-힣])", "", text)
        return toc_core(text) or title_key(text)

    for entry in bookmarks or []:
        if len(entry) < 3:
            review.append({"title": "", "page": None, "reason": "책갈피 정보 부족"})
            continue
        level, title, page = entry[:3]
        if not isinstance(title, str) or not title.strip():
            review.append(
                {"title": title or "", "page": page, "reason": "책갈피 제목 없음"}
            )
            continue
        if (
            not isinstance(level, int)
            or level < 1
            or not isinstance(page, int)
            or page < 1
        ):
            review.append(
                {"title": title, "page": page, "reason": "단계 또는 페이지 확인 불가"}
            )
            continue

        key = comparison_key(title)
        if not key:
            review.append({"title": title, "page": page, "reason": "비교할 제목 없음"})
            continue
        candidates = []
        for index, block in enumerate(blocks):
            if block.get("type") != "text" or block.get("part") != "body":
                continue
            start = block.get("page")
            end = block.get("page_end") or start
            text = block.get("text", "").strip()
            if start is None or not start <= page <= end or not text or len(text) > 80:
                continue
            if comparison_key(text) == key:
                candidates.append(index)

        if len(candidates) != 1 or candidates[0] in used:
            review.append(
                {
                    "title": title,
                    "page": page,
                    "reason": f"본문 후보 {len(candidates)}개 또는 중복",
                }
            )
            continue

        index = candidates[0]
        used.add(index)
        matches.append((index, level, title, page))

    if not matches:
        info.update(
            bookmark_total=len(bookmarks or []),
            bookmark_matched=0,
            bookmark_review=review,
        )
        return info

    matches.sort(key=lambda item: item[0])
    # PDF의 책갈피에는 파일명·표지 같은 상위 컨테이너가 있을 수 있다.
    base_level = min(level for _, level, _, _ in matches)
    anchors = {
        index: (level - base_level + 1, title, page)
        for index, level, title, page in matches
    }
    active_level = None
    child_shapes = []

    for index, block in enumerate(blocks):
        if index in anchors:
            active_level, _, _ = anchors[index]
            block["heading_level"] = active_level
            block["heading_text"] = block["text"].strip()
            block["heading_from"] = "bookmark"
            child_shapes = []
            continue

        if (
            active_level is None
            or block.get("type") != "text"
            or block.get("part") != "body"
        ):
            continue
        if not block.get("heading_level"):
            continue

        # 책갈피로 찾은 상위 제목 아래에서 기존 목차·번호 제목을 보완한다.
        shape = toc_shape(block.get("text", "").strip())[0]
        if shape == "없음":
            continue
        if shape not in child_shapes:
            child_shapes.append(shape)
        block["heading_level"] = active_level + child_shapes.index(shape) + 1
        # 최종 경로의 제목은 실제 본문에서 추출한 표현을 사용한다.
        block["heading_text"] = block["text"].strip()

    info.update(
        bookmark_total=len(bookmarks or []),
        bookmark_matched=len(matches),
        bookmark_review=review,
    )
    return info


def bookmark_heading_rule(bookmarks, pdf_log):
    """공통 제목 처리 단계에서 책갈피를 적용하고 검토 항목을 수집한다."""

    def apply(blocks):
        result = pdf_headings_with_bookmarks(blocks, bookmarks)
        if pdf_log is not None:
            pdf_log.extend(
                {"reason": "bookmark", **entry}
                for entry in result.get("bookmark_review", [])
            )
        return result

    return apply
