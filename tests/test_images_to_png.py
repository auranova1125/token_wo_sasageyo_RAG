"""저장된 WMF·BMP → PNG (images_to_png). WMF를 그리는 부분(Windows 전용)은 가짜로 바꿔 어디서나 돌아간다."""

import json

import pytest
from PIL import Image

from src.parsing import images_to_png


@pytest.fixture
def root(tmp_path):
    images = tmp_path / "data/images/F000"
    images.mkdir(parents=True)
    (images / "a.wmf").write_bytes(b"wmf-a")
    (images / "b.wmf").write_bytes(b"wmf-b")
    Image.new("RGB", (3, 2), (10, 20, 30)).save(images / "c.BMP")
    (images / "empty.bmp").touch()
    (tmp_path / "data/parsed").mkdir()
    blocks = [
        {"content": n, "position": {"image_path": f"data/images/F000/{n}"}}
        for n in ("a.wmf", "b.wmf", "c.BMP", "d.jpg", "empty.bmp")
    ]
    blocks.append({"content": "wmf 설명은 그대로", "position": {}})
    (tmp_path / "data/parsed/F000.json").write_text(
        json.dumps({"blocks": blocks}, ensure_ascii=False), encoding="utf-8"
    )
    return tmp_path


def fake_draw(wmf, png):
    Image.new("RGB", (4, 3), "white").save(png)


def test_convert_document(root, monkeypatch):
    monkeypatch.setattr(images_to_png, "draw_wmf", fake_draw)
    assert images_to_png.convert_document("F000", root) == [
        ("a.wmf", "a.png"),
        ("b.wmf", "b.png"),
        ("c.BMP", "c.png"),
    ]
    blocks = json.loads((root / "data/parsed/F000.json").read_text(encoding="utf-8"))[
        "blocks"
    ]
    assert [b["content"] for b in blocks] == [
        "a.png",
        "b.png",
        "c.png",
        "d.jpg",
        "empty.bmp",
        "wmf 설명은 그대로",
    ]
    assert (root / blocks[0]["position"]["image_path"]).is_file()
    assert (root / "data/processed/original_images/F000/a.wmf").read_bytes() == b"wmf-a"
    with Image.open(
        root / "data/images/F000/c.png"
    ) as im:  # BMP는 크기와 색이 그대로다
        assert (im.format, im.size, im.getpixel((0, 0))) == (
            "PNG",
            (3, 2),
            (10, 20, 30),
        )
    assert sorted(p.name for p in (root / "data/images/F000").iterdir()) == [
        "a.png",
        "b.png",
        "c.png",
        "empty.bmp",
    ]
    assert images_to_png.convert_document("F000", root) == []  # 다시 실행해도 괜찮다


def test_failure_changes_nothing(root, monkeypatch):
    def fail_second(wmf, png):
        if wmf.name == "b.wmf":
            raise RuntimeError("실패")
        fake_draw(wmf, png)

    monkeypatch.setattr(images_to_png, "draw_wmf", fail_second)
    before = (root / "data/parsed/F000.json").read_bytes()
    with pytest.raises(RuntimeError):
        images_to_png.convert_document("F000", root)
    assert (root / "data/parsed/F000.json").read_bytes() == before
    assert sorted(p.name for p in (root / "data/images/F000").iterdir()) == [
        "a.wmf",
        "b.wmf",
        "c.BMP",
        "empty.bmp",
    ]


def test_existing_png_is_not_overwritten(root, monkeypatch):
    monkeypatch.setattr(images_to_png, "draw_wmf", fake_draw)
    (root / "data/images/F000/a.png").write_bytes(b"other")
    with pytest.raises(FileExistsError):
        images_to_png.convert_document("F000", root)
    assert (root / "data/images/F000/a.png").read_bytes() == b"other"
