"""RFP 원본 파일(hwp, pdf) 하나를 팀 공통 규격 JSON으로 바꾼다.

실행 (프로젝트 루트에서):
    uv run --locked python src/parsing/parse_document.py --all --diagrams --llm  # 팀 표준: 전체 + 도식 변환 + LLM 절 제목
    uv run python src/parsing/parse_document.py F034            # document_id로 (여러 개 가능)
    uv run python src/parsing/parse_document.py F034 --llm      # 절 제목을 규칙 대신 LLM이 정함 (OpenAI 호출, 비용 발생)
    uv run python src/parsing/parse_document.py F034 --diagrams # 도식 표를 Mermaid로 (OpenAI 호출, 비용 발생)
세 옵션을 명시적으로 함께 지정한다. --llm을 생략하면 절 제목은 규칙으로 판별한다.
LLM 답은 data/processed/llm_sections/에 저장하며 모델·지시문·입력이 같으면 재사용한다.
--diagrams 없이 만들면 diagram 블록 content는 Mermaid가 아니라 줄마다 칸 글자다 (팀 규격은 Mermaid).
경로는 팀 데이터 경로 규격(docs/DATA_LAYOUT.md)을 따른다. 모두 .gitignore 대상인 data/ 아래다.
    입력: data/raw/documents/{원본파일명}, data/raw/data_list.csv
    출력: data/parsed/F034.json, data/images/F034/
"""

import argparse
import json
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):  # 파일로 직접 실행할 때
    sys.path.insert(0, str(ROOT / "src"))

from parsing.common_rules import finalize
from parsing.extractors.olefile_extractor import extract_with_olefile
from parsing.extractors.pdf_extractor import extract_pdf
from parsing.llm_diagrams import apply_diagrams
from parsing.llm_headings import make_llm_headings
from parsing.sections import detect_headings, pdf_headings, toc_headings
from parsing.spec import load_metadata, to_spec, validate

RAW = ROOT / "data" / "raw" / "documents"
CSV = ROOT / "data" / "raw" / "data_list.csv"
OUT = ROOT / "data" / "parsed"
IMAGES = ROOT / "data" / "images"


def hwp_headings(blocks):
    return toc_headings(blocks, detect_headings)


def parse_document(
    path,
    document_id,
    metadata,
    image_root=IMAGES,
    headings="rule",
    llm_log=None,
    diagrams=False,
    diagram_log=None,
):
    """원본 파일 하나 → 규격 문서(dict). 그림은 image_root/{document_id}/에 저장한다.
    path와 image_root는 프로젝트 안에 있어야 한다 (JSON에 프로젝트 기준 상대 경로로 적는다).
    headings: 절 제목을 정하는 방식. "rule"(목차·별지·번호 규칙) 또는 "llm"(llm_headings, 답은 저장해 다시 씀).
    llm_log: headings="llm"일 때 토큰 수·버린 답을 받을 dict (선택).
    diagrams: True면 diagram 블록을 Mermaid로 바꾼다 (llm_diagrams.apply_diagrams, 연결 표가 아니면 table로).
    diagram_log: diagrams=True일 때 표마다 결과를 받을 list (선택)."""
    path, image_dir = Path(path).resolve(), Path(image_root).resolve() / document_id
    suffix = path.suffix.lower()
    if suffix == ".hwp":
        blocks = extract_with_olefile(path, image_dir, document_id)
        heading_fn = hwp_headings
    elif suffix == ".pdf":
        blocks = extract_pdf(path, image_dir, document_id)
        heading_fn = pdf_headings
    else:
        raise ValueError(f"아직 지원하지 않는 형식: {suffix}")
    if headings == "llm":
        heading_fn = make_llm_headings(document_id, path, log=llm_log)
    elif headings != "rule":
        raise ValueError(f"headings는 'rule' 또는 'llm': {headings}")
    finalize(blocks, document_id, heading_fn=heading_fn, image_dir=image_dir)
    doc = to_spec(
        blocks,
        document_id,
        path.relative_to(ROOT).as_posix(),
        metadata,
        image_dir.relative_to(ROOT).as_posix(),
    )
    return apply_diagrams(doc, log=diagram_log) if diagrams else doc


def main():
    ap = argparse.ArgumentParser(description="RFP 문서를 공통 규격 JSON으로 바꾼다")
    ap.add_argument("document_id", nargs="*", help="예: F034")
    ap.add_argument(
        "--all",
        action="store_true",
        help="data_list.csv의 문서 전부 (중복으로 빠진 F015·F046 제외)",
    )
    ap.add_argument(
        "--llm",
        action="store_true",
        help="절 제목을 규칙 대신 LLM이 정한다 (OpenAI 호출)",
    )
    ap.add_argument(
        "--diagrams",
        action="store_true",
        help="도식 표를 Mermaid로 바꾼다 (OpenAI 호출, 칸 그림 입력)",
    )
    args = ap.parse_args()
    by_id = {did: (name, meta) for name, (did, meta) in load_metadata(CSV).items()}
    wanted = sorted(by_id) if args.all else args.document_id
    if not wanted:
        ap.error("document_id를 주거나 --all을 쓰세요")
    headings, llm_log = ("llm" if args.llm else "rule"), {}
    files = {unicodedata.normalize("NFC", p.name): p for p in RAW.iterdir()}
    OUT.mkdir(parents=True, exist_ok=True)
    failed = False
    for did in wanted:
        name, meta = by_id[did]
        diagram_log = []
        doc = parse_document(
            files[name],
            did,
            meta,
            headings=headings,
            llm_log=llm_log,
            diagrams=args.diagrams,
            diagram_log=diagram_log,
        )
        errors = validate(doc, ROOT)
        failed |= bool(errors)
        (OUT / f"{did}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        llm = (
            f" | LLM 제목 {llm_log[did]['쓴 답']}개, 버린 답 {len(llm_log[did]['버린 답'])}개"
            if did in llm_log
            else ""
        )
        dia = (
            f" | 도식 {dict(Counter(d['source'] for d in diagram_log))}"
            if diagram_log
            else ""
        )
        print(
            did,
            name,
            dict(Counter(b["type"] for b in doc["blocks"])),
            "규격 위반:",
            errors[:5] or "없음",
            llm,
            dia,
            flush=True,
        )
    sys.exit(failed)


if __name__ == "__main__":
    main()
