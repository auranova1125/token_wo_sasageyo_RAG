"""채팅 화면에 쓰는 문구와 정적 파일."""

from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"

APP_TITLE = "RFP 조사 도우미"
NEW_CHAT = "새 채팅"
ROOMS = "최근 대화방"
HELLO = "궁금한 사업의 이름과 함께 질문해 보세요"
ASK_HERE = "질문을 입력하세요"
WAITING = "단서를 모으는 중..."
FAILED = "오류로 인하여 벽 밖을 나가지 못함<br>잠시 후 다시 보내 주세요."

SOURCES = "출처"
FIND_SOURCE = "출처 검색"
FIND_HERE = "번호, 파일명, 위치"
NO_SOURCES = "아직 인용한 출처가 없습니다."
NO_MATCH = "검색 결과가 없습니다."
NO_POSITION = "문서 정보"

PAGE_JS = (ASSETS / "page.js").read_text(encoding="utf-8")
