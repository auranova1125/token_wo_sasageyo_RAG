"""저장된 WMF·BMP → PNG (images_to_png). WMF를 그리는 부분(Windows 전용)은 가짜로 바꿔 어디서나 돌아간다."""

import pytest
from PIL import Image

from src.parsing.images import conversion as images_to_png


@pytest.fixture
def root(tmp_path):
    images = tmp_path / "data/images/F000"
    images.mkdir(parents=True)
    (images / "a.wmf").write_bytes(b"wmf-a")
    (images / "b.wmf").write_bytes(b"wmf-b")
    Image.new("RGB", (3, 2), (10, 20, 30)).save(images / "c.BMP")
    (images / "empty.bmp").touch()
    return images


def fake_draw(wmf, png):
    Image.new("RGB", (4, 3), "white").save(png)


def test_convert_document(root, monkeypatch):
    monkeypatch.setattr(images_to_png, "draw_wmf", fake_draw)
    names = images_to_png.convert_images(root, {"a.wmf"}, "F000")
    assert names == {"a.wmf": "a.png", "c.BMP": "c.png"}
    assert sorted(p.name for p in root.iterdir()) == [
        "a.png",
        "b.wmf",
        "c.png",
        "empty.bmp",
    ]
    with Image.open(root / "c.png") as im:
        assert (im.format, im.size, im.getpixel((0, 0))) == (
            "PNG",
            (3, 2),
            (10, 20, 30),
        )
    assert images_to_png.convert_images(root, {"a.png"}, "F000") == {}


def test_failure_changes_nothing(root, monkeypatch):
    def fail_second(wmf, png):
        if wmf.name == "b.wmf":
            raise RuntimeError("실패")
        fake_draw(wmf, png)

    monkeypatch.setattr(images_to_png, "draw_wmf", fail_second)
    with pytest.raises(RuntimeError):
        images_to_png.convert_images(root, {"a.wmf", "b.wmf"}, "F000")
    assert sorted(p.name for p in root.iterdir()) == [
        "a.wmf",
        "b.wmf",
        "c.BMP",
        "empty.bmp",
    ]


def test_existing_png_is_not_overwritten(root):
    (root / "a.png").write_bytes(b"other")
    with pytest.raises(FileExistsError):
        images_to_png.convert_images(root, {"a.wmf"}, "F000")
    assert (root / "a.png").read_bytes() == b"other"
