"""olefile의 DocInfo에 등록된 이미지 데이터를 파일로 저장한다."""

import zlib
from pathlib import Path


def save_images(f, bins, compressed, image_dir, prefix):
    """[그림 따로 빼기] 문서에 든 그림 파일을 image_dir에 저장한다.
    그림 속 글자는 읽지 않는다 (OCR은 이번 범위 밖). 본문에는 [그림: 파일명] 자리 표시만 남긴다.
    스캔한 첨부 서류도 그림으로 들어 있으므로 여기서 함께 빠진다.
    DocInfo에 등록된 그림(bins)만 저장한다. BinData 저장소를 통째로 꺼내지 않는 이유: 편집하다 남은,
    어디에도 등록되지 않은 사본이 있을 수 있다 (KOICA 문서: 저장소 85개 중 등록 13개, 같은 그림 4장이 19번씩).
    등록된 그림끼리 내용이 같은 경우는 common_rules.dedup_images가 지운다."""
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
