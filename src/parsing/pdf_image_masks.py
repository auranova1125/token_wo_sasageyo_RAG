"""PDF 이미지 객체의 /SMask 합성 실험. 파일 저장은 호출자가 담당한다."""
import pymupdf
from PIL import Image as PillowImage


def combine_pdf_image_mask(pdf, image_xref):
    """이미지 본체 크기로 /SMask를 합성해 PNG 바이트와 검사값을 반환한다."""
    if pdf.xref_get_key(image_xref, "Subtype") != ("name", "/Image"):
        raise ValueError(f"xref {image_xref}는 PDF 이미지 객체가 아닙니다.")

    body = pymupdf.Pixmap(pdf, image_xref)
    body_size = (body.width, body.height)
    if body.colorspace is None:
        raise ValueError(f"xref {image_xref}는 색 정보가 없는 이미지 마스크입니다.")
    if body.colorspace.n > 3:
        body = pymupdf.Pixmap(pymupdf.csRGB, body)

    mask_type, mask_ref = pdf.xref_get_key(image_xref, "SMask")
    mask_xref = None
    mask_size = None
    if mask_type == "xref":
        mask_xref = int(mask_ref.split()[0])
        mask = pymupdf.Pixmap(pdf, mask_xref)
        mask_size = (mask.width, mask.height)
        if mask.n != 1 or mask.alpha:
            raise ValueError(f"xref {mask_xref}는 단일 채널 투명도 마스크가 아닙니다.")
        if mask_size != body_size:
            # 이 실험에서는 이미지 본체의 픽셀 크기를 출력 기준으로 삼는다.
            alpha_image = PillowImage.frombytes("L", mask_size, mask.samples)
            alpha_image = alpha_image.resize(body_size, PillowImage.Resampling.BILINEAR)
            mask = pymupdf.Pixmap(pymupdf.csGRAY, *body_size, alpha_image.tobytes(), False)
        if body.alpha:
            body = pymupdf.Pixmap(body, 0)
        body = pymupdf.Pixmap(body, mask)

    alpha = body.samples[body.n - 1 :: body.n] if body.alpha else None
    return {
        "png": body.tobytes("png"),
        "image_size": body_size,
        "mask_xref": mask_xref,
        "mask_size": mask_size,
        "output_size": (body.width, body.height),
        "alpha_range": (min(alpha), max(alpha)) if alpha else (255, 255),
    }
