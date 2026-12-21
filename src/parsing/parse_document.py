"""RFP 원본 파일(hwp, pdf) 하나를 팀 공통 규격 JSON으로 바꾼다.

실행 (프로젝트 루트에서):
    uv run python src/parsing/parse_document.py F034            # document_id로 (여러 개 가능)
출력 (RFP 내용이 들어가므로 .gitignore 대상인 data/ 아래):
    data/processed/parsed/F034.json
    data/processed/parsed/images/F034/
"""
import argparse
import json
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):                      # 파일로 직접 실행할 때
    sys.path.insert(0, str(ROOT / "src"))

from parsing.common_rules import finalize, toc_headings
from parsing.olefile_extract import detect_headings, extract_hwp_rich
from parsing.pdf_extract import extract_pdf, pdf_headings
from parsing.spec import load_metadata, to_spec, validate

RAW = ROOT / "data" / "raw"
CSV = ROOT / "data" / "data_list.csv"
OUT = ROOT / "data" / "processed" / "parsed"


def hwp_headings(blocks):
    return toc_headings(blocks, detect_headings)


def parse_document(path, document_id, metadata, out_dir=OUT):
    """원본 파일 하나 → 규격 문서(dict). 그림은 out_dir/images/{document_id}/에 저장한다."""
    path, image_dir = Path(path).resolve(), Path(out_dir).resolve() / "images" / document_id
    suffix = path.suffix.lower()
    if suffix == ".hwp":
        blocks = extract_hwp_rich(path, image_dir, document_id)
        heading_fn = hwp_headings
    elif suffix == ".pdf":
        blocks = extract_pdf(path, image_dir, document_id)
        heading_fn = pdf_headings
    else:
        raise ValueError(f"아직 지원하지 않는 형식: {suffix}")
    finalize(blocks, document_id, heading_fn=heading_fn, image_dir=image_dir)
    return to_spec(blocks, document_id, path.relative_to(ROOT).as_posix(), metadata,
                   image_dir.relative_to(ROOT).as_posix())


def main():
    ap = argparse.ArgumentParser(description="RFP 문서를 공통 규격 JSON으로 바꾼다")
    ap.add_argument("document_id", nargs="+", help="예: F034")
    wanted = ap.parse_args().document_id
    by_id = {did: (name, meta) for name, (did, meta) in load_metadata(CSV).items()}
    files = {unicodedata.normalize("NFC", p.name): p for p in RAW.iterdir()}
    OUT.mkdir(parents=True, exist_ok=True)
    failed = False
    for did in wanted:
        name, meta = by_id[did]
        doc = parse_document(files[name], did, meta)
        errors = validate(doc, ROOT)
        failed |= bool(errors)
        (OUT / f"{did}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(did, name, dict(Counter(b["type"] for b in doc["blocks"])), "규격 위반:", errors[:5] or "없음", flush=True)
    sys.exit(failed)


if __name__ == "__main__":
    main()
