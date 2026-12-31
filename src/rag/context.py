import base64
import json
import logging
from collections.abc import Mapping
from io import BytesIO
from pathlib import Path

import pandas as pd
from langchain_core.messages.content import ImageContentBlock
from PIL import Image

from src.common.logging_utils import log_event
from src.common.schemas import PositionInfo

from .config import ContextConfig
from .schemas import RagContext, SourceReference


def format_source_pages(
    position: PositionInfo, printed: PositionInfo | None = None
) -> str:
    """확인된 인쇄 쪽수와 파일 페이지를 구분해 표시한다."""
    parts = []
    for pages, label, unit in ((printed, "인쇄", "쪽"), (position, "파일", "페이지")):
        if not pages:
            continue
        start, end = pages.get("page_start"), pages.get("page_end")
        if start is None and end is None:
            continue
        if start is None:
            value = f"끝 {end}"
        elif end is not None and end != start:
            value = f"{start}~{end}"
        else:
            value = str(start)
        parts.append(f"{label} {value}{unit}")
    return " · ".join(parts)


def model_attributes(block_type: str, content: str, attributes: dict) -> dict:
    """일반 표에서 병합 위치와 본문에 없는 셀 내용만 별도로 전달한다."""
    cells = attributes.get("cells")
    if block_type != "table" or not isinstance(cells, list):
        return attributes

    result = {key: value for key, value in attributes.items() if key != "cells"}
    details = []
    for cell in cells:
        if not isinstance(cell, dict):
            details.append(cell)
            continue
        merged = cell.get("rowspan", 1) != 1 or cell.get("colspan", 1) != 1
        extra = {
            key: value
            for key, value in cell.items()
            if key
            not in {"row", "col", "rowspan", "colspan", "bg", "borders", "_sources"}
            and (key not in {"text", "content"} or (value and value not in content))
        }
        if merged or extra:
            position = {
                key: cell[key]
                for key in ("row", "col", "rowspan", "colspan")
                if key in cell
            }
            details.append({**position, **extra})
    if details:
        result["cells"] = details
    return result


def read_image(image_path: Path, *, project_root: Path) -> ImageContentBlock:
    """로컬 이미지의 실제 형식과 읽기 가능 여부를 확인하고 원본 바이트를 인코딩한다."""
    if image_path.is_absolute():
        raise ValueError("이미지 경로는 프로젝트 기준 상대 경로여야 합니다.")
    root = project_root.resolve()
    path = (root / image_path).resolve()
    if not path.is_relative_to(root):
        raise ValueError("이미지 경로가 프로젝트 루트 밖을 가리킵니다.")

    data = path.read_bytes()
    with Image.open(BytesIO(data)) as image:
        if image.format not in {"PNG", "JPEG", "WEBP", "GIF"}:
            raise ValueError(f"지원하지 않는 이미지 형식입니다: {image.format}")
        if getattr(image, "is_animated", False):
            raise ValueError("움직이는 이미지는 지원하지 않습니다.")
        mime_type = Image.MIME[image.format]
        image.load()

    return {
        "type": "image",
        "base64": base64.b64encode(data).decode("ascii"),
        "mime_type": mime_type,
    }


def document_rows(chunks: pd.DataFrame, config: ContextConfig) -> list[pd.Series]:
    """모델에 전달할 메타데이터가 있는 문서의 첫 행을 검색 순서대로 반환한다."""
    if chunks.empty:
        return []
    return [
        row
        for _, row in chunks.drop_duplicates("document_id").iterrows()
        if any(
            row["metadata"].get(field) is not None for field in config.metadata_fields
        )
    ]


def build_context(
    chunks: pd.DataFrame,
    config: ContextConfig,
    *,
    project_root: Path,
    document_citations: Mapping[str, str] | None = None,
    chunk_citations: Mapping[str, str] | None = None,
) -> RagContext:
    """텍스트·이미지·출처를 구성한다. 단일 검색은 문서 등장 순서와 청크 순위를 쓴다.

    문서와 청크의 ID를 따로 지정한다. 누락된 이미지는 안내를 남기고 다른 근거를 처리한다.
    """
    context = RagContext(content=[], sources=[])
    if chunks.empty:
        log_event(__name__, "context_built", source_count=0, image_count=0)
        return context

    documents = document_rows(chunks, config)
    if document_citations is None:
        document_citations = {
            row["document_id"]: f"D{index}" for index, row in enumerate(documents, 1)
        }
    if chunk_citations is None:
        chunk_citations = {
            row.chunk_id: f"C{row.rank}" for row in chunks.itertuples(index=False)
        }

    for chunk in documents:
        if chunk["document_id"] not in document_citations:
            continue
        metadata = {
            field: chunk["metadata"][field]
            for field in config.metadata_fields
            if chunk["metadata"].get(field) is not None
        }
        source: SourceReference = {
            "citation_id": document_citations[chunk["document_id"]],
            "evidence_type": "metadata",
            "document_id": chunk["document_id"],
            "file_name": chunk["metadata"].get("file_name"),
            "source_path": chunk["source_path"],
        }
        reference = {key: value for key, value in source.items() if value is not None}
        context.content.append(
            {
                "type": "text",
                "text": (
                    f"[{source['citation_id']}] 문서 메타데이터\n"
                    f"출처: {json.dumps(reference, ensure_ascii=False)}\n"
                    f"{json.dumps(metadata, ensure_ascii=False, indent=2)}"
                ),
            }
        )
        context.sources.append(source)

    # 검색 순서를 유지한다. 표·일정표·도식은 content 전체를 그대로 전달한다.
    for _, chunk in chunks.iterrows():
        if chunk["chunk_id"] not in chunk_citations:
            continue
        is_image = chunk["type"] == "image"
        if is_image:
            image_path = (
                config.image_directory / chunk["document_id"] / chunk["content"]
            )
            try:
                image = read_image(image_path, project_root=project_root)
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                log_event(
                    __name__,
                    "context_image_failed",
                    level=logging.ERROR,
                    context=chunk,
                    image_path=image_path.as_posix(),
                    reason=f"{type(error).__name__}: {error}",
                )
                context.content.append(
                    {
                        "type": "text",
                        "text": (
                            "자료 누락 안내(답변 근거 아님): "
                            f"문서 {chunk['document_id']}, 블록 {chunk['block_id']}의 "
                            "원본 이미지를 전달하지 못했습니다. "
                            "이 이미지의 내용은 확인하지 못했습니다."
                        ),
                    }
                )
                continue
        elif not chunk["content"].strip():
            log_event(
                __name__,
                "context_chunk_skipped",
                level=logging.WARNING,
                context=chunk,
                reason="empty_content",
            )
            continue

        source = {
            "citation_id": chunk_citations[chunk["chunk_id"]],
            "evidence_type": "image" if is_image else "content",
            "document_id": chunk["document_id"],
            "file_name": chunk["metadata"].get("file_name"),
            "source_path": chunk["source_path"],
            "chunk_id": chunk["chunk_id"],
            "block_id": chunk["block_id"],
        }
        position = {
            key: value for key, value in chunk["position"].items() if value is not None
        }
        if position:
            source["position"] = position
        if is_image:
            source["image_path"] = image_path.as_posix()

        # 모델에는 인용에 필요한 위치만 제공하고 이미지 경로는 sources·로그에 보관한다.
        reference = {
            key: value
            for key, value in source.items()
            if value is not None and key != "image_path"
        }
        if "position" in reference:
            reference["position"] = {
                key: value for key, value in position.items() if key != "image_path"
            }
            if not reference["position"]:
                del reference["position"]
        text = (
            f"[{source['citation_id']}] {'원본 이미지' if is_image else '청크 원문'}\n"
            f"출처: {json.dumps(reference, ensure_ascii=False)}\n"
            f"블록 타입: {chunk['type']}\n"
        )
        attributes = model_attributes(
            chunk["type"], chunk["content"], chunk["attributes"]
        )
        source["block_type"] = chunk["type"]
        printed = attributes.get("printed_page_range")
        if isinstance(printed, dict) and printed.get("page_start") is not None:
            source["printed_page_range"] = printed
        if attributes:
            label = "부가 정보(생성 캡션은 보조 설명)" if is_image else "부가 정보"
            text += f"{label}: {json.dumps(attributes, ensure_ascii=False)}\n"
        if is_image:
            caption = chunk["attributes"].get("generated_image_caption")
            if not isinstance(caption, str) or not caption.strip():
                log_event(
                    __name__,
                    "context_image_caption_missing",
                    level=logging.WARNING,
                    context=chunk,
                )
        else:
            text += f"내용:\n{chunk['content']}"

        context.content.append({"type": "text", "text": text})
        if is_image:
            context.content.append(image)
        context.sources.append(source)

    # 실제 텍스트와 이미지 참조를 추적하되 Base64 이미지 자체는 로그에 복사하지 않는다.
    image_paths = [
        source["image_path"]
        for source in context.sources
        if source["evidence_type"] == "image"
    ]
    log_event(
        __name__,
        "context_built",
        source_count=len(context.sources),
        image_count=len(image_paths),
        text_blocks=[block for block in context.content if block["type"] == "text"],
        image_paths=image_paths,
        sources=context.sources,
    )
    return context
