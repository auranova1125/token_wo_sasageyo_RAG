"""PDF 읽기 면별 인쇄 쪽번호 후보와 최종 범위 변환."""
import re
import unicodedata
import warnings
from collections import Counter
import pymupdf
from .extractors.pdf_layout import pdf_lines

def number_candidates(page, reading_area, original_lines, margin_ratio=0.12):
    """원본 줄을 보존한 채 인쇄 쪽번호 후보를 찾는다. OCR과 번호 추정은 하지 않는다."""
    if page.rotation:
        return {"인쇄 쪽번호":None,"상태":"회전 좌표 검토","후보":[]}
    area=pymupdf.Rect(reading_area)&page.rect
    if area.is_empty or not 0<margin_ratio<.5:
        raise ValueError("읽기 영역 또는 검사 비율이 올바르지 않습니다.")
    margins=[]
    for line in original_lines:
        box=pymupdf.Rect(line["box"]);mid=(box.tl+box.br)/2
        if mid not in area:continue
        pos=(mid.y-area.y0)/area.height
        zone="상단" if pos<=margin_ratio else ("하단" if pos>=1-margin_ratio else None)
        if zone is not None:
            text=unicodedata.normalize("NFKC",line["text"]).strip()
            margins.append({"box":box,"text":text,"compact":re.sub(r"\s+","",text),"zone":zone})
    strong=[];weak=[]
    dash=re.compile(r"^[-‐‑‒–—−]([0-9]{1,4})[-‐‑‒–—−]$")
    named=re.compile(r"^(?:페이지|쪽번호|쪽|page)[:：]?([0-9]{1,4})(?:/([0-9]{1,4}))?$",re.I)
    label=re.compile(r"^(?:페이지|쪽번호|쪽|page)[:：]?$",re.I)
    ratio=re.compile(r"^([0-9]{1,4})/([0-9]{1,4})$")
    number=re.compile(r"^[0-9]{1,4}$")
    for item in margins:
        text=item["compact"];match=dash.fullmatch(text);kind=None;value=None;evidence=item["text"]
        if match:
            kind="양쪽 줄표";value=int(match.group(1))
        else:
            match=named.fullmatch(text)
            if match:
                current=int(match.group(1));total=int(match.group(2)) if match.group(2) else None
                if total is None or 0<current<=total:kind="쪽번호 문구";value=current
            else:
                frac=ratio.fullmatch(text)
                # 페이지 라벨과 값이 서로 다른 텍스트 줄이면 같은 높이·가까운 오른쪽 값만 연결한다.
                if frac or number.fullmatch(text):
                    current=int(frac.group(1)) if frac else int(text)
                    total=int(frac.group(2)) if frac else None
                    candidates=[]
                    for other in margins:
                        if other is item or other["zone"]!=item["zone"] or not label.fullmatch(other["compact"]):continue
                        a,b=other["box"],item["box"]
                        overlap=max(0.,min(a.y1,b.y1)-max(a.y0,b.y0))
                        gap=b.x0-a.x1
                        if overlap>=.5*min(a.height,b.height) and -2<=gap<=area.width*.15:
                            candidates.append((abs(gap),other))
                    candidates.sort(key=lambda x:x[0])
                    if len(candidates)==1 and (total is None or 0<current<=total):
                        kind="쪽번호 문구·값 분리";value=current;evidence=candidates[0][1]["text"]+" "+item["text"]
                    elif current>0:
                        weak.append({"값":current,"표기":item["text"],"종류":"단독 숫자·검토" if not frac else "라벨 없는 분수·검토",
                                     "영역":item["zone"],"bbox":tuple(item["box"]),"명시적 표기":False})
        if kind and value and value>0:
            strong.append({"값":value,"표기":evidence,"종류":kind,"영역":item["zone"],"bbox":tuple(item["box"]),"명시적 표기":True})
    # 서로 다른 후보를 추측으로 고르지 않는다. 같은 값이어도 위치가 둘이면 검토한다.
    if len(strong)==1: return {"인쇄 쪽번호":strong[0]["값"],"상태":"자동 후보 · 원문 검토","후보":strong+weak}
    if len(strong)>1:return {"인쇄 쪽번호":None,"상태":"번호 후보 여러 개 · 검토","후보":strong+weak}
    if weak:return {"인쇄 쪽번호":None,"상태":"단독 숫자 등 · 검토","후보":weak}
    return {"인쇄 쪽번호":None,"상태":"미탐지","후보":[]}


def collect_printed_pages(path, trace, margin_ratio=0.12):
    """원본과 추적 읽기 영역에서 {(물리 페이지, 면): 인쇄 쪽번호 또는 None}을 만든다.

    인쇄 번호는 명시적인 자동 후보이고, 그 외에는 None이다. 상태별 개수를 함께 반환한다.
    """
    numbers, counts = {}, Counter()
    with pymupdf.open(path) as pdf:
        for page in pdf:
            no = page.number + 1
            if no not in trace:
                raise ValueError(f"PDF {no}쪽의 파서 읽기 영역이 없습니다.")
            areas = trace[no].get("areas", [])
            if len(areas) not in (1, 2):
                raise ValueError(f"PDF {no}쪽의 읽기 영역 수가 올바르지 않습니다.")
            lines = pdf_lines(page)
            for i, area in enumerate(areas):
                side = "전체" if len(areas) == 1 else ("왼쪽" if i == 0 else "오른쪽")
                result = number_candidates(page, area, lines, margin_ratio)
                numbers[(no, side)] = result["인쇄 쪽번호"]
                counts[result["상태"]] += 1
    missing = sum(value is None for value in numbers.values())
    if missing:
        warnings.warn(f"인쇄 쪽번호를 확인하지 못한 읽기 면 {missing}개는 null로 처리합니다.", RuntimeWarning)
    return numbers, dict(counts)


def printed_page_range(numbers):
    """to_spec에 전달하는 페이지 범위 함수. 불명·역순 번호는 추정하지 않는다."""
    def lookup(block, page_key, side_key):
        page, side = block.get(page_key), block.get(side_key)
        return numbers.get((page, side)) if page is not None and side is not None else None

    def page_range(blocks):
        if not blocks:
            return {"page_start": None, "page_end": None}
        start = lookup(blocks[0], "page", "side_start")
        end = lookup(blocks[-1], "page_end", "side_end")
        if start is None:
            if end is not None:
                warnings.warn("인쇄 시작 쪽번호가 없어 끝 쪽번호도 null로 기록합니다.", RuntimeWarning)
            end = None
        elif end is not None and end < start:
            warnings.warn("인쇄 쪽번호가 역순이므로 시작·끝을 null로 기록합니다.", RuntimeWarning)
            start = end = None
        return {"page_start": start, "page_end": end}
    return page_range
