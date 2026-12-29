"""실제 PDF를 파싱해 최종 규격 변환 전의 중간 블록과 이미지로 저장한다."""

import argparse
import json
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from ..block_text_conversion import convert_block_text
from ..document_input import load_metadata
from ..document_parser import parse_blocks


def export_intermediate(project_root, destination, document_ids):
    root = Path(project_root).resolve()
    destination = Path(destination).resolve()
    if not destination.is_relative_to(root / "data"):
        raise ValueError("중간 결과는 프로젝트 data 아래에 저장해야 합니다.")
    catalog = load_metadata(root / "data/raw/data_list.csv")
    by_id = {did: (name, metadata) for name, (did, metadata) in catalog.items()}
    paths = {
        unicodedata.normalize("NFC", p.name): p
        for p in (root / "data/raw/documents").glob("*.pdf")
    }
    for did in document_ids:
        if did not in by_id or by_id[did][0] not in paths:
            raise ValueError(f"PDF 목록과 문서 ID를 연결하지 못했습니다: {did}")
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "parsed").mkdir()
    (destination / "images").mkdir()
    result_rows = []
    for did in document_ids:
        name, metadata = by_id[did]
        source = paths[name]
        image_dir = destination / "images" / did
        heading_summary = {}
        result = parse_blocks(
            source, image_dir, did, headings="rule", summary=heading_summary
        )
        blocks = result["blocks"]
        printed = result["printed_pages"]
        id_counts = Counter(block.get("block_id") for block in blocks)
        id_seen = defaultdict(int)
        for block in blocks:
            group_id = block.get("block_id")
            if group_id and id_counts[group_id] > 1:
                id_seen[group_id] += 1
                block["source_group_block_id"] = group_id
                block["block_id"] = f"{group_id}-part{id_seen[group_id]:03d}"
            block["section"] = " > ".join(block.get("heading_path") or []) or None
            block["printed_page_start"] = printed.get(
                (block.get("page"), block.get("side_start"))
            )
            block["printed_page_end"] = printed.get(
                (block.get("page_end"), block.get("side_end"))
            )
            if block.get("_pdf_diagram_markdown"):
                block["content"] = block["_pdf_diagram_markdown"]
                block["type"] = "diagram"
            elif block["type"] == "image":
                block["content"] = block.get("file", "")
            else:
                block["content"] = convert_block_text(block)
            if block["type"] == "image" and not (image_dir / block["file"]).is_file():
                raise FileNotFoundError(
                    f"{did}: 이미지 파일을 찾지 못했습니다: {block.get('file')}"
                )
        ids = [block.get("block_id") for block in blocks]
        if not all(ids) or len(set(ids)) != len(ids):
            raise ValueError(f"{did}: 중간 블록 ID가 비어 있거나 중복됩니다.")
        document = {
            "format": "pdf_intermediate_v2",
            "document_id": did,
            "source_path": source.relative_to(root).as_posix(),
            "metadata": metadata,
            "page_note": "page/page_end는 PDF 물리 페이지; printed_page_*는 인쇄 쪽번호",
            "printed_pages": [
                {"page": key[0], "side": key[1], "printed_page": value}
                for key, value in printed.items()
            ],
            "heading_summary": heading_summary,
            "blocks": blocks,
            "review": result["review"],
            "limitations": [
                "검토 보류 후보, 표 연결과 이미지 경계는 원문 대조가 필요합니다.",
                "LLM 제목·도식 변환과 이미지 캡션 생성은 실행하지 않았습니다.",
            ],
        }
        json_path = destination / "parsed" / f"{did}.json"
        with json_path.open("x", encoding="utf-8") as f:
            json.dump(document, f, ensure_ascii=False, indent=2)
        row = {
            "document_id": did,
            "blocks": len(blocks),
            "images": sum(p.is_file() for p in image_dir.iterdir()),
            "review": len(result["review"]),
            "bookmark_review": len(heading_summary.get("bookmark_review", [])),
        }
        result_rows.append(row)
        print(
            did,
            "블록",
            row["blocks"],
            "이미지",
            row["images"],
            "검토",
            row["review"],
            "책갈피 검토",
            row["bookmark_review"],
            flush=True,
        )
    return result_rows


def main():
    parser = argparse.ArgumentParser(description="PDF 중간 결과를 별도 폴더에 저장")
    parser.add_argument("document_ids", nargs="+")
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    export_intermediate(args.project_root, args.output, args.document_ids)


if __name__ == "__main__":
    main()
