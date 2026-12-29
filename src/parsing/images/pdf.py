"""PDF의 지정 영역을 이미지 파일에 사용할 PNG 바이트로 변환한다."""


def render_region(page, clip, dpi: int) -> bytes:
    """원본 페이지에서 지정한 영역을 흰 배경으로 렌더링한다."""
    return page.get_pixmap(clip=clip, dpi=dpi, alpha=False).tobytes("png")
