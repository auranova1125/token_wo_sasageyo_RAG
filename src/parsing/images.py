"""중복 이미지 파일을 정리하고 블록의 이미지 참조를 갱신한다."""

import re
from pathlib import Path

IMG_MARK = re.compile(r"\[그림:[^\]]*\]")


def dedup_images(blocks, image_dir):
    """한 문서 안에서 내용(바이트)이 똑같은 그림 파일을 하나만 남긴다.

    hwp에는 서로 다른 그림으로 등록됐지만 내용은 같은 그림이 있다 (94개 중 5개 문서, 같은 그림 2~4번).
    - 읽는 순서로 처음 나온 파일을 남기고, 뒤의 같은 파일은 지운다.
    - 그림 블록과 표 칸·글 속의 [그림: 파일명] 표시는 남긴 파일 이름으로 바꾼다.
      같은 그림이 문서 여러 곳에 나오면 블록은 그대로 두어 위치 정보는 지킨다 (파일만 하나).
    - image_dir에는 다른 문서의 그림도 있을 수 있어(olefile), 이 문서 블록이 가리키는 파일만 본다.
    참고: 등록되지 않은 채 hwp 안에 남은 그림 사본(예: KOICA 문서의 같은 그림 19번)은 여기까지 오지 않는다.
    olefile은 DocInfo에 등록된 그림만 저장하고(olefile_extract.save_images), kordoc도 등록된 그림만 꺼낸다.
    돌려주는 값: {"duplicate_images": 지운 파일 수, "duplicate_image_map": {지운 이름: 남긴 이름}}"""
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
