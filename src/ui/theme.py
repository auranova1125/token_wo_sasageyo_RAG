"""채팅 화면에 쓰는 문구와 디자인 파일."""

import json
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote

ASSETS = Path(__file__).resolve().parent / "assets"
BACKGROUNDS = ASSETS / "backgrounds"

APP_TITLE = "RFP 조사 도우미"
NEW_CHAT = "새 채팅"
ROOMS = "최근 대화방"
HELLO = "제안요청서에서 궁금한 내용을 질문해 보세요"
ASK_HERE = "질문을 입력하세요"
# 답변 자리에서 차례로 바꿔 가며 보여준다.
WAITING = [
    "단서를 모으는 중...",
    "문서를 살펴보는 중...",
    "근거를 확인하는 중...",
]
WAITING_NOTE = "답변을 만들고 있어요. 잠시만 기다려 주세요."
FAILED = "오류로 인하여 벽 밖을 나가지 못함<br>잠시 후 다시 보내 주세요."

SOURCES = "출처"
FIND_SOURCE = "출처 검색"
FIND_HERE = "번호, 파일명, 위치"
NO_SOURCES = "아직 인용한 출처가 없습니다."
NO_MATCH = "검색 결과가 없습니다."
NO_POSITION = "문서 정보"
SOURCE_UNAVAILABLE = "이 출처의 원문을 확인할 수 없습니다."


def read_asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def list_backgrounds() -> list[Path]:
    return [
        path
        for path in BACKGROUNDS.iterdir()
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    ]


def pick_background(thread_id: str) -> Path | None:
    """방마다 배경 하나를 고른다. 같은 방은 앱을 다시 켜도 같은 배경이 나온다."""
    # 이미지를 더 넣어도, 새 이미지가 뽑힌 방 말고는 배경이 바뀌지 않는다.
    return max(
        list_backgrounds(),
        key=lambda path: sha256(f"{thread_id}/{path.name}".encode()).digest(),
        default=None,
    )


EMBLEM_SVG = read_asset("emblem.svg")
RIDER_SVG = read_asset("rider.svg")
CSS = read_asset("theme.css").replace(
    "LANDSCAPE", f"data:image/svg+xml,{quote(read_asset('landscape.svg'))}"
)
PAGE_JS = read_asset("page.js").replace(
    "WAITING_TEXTS", json.dumps(WAITING, ensure_ascii=False)
)
