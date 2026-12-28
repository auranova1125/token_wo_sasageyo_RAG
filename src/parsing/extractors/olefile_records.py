"""olefile 추출에 필요한 HWP 레코드·문자·서식 정보를 해석한다."""

import struct

TAG_PARA_TEXT = 67


TAG_CTRL_HEADER = 71


TAG_LIST_HEADER = 72


TAG_TABLE = 77


SKIP_CTRLS = {"head", "foot"}


SPECIAL_CHARS = {0xF0E8: "➔"}


def read_records(data):
    """압축 푼 섹션 데이터를 (기록 번호, 깊이, 내용)으로 하나씩 꺼낸다."""
    i = 0
    while i + 4 <= len(data):
        header = struct.unpack_from("<I", data, i)[0]
        i += 4
        tag, level, size = (
            header & 0x3FF,
            (header >> 10) & 0x3FF,
            (header >> 20) & 0xFFF,
        )
        if size == 0xFFF:  # 큰 기록은 크기가 뒤 4바이트에 따로 있음
            size = struct.unpack_from("<I", data, i)[0]
            i += 4
        yield tag, level, data[i : i + size]
        i += size


def decode_text(payload, equation_mark=""):
    """문단 글자 기록을 글자로 바꾼다. 표·그림 위치 표시 같은 제어 문자는 건너뛴다.
    equation_mark를 주면 수식이 있던 자리에 그 글자를 남긴다. 특수 코드 화살표는 표준 화살표로 바꾼다."""
    out = bytearray()
    i = 0
    while i + 2 <= len(payload):
        code = struct.unpack_from("<H", payload, i)[0]
        if code >= 32:  # 일반 글자
            out += payload[i : i + 2]
            i += 2
        elif code in (
            0,
            10,
            13,
            24,
            25,
            26,
            27,
            28,
            29,
            30,
            31,
        ):  # 2바이트짜리 제어 문자
            if code == 10:
                out += "\n".encode("utf-16le")
            elif code in (24, 30):
                out += "-".encode("utf-16le")
            elif code == 31:
                out += " ".encode("utf-16le")
            i += 2
        else:  # 16바이트짜리 제어 문자 (탭, 표·그림 위치 등)
            if code == 9:
                out += "\t".encode("utf-16le")
            elif payload[i + 2 : i + 6] == b"deqe":  # 수식 "eqed" (거꾸로 저장됨)
                out += equation_mark.encode("utf-16le")
            i += 16
    return out.decode("utf-16le", errors="ignore").translate(SPECIAL_CHARS).strip()


TAG_BIN_DATA = 18


TAG_BORDER_FILL = 20


TAG_PICTURE = 85


TAG_EQUATION = 88


def visible_borders(p):
    """BORDER_FILL에서 보이는 테두리 여부를 [왼, 오, 위, 아래]로 반환한다. 흰 선은 제외한다."""
    return [
        p[2 + 6 * i] != 0 and p[4 + 6 * i : 7 + 6 * i] != b"\xff\xff\xff"
        for i in range(4)
    ]


def read_docinfo(data):
    """압축 해제된 DocInfo 바이트에서 셀 서식과 이미지 등록 정보를 반환한다."""
    fills, bins, n_bin = [], {}, 0
    for tag, _, p in read_records(data):
        if tag == TAG_BORDER_FILL:
            bg = None
            if len(p) >= 40 and struct.unpack_from("<I", p, 32)[0] & 1:
                c = struct.unpack_from("<I", p, 36)[0]
                if c != 0xFFFFFFFF:
                    bg = f"#{c & 0xFF:02X}{(c >> 8) & 0xFF:02X}{(c >> 16) & 0xFF:02X}"
            fills.append({"bg": bg, "borders": visible_borders(p)})
        elif tag == TAG_BIN_DATA:
            # 본문 그림은 저장 번호(BIN0052의 0x52)가 아니라 "DocInfo에 몇 번째로 등록됐나"(1부터)로 그림을 가리킨다.
            # 대부분 둘이 같지만, 다르면 엉뚱한 그림과 이어진다 (KOICA 문서: 1번째 등록 = BIN0052).
            n_bin += 1
            attr = struct.unpack_from("<H", p, 0)[0]
            if attr & 0xF in (1, 2):  # 문서 안에 들어 있는 그림
                sid = struct.unpack_from("<H", p, 2)[0]
                n = struct.unpack_from("<H", p, 4)[0]
                ext = p[6 : 6 + 2 * n].decode("utf-16le", "ignore")
                bins[n_bin] = {
                    "name": f"BIN{sid:04X}.{ext}",
                    "compress": (attr >> 4) & 3,
                }
    return fills, bins


def equation_script(payload):
    """수식 기록에서 식을 꺼낸다: 속성 4바이트 + 글자 수 2바이트 + 식(UTF-16)."""
    n = struct.unpack_from("<H", payload, 4)[0]
    return payload[6 : 6 + 2 * n].decode("utf-16le", "ignore")


def file_properties(payload):
    """FileHeader 바이트에서 압축·암호화·배포 여부를 담은 속성 비트를 반환한다."""
    return struct.unpack_from("<I", payload, 36)[0]


def control_id(payload):
    """컨트롤 기록의 역순 4바이트 식별자를 문자열로 반환한다."""
    return payload[:4][::-1].decode("latin-1")


def picture_id(payload):
    """그림 기록의 DocInfo 등록 번호를 반환한다. 짧은 기록은 None이다."""
    if len(payload) < 73:
        return None
    return struct.unpack_from("<H", payload, 71)[0]


def table_size(payload):
    """표 기록에서 (행 수, 열 수)를 반환한다."""
    return struct.unpack_from("<HH", payload, 4)


def cell_properties(payload):
    """셀 기록에서 위치·병합 범위·높이·서식 번호를 반환한다."""
    col, row, colspan, rowspan, _, height = struct.unpack_from("<HHHHII", payload, 8)
    fill_id = struct.unpack_from("<H", payload, 32)[0] if len(payload) >= 34 else 0
    return {
        "row": row,
        "col": col,
        "rowspan": rowspan,
        "colspan": colspan,
        "height": height,
        "fill_id": fill_id,
    }
