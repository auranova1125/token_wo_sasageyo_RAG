"""문서 임시 폴더에서 BMP와 본문 WMF를 PNG로 변환한다."""

import logging
import os
import subprocess
from pathlib import Path

from PIL import Image

from src.common.logging_utils import log_event

LONG_SIDE = 2000  # WMF를 그릴 PNG의 긴 변 (픽셀). 작은 글자까지 또렷하게 보이는 크기

# 경로에 한글·공백·따옴표가 있어도 되도록 환경 변수로 넘긴다
DRAW = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$wmf = [Drawing.Image]::FromFile($env:WMF_PATH)
$scale = [double]$env:LONG_SIDE / [Math]::Max($wmf.Width, $wmf.Height)
$w = [int][Math]::Round($wmf.Width * $scale)
$h = [int][Math]::Round($wmf.Height * $scale)
$png = New-Object Drawing.Bitmap $w, $h, ([Drawing.Imaging.PixelFormat]::Format24bppRgb)
$g = [Drawing.Graphics]::FromImage($png)
$g.Clear([Drawing.Color]::White)
$g.DrawImage($wmf, 0, 0, $w, $h)
$png.Save($env:PNG_PATH, [Drawing.Imaging.ImageFormat]::Png)
"""


def draw_wmf(wmf, png):
    """WMF 파일 하나를 PNG 파일로 그린다. 그리지 못했거나 한 가지 색뿐이면 예외를 올린다."""
    if os.name != "nt":
        raise RuntimeError(f"{wmf.name}: WMF 변환은 Windows에서만 할 수 있습니다.")
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", DRAW],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "WMF_PATH": str(wmf),
            "PNG_PATH": str(png),
            "LONG_SIDE": str(LONG_SIDE),
        },
    )
    if r.returncode or not Path(png).is_file():
        raise RuntimeError(
            f"{wmf} 변환 실패: {r.stderr.decode(errors='replace').strip()}"
        )
    with Image.open(png) as im:
        if im.getcolors(1):
            raise RuntimeError(f"{wmf} 변환 결과가 한 가지 색뿐입니다")


def make_png(source, png):
    """WMF·BMP 파일 하나를 PNG 파일로 만든다."""
    if source.suffix.lower() == ".wmf":
        draw_wmf(source, png)
    else:
        with Image.open(source) as im:
            im.save(png, format="PNG")


def convert_images(
    image_dir: Path, body_images: set[str], document_id: str, *, duplicates=()
) -> dict[str, str]:
    """변환한 이미지의 기존 파일명과 확정 파일명을 반환한다. 빈 파일은 변환하지 않는다."""
    pairs = {}
    for source in sorted(image_dir.iterdir()):
        if source.name in duplicates:
            continue
        suffix = source.suffix.lower()
        if suffix == ".wmf" and source.name not in body_images:
            continue
        if suffix not in {".bmp", ".wmf"}:
            continue
        if not source.stat().st_size:
            if source.name in body_images:
                raise ValueError(
                    f"{document_id}: 본문 이미지가 비어 있습니다: {source.name}"
                )
            log_event(
                __name__,
                "parsing_image_empty",
                level=logging.WARNING,
                document_id=document_id,
                filename=source.name,
                reason="zero_bytes",
            )
            continue
        pairs[source] = source.with_suffix(".png")
    if len(set(pairs.values())) != len(pairs):
        raise FileExistsError(f"{document_id}: PNG 파일명이 중복됩니다.")
    for target in pairs.values():
        if target.exists():
            raise FileExistsError(f"이미 존재하는 PNG: {target.name}")

    try:
        for source, target in pairs.items():
            try:
                make_png(source, target)
            except Exception as error:
                log_event(
                    __name__,
                    "parsing_image_conversion_failed",
                    level=logging.ERROR,
                    document_id=document_id,
                    filename=source.name,
                    reason=str(error),
                )
                raise
            log_event(
                __name__,
                "parsing_image_converted",
                document_id=document_id,
                source_file=source.name,
                filename=target.name,
            )
    except BaseException:
        for target in pairs.values():
            target.unlink(missing_ok=True)
        raise
    for source in pairs:
        source.unlink()
    return {source.name: target.name for source, target in pairs.items()}
