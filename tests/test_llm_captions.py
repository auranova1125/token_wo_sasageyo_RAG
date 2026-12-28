"""이미지 캡션 (llm_captions). API는 부르지 않는다 (LLM 답은 가짜)."""

import io
from copy import deepcopy

import pytest
from PIL import Image

from src.parsing import llm_captions
from src.parsing.llm_captions import apply_captions, caption_image, image_png


def image_block(n, name):
    return {
        "block_id": f"F000-b{n:04d}",
        "type": "image",
        "content": name,
        "position": {"section": None, "image_path": f"images/{name}"},
        "attributes": {},
    }


@pytest.fixture
def doc(tmp_path):
    (tmp_path / "images").mkdir()
    Image.new("RGB", (30, 20), "red").save(tmp_path / "images/a.bmp")
    Image.new("RGB", (5, 5), "white").save(tmp_path / "images/dot.png")
    (tmp_path / "images/c.wmf").write_bytes(b"wmf")
    text = {
        "block_id": "F000-b0001",
        "type": "text",
        "content": "본문",
        "position": {},
        "attributes": {},
    }
    return {
        "blocks": [
            text,
            image_block(2, "a.bmp"),
            image_block(3, "dot.png"),
            image_block(4, "c.wmf"),
        ]
    }


def fake_llm(answers, keys=None):
    def call(
        task,
        block_id,
        instructions,
        text,
        schema,
        force=False,
        model=None,
        image=None,
        key_text=None,
    ):
        assert task == "image_captions" and image().startswith(b"\x89PNG")
        if keys is not None:
            keys.append(key_text)
        return {"answer": {"generated_image_caption": answers[block_id]}}

    return call


def test_apply_captions(doc, tmp_path, monkeypatch):
    monkeypatch.setattr(
        llm_captions,
        "request_structured_response",
        fake_llm({"F000-b0002": " 구성도이다. ", "F000-b0003": ""}),
    )
    before, log = deepcopy(doc), []
    assert apply_captions(doc, root=tmp_path, log=log) is doc
    assert [b["attributes"] for b in doc["blocks"]] == [
        {},
        {"generated_image_caption": "구성도이다."},
        {"generated_image_caption": ""},
        {},
    ]
    assert [x["result"] for x in log] == ["caption", "empty", "unsupported"]
    for old, new in zip(before["blocks"], doc["blocks"]):  # 캡션 말고는 바뀌지 않는다
        assert {**old, "attributes": None} == {**new, "attributes": None}


def test_failure_keeps_doc(doc, tmp_path, monkeypatch):
    monkeypatch.setattr(
        llm_captions,
        "request_structured_response",
        fake_llm({"F000-b0002": "구성도이다."}),
    )  # b0003은 실패
    before = deepcopy(doc)
    with pytest.raises(KeyError):
        apply_captions(doc, root=tmp_path)
    assert doc == before


def test_image_png_fills_transparent_with_white(tmp_path):
    path = tmp_path / "clear.png"
    im = Image.new("RGBA", (4, 3), (0, 0, 0, 0))
    im.putpixel((1, 1), (0, 0, 0, 255))
    im.save(path)
    original = path.read_bytes()
    out = Image.open(io.BytesIO(image_png(path)))
    assert (out.size, out.mode) == ((4, 3), "RGB")
    assert out.getpixel((0, 0)) == (255, 255, 255) and out.getpixel((1, 1)) == (0, 0, 0)
    assert path.read_bytes() == original


def test_key_changes_with_image(tmp_path, monkeypatch):
    keys, path = [], tmp_path / "a.png"
    monkeypatch.setattr(
        llm_captions, "request_structured_response", fake_llm({"x": "캡션"}, keys)
    )
    for color in ("red", "red", "blue"):
        Image.new("RGB", (5, 5), color).save(path)
        caption_image(path, "x")
    assert keys[0] == keys[1] != keys[2]


def test_unsupported_format(tmp_path):
    with pytest.raises(ValueError):
        caption_image(tmp_path / "a.wmf", "x")
