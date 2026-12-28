"""OLE 컨테이너의 스트림 읽기와 HWP 압축 해제를 담당한다."""

import zlib

from .olefile_records import file_properties


def read_stream(ole, name, compressed=False, *, allow_uncompressed=False):
    """스트림 바이트를 반환한다. 이미지에 한해 비압축 원본의 대체 사용을 허용한다."""
    data = ole.openstream(name).read()
    if not compressed:
        return data
    try:
        return zlib.decompress(data, -15)
    except zlib.error:
        if allow_uncompressed:
            return data
        raise


def read_compression(ole):
    """FileHeader에서 문서 압축 여부를 반환한다. 암호화·배포 문서는 거부한다."""
    properties = file_properties(read_stream(ole, "FileHeader"))
    if properties & 0b110:
        raise ValueError("암호화 또는 배포용 문서")
    return bool(properties & 1)


def read_body_sections(ole, compressed):
    """BodyText 스트림을 섹션 번호 순서로 읽어 압축 해제된 바이트를 순회한다."""
    sections = sorted(
        (entry for entry in ole.listdir() if entry[0] == "BodyText"),
        key=lambda entry: int(entry[1][7:]),
    )
    for section in sections:
        yield read_stream(ole, section, compressed)
