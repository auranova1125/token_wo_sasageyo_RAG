"""RFP 원본 파일(hwp, pdf) 하나를 팀 공통 규격 JSON으로 바꾼다.

실행 (프로젝트 루트에서):
    uv run python src/parsing/parse_document.py F034            # document_id로 (여러 개 가능)
경로는 팀 데이터 경로 규격(docs/DATA_LAYOUT.md)을 따른다. 모두 .gitignore 대상인 data/ 아래다.
    입력: data/raw/documents/{원본파일명}, data/raw/data_list.csv
    출력: data/parsed/F034.json, data/images/F034/
"""
import argparse
import json
import sys
import unicodedata
import warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):                      # 파일로 직접 실행할 때
    sys.path.insert(0, str(ROOT / "src"))

from parsing.common_rules import finalize, toc_headings
from parsing.olefile_extract import detect_headings, extract_hwp_rich
from parsing.pdf_extract import extract_pdf, pdf_headings
from parsing.pdf_page_numbers import collect_printed_pages, printed_page_range
from parsing.pdf_processing_integration import prepare_pdf_blocks
from parsing.spec import load_metadata, to_spec, validate

RAW = ROOT / "data" / "raw" / "documents"
CSV = ROOT / "data" / "raw" / "data_list.csv"
OUT = ROOT / "data" / "parsed"
IMAGES = ROOT / "data" / "images"


def hwp_headings(blocks):
    return toc_headings(blocks, detect_headings)


def parse_document(path, document_id, metadata, image_root=IMAGES):
    """원본 파일 하나 → 규격 문서(dict). 그림은 image_root/{document_id}/에 저장한다.
    path와 image_root는 프로젝트 안에 있어야 한다 (JSON에 프로젝트 기준 상대 경로로 적는다)."""
    path, image_dir = Path(path).resolve(), Path(image_root).resolve() / document_id
    suffix = path.suffix.lower()
    pdf_numbers = None
    original_images = {}
    if suffix == ".hwp":
        blocks = extract_hwp_rich(path, image_dir, document_id)
        heading_fn = hwp_headings
    elif suffix == ".pdf":
        if image_dir.exists() and any(image_dir.iterdir()):
            raise FileExistsError(f"기존 이미지 폴더가 비어 있지 않습니다: {image_dir}")
        prepared = prepare_pdf_blocks(path, image_dir, document_id)
        blocks = prepared["blocks"]
        pdf_numbers = prepared["printed_pages"]
        original_images = {item.name: item.read_bytes() for item in image_dir.iterdir() if item.is_file()}
        for crop in prepared["crops"]:
            target = image_dir / crop["filename"]
            with target.open("xb") as image_file:
                image_file.write(crop["png"])
        for block in blocks:
            if block.get("type") == "diagram" and block.get("_pdf_diagram_markdown"):
                block["type"] = "table"  # 공통 후처리에서 원래 셀 구조를 보존한다.
            for cell in block.get("cells", []):
                cell.pop("_sources", None)
                cell.pop("_bbox", None)
        if prepared["review"]:
            warnings.warn(f"PDF 후보 {len(prepared['review'])}건은 검토가 필요합니다.", RuntimeWarning)
        heading_fn = pdf_headings
    else:
        raise ValueError(f"아직 지원하지 않는 형식: {suffix}")
    finalize(blocks, document_id, heading_fn=heading_fn, image_dir=image_dir)
    for name, data in original_images.items():
        target = image_dir / name
        if not target.exists():
            target.write_bytes(data)
    kwargs = {"page_range_fn": printed_page_range(pdf_numbers)} if pdf_numbers is not None else {}
    return to_spec(blocks, document_id, path.relative_to(ROOT).as_posix(), metadata,
                   image_dir.relative_to(ROOT).as_posix(), **kwargs)


def main():
    ap = argparse.ArgumentParser(description="RFP 문서를 공통 규격 JSON으로 바꾼다")
    ap.add_argument("document_id", nargs="+", help="예: F034")
    wanted = ap.parse_args().document_id
    by_id = {did: (name, meta) for name, (did, meta) in load_metadata(CSV).items()}
    files = {unicodedata.normalize("NFC", p.name): p for p in RAW.iterdir()}
    for did in wanted:
        json_path = OUT / f"{did}.json"
        image_dir = IMAGES / did
        if json_path.exists() or image_dir.exists():
            raise FileExistsError(f"기존 파싱 결과가 있습니다: {json_path} 또는 {image_dir}")
    OUT.mkdir(parents=True, exist_ok=True)
    failed = False
    for did in wanted:
        name, meta = by_id[did]
        doc = parse_document(files[name], did, meta)
        errors = validate(doc, ROOT)
        failed |= bool(errors)
        with (OUT / f"{did}.json").open("x", encoding="utf-8") as file:
            json.dump(doc, file, ensure_ascii=False, indent=1)
        print(did, name, dict(Counter(b["type"] for b in doc["blocks"])), "규격 위반:", errors[:5] or "없음", flush=True)
    sys.exit(failed)


if __name__ == "__main__":
    main()
