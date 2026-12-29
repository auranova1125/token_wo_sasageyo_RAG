"""사람이 확인한 PDF 이미지 배치 제외 목록.

문서 ID와 원본 PDF 지문, 페이지·배치 번호·xref·bbox·이미지 지문이 모두
일치할 때만 제외한다. xref만으로 문서 전체를 제외하지 않는다.
F007의 부분 겹침과 F012/F039의 점 배치만 기록한다.
"""

import hashlib
import warnings
from pathlib import Path

# PDF가 갱신되면 지문이 달라져 기존 목록은 적용되지 않는다.
EXCLUSIONS = {
    "F007": {
        "pdf_sha256": "65c9785a157c8f554795a39912bac9b7e32d3431810d560ca0847d4ccdecc2ea",
        "objects": {
            420: {
                "image_sha256": "2871e8682de9887630d75d73207df3237a25796a304512f20eeeba58f06393c3"
            }
        },
        "placements": [
            {
                "page": 147,
                "placement": 2,
                "xref": 420,
                "bbox": [460.78, 106.34, 475.9, 117.5],
                "reason": "텍스트 일부 겹침 · 크기 다른 마스크 포함",
            },
            {
                "page": 147,
                "placement": 3,
                "xref": 420,
                "bbox": [401.86, 178.1, 416.74, 189.26],
                "reason": "텍스트 일부 겹침 · 크기 다른 마스크 포함",
            },
        ],
    },
    "F012": {
        "pdf_sha256": "cd81e943ce28db811cbad55454b5fd406b27d0660dbb2bcfe521cc05fc7b7576",
        "objects": {
            1068: {
                "image_sha256": "d557352b5e7ccf9698055cec586eb1b403458a20abb4e47a69853ace0c59d921"
            },
            1087: {
                "image_sha256": "bf43b58426a2d82cb4933ab0200e8097c1c5d6711404ed4476d8a9eec86853e5"
            },
            1106: {
                "image_sha256": "6ab20265d73c59de3d4601438fd854b25dcf2d8ecf89cc72212c255194d15867"
            },
            1155: {
                "image_sha256": "caa0042d330c519c2f47546fe83bf1c1539e93ae9661e7e8c734e2da8c58daa1"
            },
            1354: {
                "image_sha256": "249aa4d787a695d1439ba2dff9404e6d3db30c0b7f24ae56f80a94dde0c16f53"
            },
            1413: {
                "image_sha256": "9202cd8598998999c431db728f4a8447c335bc74e52d96a1cf804606aa0e1750"
            },
            1417: {
                "image_sha256": "69c35d1277839bebfa571558f6b8d057016f85f4b2919dc4879c60d55f6d2d12"
            },
        },
        "placements": [
            {
                "page": 109,
                "placement": 1,
                "xref": 1068,
                "bbox": [392.909, 169.375, 409.94, 188.434],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
            {
                "page": 109,
                "placement": 2,
                "xref": 1087,
                "bbox": [412.098, 192.39, 425.051, 207.613],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
            {
                "page": 109,
                "placement": 3,
                "xref": 1106,
                "bbox": [165.391, 245.132, 179.543, 260.355],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 109,
                "placement": 4,
                "xref": 1155,
                "bbox": [177.624, 347.26, 189.258, 359.966],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 109,
                "placement": 5,
                "xref": 1106,
                "bbox": [165.391, 424.935, 179.543, 440.158],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 109,
                "placement": 6,
                "xref": 1155,
                "bbox": [177.624, 518.912, 189.258, 531.618],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 109,
                "placement": 7,
                "xref": 1106,
                "bbox": [190.577, 596.588, 204.729, 611.811],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 109,
                "placement": 8,
                "xref": 1155,
                "bbox": [177.624, 689.606, 189.258, 702.312],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 110,
                "placement": 1,
                "xref": 1068,
                "bbox": [392.909, 91.7, 409.94, 110.759],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
            {
                "page": 110,
                "placement": 2,
                "xref": 1155,
                "bbox": [177.624, 435.244, 189.258, 447.95],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 110,
                "placement": 3,
                "xref": 1354,
                "bbox": [486.219, 584.96, 497.493, 597.666],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 111,
                "placement": 1,
                "xref": 1413,
                "bbox": [185.9, 370.514, 198.253, 384.539],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 111,
                "placement": 2,
                "xref": 1417,
                "bbox": [161.793, 392.57, 174.266, 406.595],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 111,
                "placement": 3,
                "xref": 1417,
                "bbox": [125.572, 412.349, 138.045, 426.374],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 111,
                "placement": 4,
                "xref": 1068,
                "bbox": [392.909, 91.7, 409.94, 110.759],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
        ],
    },
    "F039": {
        "pdf_sha256": "a6f6691e69197b5f7cdfbc3947fad8f6158dfde29d2a82d6d6429386ffab1999",
        "objects": {
            784: {
                "image_sha256": "8b789e307c66a282c7a4a32d227354f99767fb393c70873edc3cc58f0e03b519"
            },
            802: {
                "image_sha256": "b0754ec2e429932c486b91be4d157c452bc2b7e2ca5c6448fcbf1ba6e8986b69"
            },
            824: {
                "image_sha256": "19bd2778d773dfc2df6fec17dacc04ada67147abc34cc2a0798c8ab5b3ceff11"
            },
            962: {
                "image_sha256": "23e6b4bcca256e838dc7b7f89ee847efd5662c0d26d54004091d0aee38c9bc0f"
            },
            1012: {
                "image_sha256": "23e6b4bcca256e838dc7b7f89ee847efd5662c0d26d54004091d0aee38c9bc0f"
            },
            1080: {
                "image_sha256": "223afe38ea199e0caa1313cd679e445bc6e9fcea3a4657a424290e55026c3bf2"
            },
            1142: {
                "image_sha256": "e72d34a78294bd866134abf4aaa0c6d3b07d9b09168695c08d082e7d381561e6"
            },
        },
        "placements": [
            {
                "page": 58,
                "placement": 1,
                "xref": 784,
                "bbox": [699.315, 120.295, 711.542, 133.968],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
            {
                "page": 58,
                "placement": 2,
                "xref": 802,
                "bbox": [712.86, 136.607, 722.09, 147.401],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
            {
                "page": 58,
                "placement": 3,
                "xref": 824,
                "bbox": [537.852, 174.147, 547.921, 184.941],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 58,
                "placement": 4,
                "xref": 962,
                "bbox": [546.602, 239.152, 554.753, 248.147],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 58,
                "placement": 5,
                "xref": 824,
                "bbox": [537.852, 294.322, 547.921, 305.116],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 58,
                "placement": 6,
                "xref": 962,
                "bbox": [546.602, 361.126, 554.753, 370.121],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 58,
                "placement": 7,
                "xref": 824,
                "bbox": [555.712, 416.296, 565.781, 427.09],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 58,
                "placement": 8,
                "xref": 962,
                "bbox": [546.602, 482.381, 554.753, 491.376],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 59,
                "placement": 1,
                "xref": 784,
                "bbox": [278.815, 65.005, 291.042, 78.678],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
            {
                "page": 59,
                "placement": 2,
                "xref": 1012,
                "bbox": [126.102, 293.842, 134.253, 302.837],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 59,
                "placement": 3,
                "xref": 1080,
                "bbox": [345.102, 400.105, 353.013, 409.1],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 59,
                "placement": 4,
                "xref": 1142,
                "bbox": [552.476, 247.906, 561.226, 257.741],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 59,
                "placement": 5,
                "xref": 1142,
                "bbox": [535.334, 263.498, 544.084, 273.333],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 59,
                "placement": 6,
                "xref": 1142,
                "bbox": [509.682, 277.53, 518.432, 287.365],
                "reason": "문자 추출과 중복된 점 이미지",
            },
            {
                "page": 59,
                "placement": 7,
                "xref": 784,
                "bbox": [699.315, 65.005, 711.542, 78.678],
                "reason": "점 이미지 · 회색 배경 또는 선 포함",
            },
        ],
    },
}


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_exclusions(path, document_id, pdf):
    """현재 원본에서 검증된 배치만 {(페이지, 배치번호): 항목}으로 반환한다."""
    group = EXCLUSIONS.get(document_id)
    if not group:
        return {}
    if _sha256_file(path) != group["pdf_sha256"]:
        warnings.warn(
            f"{document_id}: PDF 지문이 달라 이미지 제외 목록을 적용하지 않았습니다.",
            RuntimeWarning,
        )
        return {}
    valid = set()
    for xref, info in group["objects"].items():
        try:
            raw = pdf.extract_image(xref)["image"]
            if hashlib.sha256(raw).hexdigest() == info["image_sha256"]:
                valid.add(xref)
            else:
                warnings.warn(
                    f"{document_id}: xref {xref} 이미지 지문이 달라 제외하지 않습니다.",
                    RuntimeWarning,
                )
        except Exception as error:  # noqa: BLE001 - 지문을 검증할 수 없으면 이미지를 보존한다.
            warnings.warn(
                f"{document_id}: xref {xref} 확인 실패({type(error).__name__})로 제외하지 않습니다.",
                RuntimeWarning,
            )
    return {
        (item["page"], item["placement"]): item
        for item in group["placements"]
        if item["xref"] in valid
    }


def exclusion_reason(exclusions, page_number, placement, image):
    """배치의 xref와 bbox도 일치할 때만 제외 사유를 반환한다."""
    item = exclusions.get((page_number, placement))
    if not item:
        return None
    actual = image.get("bbox", ())
    if (
        image.get("xref") != item["xref"]
        or len(actual) != 4
        or any(abs(float(a) - float(b)) > 0.02 for a, b in zip(actual, item["bbox"]))
    ):
        warnings.warn(
            f"PDF {page_number}쪽 이미지 {placement}: 위치 또는 xref가 달라 제외하지 않습니다.",
            RuntimeWarning,
        )
        return None
    return item["reason"]
