import logging
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter

from dotenv import load_dotenv
from prompt_toolkit import PromptSession

from src.common.logging_utils import (
    configure_logging,
    format_run_summary,
    log_event,
    read_logs,
)
from src.rag.config import load_config
from src.rag.pipeline import open_rag_chain, run_rag
from src.rag.schemas import RagResult

PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_ROOT / "configs" / "rag.yaml"
LOG_PATH = PROJECT_ROOT / "artifacts" / "logs" / "rag.jsonl"


def print_result(result: RagResult) -> None:
    """답변과 모델에 제공한 전체 근거의 출처를 표시한다."""
    print(f"\n답변:\n{result.answer}")
    if not result.sources:
        return

    print("\n제공한 근거의 출처:")
    for source in result.sources:
        details = [
            f"[{source['citation_id']}] 문서 {source['document_id']}",
            f"원본: {source['source_path']}",
        ]
        if source.get("block_id"):
            details.append(f"블록: {source['block_id']}")
        position = source.get("position") or {}
        if position.get("section"):
            details.append(f"절: {position['section']}")
        page_start = position.get("page_start")
        page_end = position.get("page_end")
        if page_start is not None:
            pages = str(page_start)
            if page_end is not None and page_end != page_start:
                pages += f"~{page_end}"
            details.append(f"페이지: {pages}")
        elif page_end is not None:
            details.append(f"페이지 끝: {page_end}")
        if source.get("image_path"):
            details.append(f"이미지: {source['image_path']}")
        print(" | ".join(details))


def main() -> None:
    """질문을 독립적으로 처리하는 RAG 콘솔 진입점."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    with ExitStack() as resources:
        try:
            configure_logging(LOG_PATH, logger_name="src.rag")
            config = load_config(CONFIG_PATH, project_root=PROJECT_ROOT)
            chain = resources.enter_context(open_rag_chain(config))
        except Exception as error:
            log_event(
                "src.rag.cli",
                "rag_initialization_failed",
                level=logging.ERROR,
                reason=f"{type(error).__name__}: {error}",
                exc_info=True,
            )
            print(f"RAG 초기화에 실패했습니다: {error}")
            print(f"설정: {CONFIG_PATH}\n로그: {LOG_PATH}")
            raise SystemExit(1) from error

        print(f"로그 파일: {LOG_PATH}")
        print("RAG 질문 입력을 시작합니다. 각 질문은 대화 이력 없이 처리합니다.")
        print("종료: 종료, exit, quit 또는 Ctrl+C / Ctrl+D")
        session = PromptSession()

        while True:
            try:
                question = session.prompt("\n질문> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n종료합니다.")
                break

            if question.casefold() in {"종료", "exit", "quit"}:
                print("종료합니다.")
                break
            if not question:
                continue

            started = perf_counter()
            log_offset = LOG_PATH.stat().st_size if LOG_PATH.is_file() else 0
            try:
                result = run_rag(question, chain)
                print_result(result)
            except KeyboardInterrupt:
                print("\n종료합니다.")
                break
            except Exception as error:  # noqa: BLE001 - 질문 실패를 기록하고 다음 질문을 받는다.
                print(f"질문 처리에 실패했습니다: {error}")
                print(f"로그를 확인하고 다음 질문을 입력해주세요: {LOG_PATH}")
                continue
            finally:
                elapsed = perf_counter() - started
                run_logs = read_logs(LOG_PATH, offset=log_offset)
                summary = {}
                if not run_logs.empty:
                    summary = run_logs.iloc[-1]
                print(f"\n{format_run_summary(summary, elapsed_seconds=elapsed)}")
                print("─" * 60)


if __name__ == "__main__":
    main()
