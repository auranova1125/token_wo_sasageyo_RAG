"""중복 이미지 파일을 정리하고 블록의 이미지 참조를 갱신한다."""

import hashlib
from pathlib import Path

from src.common.logging_utils import log_event

from ..block_text_conversion import IMG_MARK
from ..images_to_png import convert_images


def prepare_images(blocks, image_dir, document_id):
    """중복 제거와 PNG 변환 후 추출 블록의 이미지 참조를 확정한다.

    읽기 순서의 첫 파일을 남기며 처리 건수와 파일명 대응을 반환한다."""
    if image_dir is None or not Path(image_dir).is_dir():
        return {"duplicate_images": 0, "duplicate_image_map": {}}
    image_dir = Path(image_dir)

    def mark_name(mark):  # "[그림: a.png]" → "a.png"
        return mark[len("[그림:") : -1].strip()

    def texts_of(b):  # 그림 표시가 들어갈 수 있는 글자들
        if b["type"] == "text":
            return [b.get("text")]
        if b["type"] == "table":
            return [c.get("text") for c in b.get("cells", [])] + [b.get("caption")]
        return []

    order = []  # 읽는 순서대로, 이 문서가 가리키는 그림 파일 이름

    def note(name):
        if name and name not in order and (image_dir / name).is_file():
            order.append(name)

    for b in blocks:
        if b["type"] == "image":
            note(b.get("file"))
        for t in texts_of(b):
            for m in IMG_MARK.findall(t or ""):
                note(mark_name(m))

    first, remap = {}, {}
    for name in order:
        h = hashlib.md5((image_dir / name).read_bytes()).hexdigest()
        if h in first:
            remap[name] = first[h]
        else:
            first[h] = name
    body_images = {
        remap.get(b["file"], b["file"])
        for b in blocks
        if b["type"] == "image" and b["part"] == "body" and b.get("file")
    }
    converted = convert_images(image_dir, body_images, document_id, duplicates=remap)
    for name, original in remap.items():
        (image_dir / name).unlink()
        log_event(
            __name__,
            "parsing_image_duplicate",
            document_id=document_id,
            source_file=name,
            filename=converted.get(original, original),
        )
    filenames = {old: converted.get(name, name) for old, name in remap.items()}
    filenames.update(converted)
    if not filenames:
        return {"duplicate_images": 0, "duplicate_image_map": {}}

    def fix(t):
        if not t:
            return t
        return IMG_MARK.sub(
            lambda m: (
                f"[그림: {filenames.get(mark_name(m.group(0)), mark_name(m.group(0)))}]"
            ),
            t,
        )

    for b in blocks:
        if b["type"] == "image" and b.get("file") in filenames:
            old = b["file"]
            b["file"] = filenames[old]
            if b.get("name") == old:
                b["name"] = filenames[old]
            if old in remap:
                b["duplicate_of"] = old
        elif b["type"] == "text":
            b["text"] = fix(b["text"])
        elif b["type"] == "table":
            for c in b.get("cells", []):
                c["text"] = fix(c.get("text"))
            b["caption"] = fix(b.get("caption"))
    return {"duplicate_images": len(remap), "duplicate_image_map": remap}
