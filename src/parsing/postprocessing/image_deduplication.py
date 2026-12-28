"""중복 이미지 파일을 정리하고 블록의 이미지 참조를 갱신한다."""

from pathlib import Path

from ..block_text_conversion import IMG_MARK


def deduplicate_images(blocks, image_dir):
    """중복 이미지 파일을 삭제하고 블록의 참조를 제자리에서 갱신한다.

    읽기 순서의 첫 파일을 남기며 처리 건수와 파일명 대응을 반환한다."""
    import hashlib

    if image_dir is None:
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
    if not remap:
        return {"duplicate_images": 0, "duplicate_image_map": {}}

    def fix(t):
        if not t:
            return t
        return IMG_MARK.sub(
            lambda m: (
                f"[그림: {remap.get(mark_name(m.group(0)), mark_name(m.group(0)))}]"
            ),
            t,
        )

    for b in blocks:
        if b["type"] == "image" and b.get("file") in remap:
            old = b["file"]
            b["file"] = remap[old]
            if b.get("name") == old:
                b["name"] = remap[old]
            b["duplicate_of"] = old  # 원래 가리키던 파일 (지워짐)
        elif b["type"] == "text":
            b["text"] = fix(b["text"])
        elif b["type"] == "table":
            for c in b.get("cells", []):
                c["text"] = fix(c.get("text"))
            b["caption"] = fix(b.get("caption"))
    for name in remap:
        (image_dir / name).unlink()
    return {"duplicate_images": len(remap), "duplicate_image_map": remap}
