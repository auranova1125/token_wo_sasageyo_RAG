"""OLE 압축 처리와 고정 위치 레코드 해석의 경계를 검사한다."""

import io
import struct
import zlib
from unittest.mock import Mock

import pytest

from src.parsing.extractors.olefile_records import (
    cell_properties,
    picture_id,
    table_size,
)
from src.parsing.extractors.olefile_streams import (
    read_body_sections,
    read_compression,
    read_stream,
)


def test_document_stream_failure_and_image_fallback_are_distinct():
    original = b"image-or-document-bytes"
    ole = Mock()
    ole.openstream.side_effect = lambda name: io.BytesIO(original)
    with pytest.raises(zlib.error):
        read_stream(ole, "DocInfo", compressed=True)
    assert (
        read_stream(ole, "BinData/a.png", compressed=True, allow_uncompressed=True)
        == original
    )
    compressed = zlib.compress(original, wbits=-15)
    ole.openstream.side_effect = lambda name: io.BytesIO(compressed)
    assert read_stream(ole, "DocInfo", compressed=True) == original


def test_body_sections_follow_numeric_order():
    ole = Mock()
    ole.listdir.return_value = [
        ["BodyText", "Section10"],
        ["DocInfo"],
        ["BodyText", "Section2"],
    ]
    ole.openstream.side_effect = lambda name: io.BytesIO(
        zlib.compress(name[1].encode(), wbits=-15)
    )
    assert list(read_body_sections(ole, compressed=True)) == [b"Section2", b"Section10"]


@pytest.mark.parametrize(
    "properties, expected", [(0, False), (1, True), (2, None), (4, None)]
)
def test_header_preserves_supported_document_policy(properties, expected):
    ole = Mock()
    ole.openstream.return_value = io.BytesIO(b"\0" * 36 + struct.pack("<I", properties))
    if expected is None:
        with pytest.raises(ValueError, match="암호화 또는 배포용"):
            read_compression(ole)
    else:
        assert read_compression(ole) is expected


def test_cell_merge_and_image_reference_are_decoded_from_record_bytes():
    cell = bytearray(34)
    struct.pack_into("<HHHHII", cell, 8, 2, 3, 4, 5, 900, 1800)
    struct.pack_into("<H", cell, 32, 7)
    assert cell_properties(cell) == {
        "row": 3,
        "col": 2,
        "rowspan": 5,
        "colspan": 4,
        "height": 1800,
        "fill_id": 7,
    }
    assert table_size(b"\0" * 4 + struct.pack("<HH", 8, 9)) == (8, 9)
    assert picture_id(b"\0" * 71 + struct.pack("<H", 52)) == 52
    assert picture_id(b"\0" * 72) is None
