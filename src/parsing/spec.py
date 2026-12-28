"""파싱한 블록을 팀 공통 입출력 규격(JSON 한 개 = 원본 문서 한 건)으로 바꾸고 검사한다.

문서:  document_id · source_path · metadata · blocks
블록:  block_id · type(text/table/schedule/diagram/image/cover/toc) · content · position · attributes
  - blocks 순서 = 원본 읽기 순서: [cover] → [toc] → 본문
  - schedule: 색 막대가 있는 일정표 (content에 ■ 표시와 일정 막대 요약)
  - image:    content = 그림 파일명만 (예: F034_img001.png), position.image_path = 프로젝트 기준 경로
              (data/images/{document_id}/{파일명}). 팀 DATA_LAYOUT.md: RAG가 {image_directory}/{document_id}/{content}로 조합한다
  - diagram:  --diagrams로 만들면 content = 캡션 + ```mermaid flowchart TD``` (llm_diagrams). 연결 표가 아니면 table로 바뀐다
  - position:   section(절 제목 경로), page_start, page_end(모르면 null), image_path(그림 블록의 그림 경로)
  - attributes: 표의 칸 구조, 제목 단계 등.
                generated_image_caption은 뒤의 LLM 캡션 단계가 채우므로 파서는 넣지 않는다.
"""

import csv
import re
import unicodedata
from pathlib import Path

from .rendering import table_markdown
from .sections import parse_toc
from .tables import to_grid

BLOCK_TYPES = {"text", "table", "schedule", "diagram", "image", "cover", "toc"}
POSITION_KEYS = {"section", "page_start", "page_end", "image_path"}
# CSV 컬럼 → (규격 필드 이름, 자료형)
METADATA_FIELDS = {
    "공고 번호": ("notice_id", str),
    "공고 차수": ("notice_round", int),
    "사업명": ("project_name", str),
    "사업 금액": ("budget", int),
    "발주 기관": (
        "organization",
        list,
    ),  # 기관 이름 리스트. 중복 문서는 이름이 둘 (load_metadata)
    "공개 일자": ("published_date", str),
    "입찰 참여 시작일": ("bid_start_date", str),
    "입찰 참여 마감일": ("bid_end_date", str),
    "사업 요약": ("summary", str),
    "파일형식": ("file_format", str),
    "파일명": ("file_name", str),
}


# ─── 메타데이터 ───────────────────────────────────────────────────────────
def convert_value(value, typ):
    """CSV 글자를 규격 자료형으로 바꾼다. 빈칸은 None(JSON null), "130000000.0" 같은 정수는 int."""
    value = (value or "").strip()
    if not value:
        return None
    if typ is str:
        return value
    if typ is list:
        return [value]
    number = float(value)
    if not number.is_integer():
        raise ValueError(f"정수가 아닌 값: {value}")
    return int(number)


# 같은 파일(sha256 동일)이 발주 기관 이름만 달리해 두 번 실린 행. 빠지는 행 → 남기는 행.
# 공고 번호가 있는 행을 남기고, 빠지는 행의 발주 기관 이름은 남기는 행의 organization 리스트에 덧붙인다.
# 빠지는 번호(F015, F046)는 비워 둔다: 나머지 F 번호를 다시 매기지 않는다.
DUPLICATES = {"F015": "F053", "F046": "F021"}


def load_metadata(csv_path, duplicates=DUPLICATES):
    """data_list.csv를 읽어 {파일명: (document_id, metadata)}로 돌려준다.
    document_id는 행 번호(0부터)로 만든다: 34번 행 → F034.
    사업 금액 0원은 None(금액 모름)으로 바꾼다. 실제 금액이 아니라 기재되지 않은 값이고(F034 원본에는 예산이 있음),
    0으로 두면 "1억 원 이하" 같은 금액 필터에 잘못 걸린다. 실제 예산은 본문 블록에서 찾을 수 있다.
    organization은 기관 이름 리스트다. duplicates의 빠지는 행은 결과에 넣지 않고, 그 발주 기관을
    남기는 행 리스트 뒤에 덧붙인다: ["기관A", "기관B"]. "기관A, 기관B" 한 문자열로 이으면 Chroma에서
    organization $contains "기관B"로 거를 수 없다 (리스트 원소가 정확히 같아야 걸린다)."""
    by_id = {}
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            meta = {
                name: convert_value(row[col], typ)
                for col, (name, typ) in METADATA_FIELDS.items()
            }
            meta["budget"] = meta["budget"] or None
            by_id[f"F{i:03d}"] = meta
    for drop, keep in duplicates.items():
        if drop not in by_id or keep not in by_id:
            continue
        names = (by_id[keep]["organization"] or []) + (
            by_id.pop(drop)["organization"] or []
        )
        by_id[keep]["organization"] = list(dict.fromkeys(names)) or None
    return {
        unicodedata.normalize("NFC", m["file_name"]): (did, m)
        for did, m in by_id.items()
    }


# ─── 블록 → 규격 ──────────────────────────────────────────────────────────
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


def block_content(b):
    """블록의 content. 표는 마크다운, 도식은 줄마다 글자, 그림은 빈 문자열."""
    if b["type"] == "text":
        return b["text"]
    if b["type"] == "image":
        return ""
    if b["kind"] == "diagram":
        rows = [
            " | ".join(dict.fromkeys(t for t in row if t))
            for row in to_grid(b, repeat=False)
        ]
        body = "\n".join(r for r in rows if r)
    else:
        body = table_markdown(b)
        if b["kind"] == "schedule":
            body += "\n\n일정 막대 요약:\n" + "\n".join(
                "- " + s for s in b["bars"]["summary"]
            )
    return ((b.get("caption") or "") + "\n" + body).strip()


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
        else block_content(b)
        for b in group
    )
    return {
        "block_id": block_id,
        "type": kind,
        "content": text.strip(),
        "position": {"section": None, **page_range(group)},
        "attributes": {"merged_blocks": len(group), **attributes},
    }


def to_spec(blocks, document_id, source_path, metadata, image_dir=None):
    """공통 정리(common_rules.finalize)를 마친 블록 목록을 규격 문서로 바꾼다.
    image_dir: 그림 폴더의 프로젝트 기준 상대 경로 (예: data/images/F034). 그림 블록의 content에는 파일명만,
               position.image_path에는 "{image_dir}/{파일명}"을 쓴다."""
    parts = {p: [b for b in blocks if b["part"] == p] for p in ("cover", "toc", "body")}
    # 원본 표 번호 → 그 표가 들어간 block_id (표 안의 표가 부모를 가리키는 데 쓴다)
    table_block = {}
    ids = [f"{document_id}-b{i:04d}" for i in range(1, len(parts["body"]) + 1)]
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
    if parts["cover"]:
        out.append(merged_block(f"{document_id}-cover", "cover", parts["cover"], {}))
    if parts["toc"]:
        entries = [
            {k: e[k] for k in ("title", "level", "page")} for e in parse_toc(blocks)
        ]
        out.append(
            merged_block(
                f"{document_id}-toc", "toc", parts["toc"], {"entries": entries}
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
        content = block_content(b)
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
                "attributes": block_attributes(b, table_block),
            }
        )
    return {
        "document_id": document_id,
        "source_path": source_path,
        "metadata": metadata,
        "blocks": out,
    }


# ─── 검사 ────────────────────────────────────────────────────────────────
def validate(doc, root=None):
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
    return errors
