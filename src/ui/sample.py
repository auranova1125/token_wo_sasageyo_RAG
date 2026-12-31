"""에이전트를 연결하기 전에 화면을 확인하는 견본 대화. PR 전에 지운다.

사업명과 파일명은 모두 지어낸 것이며, 앱을 끄면 새로 나눈 대화는 사라진다.
"""

import time
from datetime import datetime, timedelta

from src.common.logging_utils import KST

WAIT_SECONDS = 10

_BUDGET = {
    "id": "S1",
    "file_name": "가온시_도서관 좌석 예약 시스템 구축.hwp",
    "section": "사업 예산",
    "page_start": 3,
    "page_end": 3,
}
_PERIOD = {
    "id": "S2",
    "file_name": "가온시_도서관 좌석 예약 시스템 구축.hwp",
    "section": "추진 일정",
    "page_start": None,
    "page_end": None,
}
_OVERVIEW = {
    "id": "S1",
    "file_name": "나래재단_전시 안내 앱 개발.pdf",
    "section": None,
    "page_start": None,
    "page_end": None,
}

# 질문에 앞의 낱말이 있으면 정해 둔 답과 출처를 쓴다. 위에서부터 먼저 맞는 것을 고른다.
_ANSWERS = [
    ("10%", "사업 예산 1억 5천만 원의 10%는 **1,500만 원**입니다. [S1]", _BUDGET),
    ("예산", "사업 예산은 **1억 5천만 원**(부가세 포함)입니다. [S1]", _BUDGET),
    (
        "기간",
        "구축 기간은 계약일로부터 **5~6개월**이고, 안정화에 1~2개월이 더 걸립니다. [S2]",
        _PERIOD,
    ),
]

_now = datetime.now(KST)
_rooms: dict[str, dict] = {
    "sample-library": {
        "last_time": _now - timedelta(hours=2),
        "messages": [
            {
                "question": "가온시 도서관 좌석 예약 시스템 구축 사업의 예산은 얼마야?",
                "answer": _ANSWERS[1][1],
            },
            {"question": "구축 기간도 알려줘", "answer": _ANSWERS[2][1]},
        ],
        "sources": [_BUDGET, _PERIOD],
    },
    "sample-museum": {
        "last_time": _now - timedelta(days=1),
        "messages": [
            {
                "question": "나래재단 전시 안내 앱은 어떤 사업이야?",
                "answer": "전시 해설과 관람 동선을 안내하는 모바일 앱을 만드는 사업입니다. [S1]",
            }
        ],
        "sources": [_OVERVIEW],
    },
}


def list_rooms() -> list[dict]:
    """대화방의 ID, 제목, 마지막 시각을 최신순으로 돌려준다."""
    rooms = [
        {
            "thread_id": thread_id,
            "title": room["messages"][0]["question"],
            "last_time": room["last_time"],
        }
        for thread_id, room in _rooms.items()
    ]
    return sorted(rooms, key=lambda room: room["last_time"], reverse=True)


def load_conversation(thread_id: str) -> tuple[list[dict], list[dict]]:
    """대화방의 메시지와 누적 출처를 돌려준다. 없는 방이면 둘 다 비어 있다."""
    room = _rooms.get(thread_id, {"messages": [], "sources": []})
    return list(room["messages"]), sorted(
        room["sources"], key=lambda source: int(source["id"][1:])
    )


def ask(question: str, thread_id: str) -> None:
    """실제 에이전트처럼 잠시 기다린 뒤 정해 둔 답을 저장한다."""
    time.sleep(WAIT_SECONDS)
    if "오류" in question:
        raise RuntimeError("견본 오류")

    answer, source = "견본 데이터에는 이 질문의 답이 없습니다.", None
    for word, prepared, prepared_source in _ANSWERS:
        if word in question:
            answer, source = prepared, prepared_source
            break

    room = _rooms.setdefault(thread_id, {"messages": [], "sources": []})
    room["messages"].append({"question": question, "answer": answer})
    room["last_time"] = datetime.now(KST)
    if source and source["id"] not in {item["id"] for item in room["sources"]}:
        room["sources"].append(source)
