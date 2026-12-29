"""PDF 이미지 객체에 연결된 마스크를 합성한다. 파일 저장은 호출자가 담당한다."""

from io import BytesIO

import pymupdf
from PIL import Image as PillowImage


def combine_pdf_image_mask(pdf, image_xref):
    """이미지 본체 크기로 /SMask 또는 이미지 마스크 /Mask를 합성한다."""
    if pdf.xref_get_key(image_xref, "Subtype") != ("name", "/Image"):
        raise ValueError(f"xref {image_xref}는 PDF 이미지 객체가 아닙니다.")

    body = pymupdf.Pixmap(pdf, image_xref)
    body_size = (body.width, body.height)
    if body.colorspace is None:
        raise ValueError(f"xref {image_xref}는 색 정보가 없는 이미지 마스크입니다.")
    if body.colorspace.n > 3:
        body = pymupdf.Pixmap(pymupdf.csRGB, body)

    mask_type, mask_ref = pdf.xref_get_key(image_xref, "SMask")
    mask_kind = "SMask"
    if mask_type == "null" or (mask_type == "name" and mask_ref == "/None"):
        mask_type, mask_ref = pdf.xref_get_key(image_xref, "Mask")
        mask_kind = "Mask"
    if mask_type not in ("null", "xref") and not (
        mask_type == "name" and mask_ref == "/None"
    ):
        raise ValueError(f"지원하지 않는 {mask_kind} 값: {mask_type} {mask_ref}")
    mask_xref = None
    mask_size = None
    if mask_type == "xref":
        mask_xref = int(mask_ref.split()[0])
        mask = pymupdf.Pixmap(pdf, mask_xref)
        mask_size = (mask.width, mask.height)
        if mask.n != 1 or (mask_kind == "SMask" and mask.alpha):
            raise ValueError(f"xref {mask_xref}는 단일 채널 투명도 마스크가 아닙니다.")
        if mask_size != body_size:
            # 이 실험에서는 이미지 본체의 픽셀 크기를 출력 기준으로 삼는다.
            alpha_image = PillowImage.frombytes("L", mask_size, mask.samples)
            resample = (
                PillowImage.Resampling.NEAREST
                if mask_kind == "Mask"
                else PillowImage.Resampling.BILINEAR
            )
            alpha_image = alpha_image.resize(body_size, resample)
            mask = pymupdf.Pixmap(
                pymupdf.csGRAY, *body_size, alpha_image.tobytes(), False
            )
        if body.alpha:
            body = pymupdf.Pixmap(body, 0)
        body = pymupdf.Pixmap(body, mask)

    alpha = body.samples[body.n - 1 :: body.n] if body.alpha else None
    return {
        "png": body.tobytes("png"),
        "image_size": body_size,
        "mask_xref": mask_xref,
        "mask_kind": mask_kind if mask_xref is not None else None,
        "mask_size": mask_size,
        "output_size": (body.width, body.height),
        "alpha_range": (min(alpha), max(alpha)) if alpha else (255, 255),
    }


def composite_png_on_white(png):
    """합성된 마스크 PNG를 흰 배경 위에 놓고 불투명 RGB PNG로 반환한다."""
    with PillowImage.open(BytesIO(png)) as source:
        rgba = source.convert("RGBA")
        background = PillowImage.new("RGBA", rgba.size, (255, 255, 255, 255))
        background.alpha_composite(rgba)
        output = BytesIO()
        background.convert("RGB").save(output, format="PNG")
        return output.getvalue()
