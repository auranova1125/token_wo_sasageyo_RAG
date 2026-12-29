"""추출 블록을 공통 문서 형식으로 구성하고 위반 항목을 수집한다."""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, get_args

from src.common.schemas import BlockType, DocumentMetadata, ParsedDocument, PositionInfo

from .block_text_conversion import convert_block_text
from .document_input import METADATA_FIELDS
from .postprocessing.document_structure import parse_toc
from .postprocessing.pdf.page_numbers import printed_page_range
from .schemas import ExtractedBlock

BLOCK_TYPES = set(get_args(BlockType))


POSITION_KEYS = set(PositionInfo.__annotations__)


def page_range(blocks):
    """블록들의 쪽 범위. 여러 쪽에 걸친 블록은 page_end도 갖고 있다."""
    pages = [
        int(b[k])
        for b in blocks
        for k in ("page", "page_end")
        if b.get(k) not in (None, "")
    ]
    return {
        "page_start": min(pages) if pages else None,
        "page_end": max(pages) if pages else None,
    }


def block_attributes(b, table_block):
    """블록의 attributes. 값이 없는 항목은 넣지 않는다. 그림 경로는 attributes가 아니라 content·position에 둔다."""
    if b["type"] == "text":
        a = {
            "heading_level": b.get("heading_level"),
            "heading_from": b.get("heading_from"),
            "from_layout_table": b.get("from_table"),
        }
    elif b["type"] == "image":
        a = {}
    else:
        a = {
            "kind": b["kind"],
            "pdf_diagram_source": "line_detection"
            if b.get("_pdf_diagram_markdown")
            else None,
            "table_id": b["id"],
            "rows": b["rows"],
            "cols": b["cols"],
            "cells": b["cells"],
            "caption": b.get("caption"),
            "parent_block_id": table_block.get(b.get("parent")),
            "has_children": b.get("has_children"),
            "bars": b.get("bars"),
        }
    return {k: v for k, v in a.items() if v not in (None, "", [], {}, False)}


def merged_block(block_id, kind, group, attributes):
    """표지·목차는 여러 블록을 한 블록으로 합친다. 그림은 [그림: 이름] 표시로 남긴다."""
    text = "\n".join(
        f"[그림: {b.get('file') or b.get('name')}]"
        if b["type"] == "image"
        else convert_block_text(b)
        for b in group
    )
    return {
        "block_id": block_id,
        "type": kind,
        "content": text.strip(),
        "position": {"section": None, **page_range(group)},
        "attributes": {"merged_blocks": len(group), **attributes},
    }


def build_document(
    blocks: list[ExtractedBlock],
    document_id: str,
    source_path: str,
    metadata: DocumentMetadata,
    image_dir: str | None = None,
    *,
    printed_pages: Mapping[tuple[int, str], int | None] | None = None,
) -> ParsedDocument:
    """후처리로 part·block_id를 부여한 블록 목록을 공통 문서 규격으로 바꾼다.
    PDF의 position은 파일 페이지를, attributes.printed_page_range는 인쇄 번호를 담는다.
    image_dir: 그림 폴더의 프로젝트 기준 상대 경로 (예: data/images/F034). 그림 블록의 content에는 파일명만,
               position.image_path에는 "{image_dir}/{파일명}"을 쓴다."""
    parts = {p: [b for b in blocks if b["part"] == p] for p in ("cover", "toc", "body")}
    # 원본 표 번호 → 그 표가 들어간 block_id (표 안의 표가 부모를 가리키는 데 쓴다)
    table_block = {}
    ids = [b["block_id"] for b in parts["body"]]
    for bid, group in [
        (f"{document_id}-cover", parts["cover"]),
        (f"{document_id}-toc", parts["toc"]),
        *((i, [b]) for i, b in zip(ids, parts["body"])),
    ]:
        for b in group:
            tid = b["id"] if b["type"] == "table" else b.get("from_table")
            if tid:
                table_block[tid] = bid

    out = []
    printed_range = (
        printed_page_range(printed_pages) if printed_pages is not None else None
    )

    def printed_attributes(group):
        if printed_range is None:
            return {}
        return {"printed_page_range": printed_range(group)}

    if parts["cover"]:
        out.append(
            merged_block(
                f"{document_id}-cover",
                "cover",
                parts["cover"],
                printed_attributes(parts["cover"]),
            )
        )
    if parts["toc"]:
        entries = [
            {k: e[k] for k in ("title", "level", "page")} for e in parse_toc(blocks)
        ]
        out.append(
            merged_block(
                f"{document_id}-toc",
                "toc",
                parts["toc"],
                {"entries": entries, **printed_attributes(parts["toc"])},
            )
        )
    for bid, b in zip(ids, parts["body"]):
        kind = b["type"]
        if kind == "table" and b["kind"] in ("diagram", "schedule"):
            kind = b["kind"]
        position = {
            "section": " > ".join(b.get("heading_path") or []) or None,
            **page_range([b]),
        }
        content = convert_block_text(b)
        if kind == "image":
            position["image_path"] = (
                f"{image_dir}/{b['file']}" if image_dir and b.get("file") else None
            )
            content = b.get("file") or ""
        out.append(
            {
                "block_id": bid,
                "type": kind,
                "content": content,
                "position": position,
                "attributes": {
                    **block_attributes(b, table_block),
                    **printed_attributes([b]),
                },
            }
        )
    return {
        "document_id": document_id,
        "source_path": source_path,
        "metadata": metadata,
        "blocks": out,
    }


def collect_document_errors(
    doc: Mapping[str, Any],
    root: str | Path | None = None,
    *,
    image_directory: Path | None = None,
) -> list[str]:
    """규격 위반 목록을 돌려준다 (없으면 빈 목록). root를 주면 원본·그림 파일이 실제로 있는지도 본다."""
    errors = []
    if set(doc) != {"document_id", "source_path", "metadata", "blocks"}:
        return [f"문서 필드가 다름: {sorted(doc)}"]
    if not re.fullmatch(r"F[0-9]{3}", doc["document_id"]):
        errors.append(f"document_id 형식이 F000이 아님: {doc['document_id']}")
    if Path(doc["source_path"]).is_absolute() or "\\" in doc["source_path"]:
        errors.append("source_path가 / 구분 상대 경로가 아님")
    if root and not (Path(root) / doc["source_path"]).is_file():
        errors.append("원본 파일이 없음")
    types = dict(METADATA_FIELDS.values())
    if set(doc["metadata"]) != set(types):
        errors.append(
            f"metadata 필드가 다름: {sorted(set(doc['metadata']) ^ set(types))}"
        )
    for k, v in doc["metadata"].items():
        if v is not None and k in types and type(v) is not types[k]:
            errors.append(f"metadata.{k} 자료형이 {types[k].__name__}가 아님")
        elif (
            types.get(k) is list
            and v is not None
            and (not v or not all(isinstance(x, str) and x for x in v))
        ):
            errors.append(f"metadata.{k}가 빈 리스트이거나 글자가 아닌 원소가 있음")

    blocks = doc["blocks"]
    if not blocks:
        errors.append("blocks가 비어 있음")
    ids = {b["block_id"] for b in blocks}
    if len(ids) != len(blocks):
        errors.append("block_id 중복")
    for b in blocks:
        bid, pos, attrs = (
            b["block_id"],
            b.get("position") or {},
            b.get("attributes") or {},
        )
        if set(b) - {"block_id", "type", "content", "position", "attributes"}:
            errors.append(f"{bid} 규격에 없는 필드")
        if b["type"] not in BLOCK_TYPES:
            errors.append(f"{bid} type '{b['type']}'")
        if not isinstance(b.get("content"), str):
            errors.append(f"{bid} content가 문자열이 아님")
        if set(pos) - POSITION_KEYS:
            errors.append(f"{bid} position에 다른 키")
        start, end = pos.get("page_start"), pos.get("page_end")
        if (start is None) != (end is None) or (
            start is not None and not 1 <= start <= end
        ):
            errors.append(f"{bid} 쪽 범위 {start}~{end}")
        if attrs.get("parent_block_id", bid) not in ids:
            errors.append(f"{bid} 부모 표가 없음")
        if b["type"] == "image":
            path = pos.get("image_path")
            if not path or not b["content"] or path.rsplit("/", 1)[-1] != b["content"]:
                errors.append(
                    f"{bid} 그림 경로가 없거나 content가 position.image_path의 파일명과 다름"
                )
            elif "/" in b["content"] or "\\" in b["content"]:
                errors.append(
                    f"{bid} 그림 content가 파일명이 아님 (경로는 position.image_path에)"
                )
            elif Path(path).is_absolute() or "\\" in path:
                errors.append(f"{bid} 그림 경로가 / 구분 상대 경로가 아님")
            elif root and not (Path(root) / path).is_file():
                errors.append(f"{bid} 그림 파일이 없음")
    kinds = [b["type"] for b in blocks]
    front = [k for k in ("cover", "toc") if k in kinds]
    if kinds[: len(front)] != front or any(kinds.count(k) > 1 for k in front):
        errors.append("cover·toc가 맨 앞에 한 번씩이 아님")
    if image_directory is not None:
        for block in blocks:
            if (
                block["type"] == "image"
                and not (image_directory / block["content"]).is_file()
            ):
                errors.append(f"{block['block_id']} 추출 이미지 파일이 없습니다.")
    return errors
