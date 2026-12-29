"""인쇄 쪽번호 후보의 판정 결과와 블록별 쪽 범위를 구성한다."""

import warnings
from collections import Counter


def collect_printed_pages(candidates):
    """읽기 면별 판정에서 번호를 확정하고 미확인 건수를 기록한다."""
    numbers = {key: item["인쇄 쪽번호"] for key, item in candidates.items()}
    counts = Counter(item["상태"] for item in candidates.values())
    missing = sum(value is None for value in numbers.values())
    if missing:
        warnings.warn(
            f"인쇄 쪽번호를 확인하지 못한 읽기 면 {missing}개는 null로 처리합니다.",
            RuntimeWarning,
        )
    return numbers, dict(counts)


def printed_page_range(numbers):
    """블록의 인쇄 쪽번호 범위를 구한다. 불명·역순 번호는 추정하지 않는다."""

    def lookup(block, page_key, side_key):
        page, side = block.get(page_key), block.get(side_key)
        return (
            numbers.get((page, side)) if page is not None and side is not None else None
        )

    def page_range(blocks):
        if not blocks:
            return {"page_start": None, "page_end": None}
        start = lookup(blocks[0], "page", "side_start")
        end = lookup(blocks[-1], "page_end", "side_end")
        if start is None:
            if end is not None:
                warnings.warn(
                    "인쇄 시작 쪽번호가 없어 끝 쪽번호도 null로 기록합니다.",
                    RuntimeWarning,
                )
            end = None
        elif end is not None and end < start:
            warnings.warn(
                "인쇄 쪽번호가 역순이므로 시작·끝을 null로 기록합니다.", RuntimeWarning
            )
            start = end = None
        return {"page_start": start, "page_end": end}

    return page_range
