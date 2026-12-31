"""본문 이미지 블록에 검색용 캡션을 생성한다."""

import hashlib
import io
import logging
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path

from PIL import Image
from pydantic import BaseModel

from src.common.logging_utils import log_event

from ..model_requests import MODEL, request_structured_response

TASK = "image_captions"  # 저장 폴더 이름. 바꾸면 이미 받은 답을 못 찾아 전체를 다시 부른다.
SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
WORKERS = 8  # 한꺼번에 보내는 그림 수

INSTRUCTIONS = """
너는 공공 제안요청서(RFP)에 들어 있는 그림을 보고 검색용 캡션을 쓴다.
사용자가 질문했을 때 이 캡션이 검색되어 알맞은 그림을 찾게 하는 것이 목적이다.

[캡션을 쓰지 않는 그림]
아래 중 하나에 해당하면 빈 문자열("")만 답한다.
- 전체가 흰색, 회색, 검은색 같은 한 가지 색이다.
- 빈 바탕에 점이나 짧은 선만 있다.
- 기관이나 회사의 로고만 있다.
글자, 사진, 지도, 표, 도형이 더 있으면 그림이 작거나 흐려도 캡션을 쓴다.

[쓰는 순서]
1. 첫 문장: 무엇을 나타낸 어떤 종류의 그림인지 쓴다. (예: 구성도, 흐름도, 화면 캡처, 지도, 사진, 서식)
2. 다음 문장: 그림의 핵심 내용을 쓴다. 구성 요소의 이름과, 그것들이 서로 어떻게 이어지는지를 쓴다.

[할 것]
- 한국어 문장으로 3~4문장을 쓴다. 단순한 사진처럼 내용이 적은 그림은 1문장만 쓴다.
- 이미지가 1000픽셀보다 작다면 1~2문장만 쓴다.
- 시스템, 장비, 기관, 기능의 이름은 그림에 적힌 그대로 쓴다.

[하지 말 것]
- 그림에 없는 내용을 짐작해서 쓰지 않는다. 읽을 수 없는 글자는 쓰지 않는다.
- 그림이 작거나 희미하다면 제목만 적는다. 읽을 수 없는 작은 글자는 쓰지 않는다.
- 색, 위치, 글꼴 같은 겉모양은 설명하지 않는다.
- 그림 속 글자를 전부 나열하지 않는다.
- 사람 이름과 서명은 쓰지 않는다.
"""


class Caption(BaseModel):
    """LLM 답: 캡션 (쓰지 않을 그림이면 빈 문자열)."""

    generated_image_caption: str


def image_png(path):
    """그림 파일을 LLM에 보낼 PNG로 바꾼다. 크기는 그대로 두고, 투명한 곳은 흰색으로 채운다. 원본은 고치지 않는다.
    출력: PNG bytes"""
    with Image.open(path) as im:
        if getattr(im, "is_animated", False):
            raise ValueError(f"움직이는 이미지는 지원하지 않습니다: {path.name}")
        if im.has_transparency_data:
            im = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def caption_image(path, block_id, force=False, model=MODEL, cache=None):
    """그림 파일 하나의 캡션을 만든다.
    입력: path 그림 파일, block_id 저장 파일 이름, force True면 저장한 답을 무시하고 다시 부름
    출력: str (점·빈 여백·로고면 빈 문자열)"""
    path = Path(path)
    if path.suffix.lower() not in SUFFIXES:
        raise ValueError(f"LLM에 보낼 수 없는 그림 형식: {path.name}")
    # 같은 block_id라도 그림이 바뀌면(조각 합치기 등) 다시 부르도록 파일 내용을 열쇠에 넣는다
    mark = "[그림]" + hashlib.sha256(path.read_bytes()).hexdigest()
    saved = request_structured_response(
        TASK,
        block_id,
        INSTRUCTIONS,
        "",
        Caption,
        force,
        model=model,
        **({"cache": cache} if cache is not None else {}),
        image=lambda: image_png(path),
        key_text=mark,
    )
    caption = saved["answer"]["generated_image_caption"]
    if caption and not caption.strip():
        raise ValueError(f"{block_id}: 공백만 있는 캡션입니다.")
    return caption.strip()


def apply_captions(doc, image_dir: Path, *, force=False, model=MODEL, cache=None):
    """임시 폴더의 이미지를 읽고 모든 요청이 성공하면 캡션을 문서에 반영한다."""
    images = [b for b in doc["blocks"] if b["type"] == "image"]
    if not images:
        return doc

    def generate(block):
        details = {
            "document_id": doc["document_id"],
            "block_id": block["block_id"],
            "filename": block["content"],
        }
        try:
            caption = caption_image(
                image_dir / block["content"], block["block_id"], force, model, cache
            )
        except Exception as error:
            log_event(
                __name__,
                "parsing_image_caption_failed",
                level=logging.ERROR,
                reason=str(error),
                **details,
            )
            raise
        log_event(
            __name__,
            "parsing_image_caption_completed",
            result="caption" if caption else "empty",
            **details,
        )
        return caption

    # 각 작업에 실행 ID와 토큰 집계 문맥을 전달한다.
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(copy_context().run, generate, block) for block in images]
        captions = [future.result() for future in futures]
    for block, caption in zip(images, captions, strict=True):
        block["attributes"]["generated_image_caption"] = caption
    return doc
