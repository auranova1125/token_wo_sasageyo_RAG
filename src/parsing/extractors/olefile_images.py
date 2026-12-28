"""olefile의 DocInfo에 등록된 이미지 데이터를 파일로 저장한다."""

import zlib
from pathlib import Path


def save_images(f, bins, compressed, image_dir, prefix):
    """등록된 이미지 데이터를 image_dir에 저장하고 등록 번호별 파일명을 반환한다."""
    if image_dir is None:
        return {}
    image_dir = Path(image_dir)
    image_dir.mkdir(parents=True, exist_ok=True)
    saved = {}
    for bid, b in bins.items():
        if not f.exists(f"BinData/{b['name']}"):
            continue
        raw = f.openstream(f"BinData/{b['name']}").read()
        if b["compress"] == 1 or (b["compress"] == 0 and compressed):
            try:
                raw = zlib.decompress(raw, -15)
            except zlib.error:
                pass
        out = image_dir / f"{prefix}_{b['name']}"
        out.write_bytes(raw)
        saved[bid] = out.name
    return saved
