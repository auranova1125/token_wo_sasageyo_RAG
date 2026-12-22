from pathlib import Path

from dotenv import load_dotenv

# 후속 단계에서 구현한 모듈을 연결한다.
# from src.common.logging_utils import configure_logging
# from src.rag.config import load_config
# from src.rag.pipeline import build_rag_chain, run_rag

PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_ROOT / "configs" / "rag.yaml"
LOG_PATH = PROJECT_ROOT / "artifacts" / "logs" / "rag.jsonl"


def main() -> None:
    """질문을 독립적으로 처리하는 RAG 콘솔 진입점."""
    # 1. 실행 환경 준비
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    # 2. 로그·설정 준비 — 모듈 구현 후 연결할 의사코드
    # configure_logging(LOG_PATH, logger_name="src.rag")
    # config = load_config(CONFIG_PATH, project_root=PROJECT_ROOT)
    # chain = build_rag_chain(config)  # 질문 루프 밖에서 한 번만 구성

    print("RAG 질문 입력을 시작합니다. 현재는 질문 입출력 흐름만 구현되어 있습니다.")
    print("종료: 종료, exit, quit 또는 Ctrl+C / Ctrl+D")

    while True:
        # 3. 질문 입력. 대화 이력은 저장하지 않는다.
        try:
            question = input("\n질문> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n종료합니다.")
            break

        if question.casefold() in {"종료", "exit", "quit"}:
            print("종료합니다.")
            break
        if not question:
            continue

        # 4. 검색 → 컨텍스트 구성 → 답변 생성 — 후속 구현 의사코드
        # result = run_rag(question, chain)

        # 5. 답변·출처·필요한 실패 안내 출력 — 반환 형식 확정 후 연결
        # print(result.answer)
        # print(result.sources)
        print("RAG 파이프라인이 아직 연결되지 않아 답변을 생성할 수 없습니다.")


if __name__ == "__main__":
    main()
