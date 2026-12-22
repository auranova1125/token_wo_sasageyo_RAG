"""표를 감싼 1칸 상자를 풀어서 읽기 테스트. RFP 내용 없이 만든 예시만 쓴다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from parsing.olefile_extract import RichTable, detect_headings, number_top_table


def table(rows, cols, cells, children=()):
    t = RichTable(0)
    t.rows, t.cols = rows, cols
    t.cells = [{"row": 0, "col": k, "rowspan": 1, "colspan": 1, "height": 1000, "bg": None, "borders": None,
                "parts": list(parts)} for k, parts in enumerate(cells)]
    t.children = list(children)
    return t


def data_table():
    return table(1, 2, [["사업명"], ["금액"]])


def test_box_with_table_is_unwrapped_in_order():
    box = table(1, 1, [["가. 주요 사업 내용", ("NESTED", 0), "주) 최근 3년 실적만 적는다"]], [data_table()])
    out = []
    number_top_table(box, "7", out)
    assert [(b["type"], b.get("text") or b.get("id")) for b in out] == [
        ("text", "가. 주요 사업 내용"), ("table", "7-1"), ("text", "주) 최근 3년 실적만 적는다")]
    assert all(b["in_box"] == "7" for b in out)
    assert "[표" not in out[2]["text"]                       # 표가 제자리에 있으니 자리 표시가 없다


def test_box_without_table_and_toc_box_stay():
    plain = table(1, 1, [["Ⅰ. 제안개요", "Ⅱ. 일반현황"]])      # 안에 표가 없는 1칸 상자 (서식 양식)
    toc = table(1, 1, [["목 차", "1. 개요 ··· 1", ("NESTED", 0)]], [data_table()])
    for box in (plain, toc):
        out = []
        number_top_table(box, "3", out)
        assert out[0]["type"] == "table" and out[0]["id"] == "3" and "in_box" not in out[0]


def test_number_lines_from_box_are_not_headings():
    blocks = [{"type": "text", "part": "body", "text": t} for t in ("1. 사업 개요", "2. 추진 일정")]
    blocks += [{"type": "text", "part": "body", "text": t, "in_box": "5"} for t in ("1. 용지가 부족하면 별지 사용", "가. 작성 방법")]
    blocks += [{"type": "text", "part": "body", "text": "나. 제출 방법"}]
    detect_headings(blocks)
    assert [b.get("heading_level") for b in blocks] == [1, 1, None, 2, 2]
