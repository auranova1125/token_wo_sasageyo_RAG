"""파싱 결과에 저장된 WMF·BMP 그림을 PNG로 바꾼다. 파싱한 뒤, 캡션을 만들기 전에 한 번 실행한다.

실행 (프로젝트 루트에서):
    uv run python src/parsing/images_to_png.py

왜 바꾸나:
  답변할 때 원본 그림을 LLM에 보내는데 src/rag/context.py는 PNG·JPEG·WEBP·GIF만 받는다.
  - WMF: 선과 글자를 그리는 명령을 저장한 옛 Windows 그림 형식이다. LLM이 받지 않아 캡션도 만들 수 없다.
  - BMP: 압축하지 않은 그림이다. 캡션은 PNG로 바꿔 보내면 되지만, 답변할 때는 저장된 파일을 그대로 보내 오류가 난다.

어떻게 바꾸나:
  1. data/images/{document_id}/의 WMF·BMP를 같은 이름의 .png로 만든다.
     - BMP: Pillow로 형식만 바꾼다. 크기와 색이 그대로다 (손실 없음).
     - WMF: 흰 바탕에 긴 변 2000픽셀로 그린다. 가로세로 비율은 그대로다. Pillow는 이 WMF들을 열지 못해
       (크기를 적은 머리말이 없음) Windows의 System.Drawing(GDI+)으로 그린다. 그래서 WMF는 Windows에서만 된다.
  2. data/parsed/{document_id}.json에서 그 파일 이름(content, position.image_path, [그림: 이름])만 .png로 고친다.
  3. 원본은 지우지 않고 data/processed/original_images/{document_id}/로 옮긴다.
  내용이 없는 0바이트 파일은 바꿀 수 없어 그대로 둔다.

바꾼 기록 (2026-12-28):
  - WMF 9장. 이미지 블록은 5장(F083 4장, F099 1장)이고 모두 업무 흐름도·구성도다.
    나머지 4장(F009, F026, F069, F096)은 표지·목차·표 안의 그림이라 글 속에 [그림: 이름]으로만 나온다.
  - BMP 248장. 이미지 블록은 111장(문서 47개)이고, 나머지는 이미지 블록으로 쓰이지 않는 그림이다.
  - 그대로 둔 것: F017_BIN0002.bmp (0바이트).

파싱을 다시 하면 WMF·BMP가 다시 저장되므로 이 명령도 다시 실행한다. 바꿀 그림이 없으면 아무 일도 하지 않는다.
"""

import os
import subprocess
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SUFFIXES = {".wmf", ".bmp"}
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
        raise RuntimeError("WMF 변환은 Windows에서만 할 수 있습니다")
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


def targets(document_id, root=ROOT):
    """문서의 그림 폴더에서 바꿀 파일 (0바이트 파일은 뺀다). 출력: list[Path]"""
    folder = Path(root) / "data" / "images" / document_id
    return sorted(
        p for p in folder.glob("*") if p.suffix.lower() in SUFFIXES and p.stat().st_size
    )


def convert_document(document_id, root=ROOT):
    """문서 하나의 WMF·BMP를 모두 PNG로 바꾸고 파싱 JSON의 파일 이름을 고친다.
    PNG를 모두 만든 다음에 JSON을 고치므로, 중간에 실패하면 JSON과 원본 그림은 그대로다.
    출력: list[(원래 이름, PNG 이름)]"""
    root = Path(root)
    pairs = [(p, p.with_suffix(".png")) for p in targets(document_id, root)]
    if not pairs:
        return []
    if len({png for _, png in pairs}) != len(pairs):
        raise FileExistsError(f"{document_id}: PNG 이름이 서로 겹칩니다")
    for _, png in pairs:
        if png.exists():
            raise FileExistsError(f"같은 이름의 PNG가 이미 있습니다: {png}")
    drawn = []
    try:
        for source, png in pairs:
            drawn.append(png)
            make_png(source, png)
        path = root / "data" / "parsed" / f"{document_id}.json"
        data = path.read_bytes()  # 바이트로 고쳐 다른 글자와 줄바꿈은 그대로 둔다
        for source, png in pairs:
            data = data.replace(source.name.encode(), png.name.encode())
        path.write_bytes(data)
    except Exception:
        for png in drawn:  # 이번에 만든 PNG만 치운다
            png.unlink(missing_ok=True)
        raise
    keep = root / "data" / "processed" / "original_images" / document_id
    keep.mkdir(parents=True, exist_ok=True)
    for source, _ in pairs:
        source.replace(keep / source.name)
    return [(source.name, png.name) for source, png in pairs]


def main():
    total = 0
    for folder in sorted(p for p in (ROOT / "data" / "images").iterdir() if p.is_dir()):
        done = convert_document(folder.name)
        total += len(done)
        if done:
            print(
                f"{folder.name}: {len(done)}장  " + ", ".join(old for old, _ in done),
                flush=True,
            )
    print(f"모두 {total}장을 PNG로 바꿨습니다" if total else "바꿀 그림이 없습니다")


if __name__ == "__main__":
    main()
