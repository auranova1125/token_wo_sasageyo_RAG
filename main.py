import argparse
import logging
import sys
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from dotenv import load_dotenv
from prompt_toolkit import PromptSession

from src.agent.pipeline import open_agent, run_agent
from src.agent.state import AgentResult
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
    """에이전트는 표시용 답변과 직접 인용한 출처를 보여준다."""
    if isinstance(result, AgentResult):
        answer, sources = result.display_answer, result.display_sources
    else:
        answer, sources = result.answer, result.sources
    print(f"\n답변:\n{answer}")
    if not sources:
        return

    print("\n출처:")
    for source in sources:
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


def main(argv: list[str] | None = None) -> None:
    """독립 질문을 기본으로 처리하고 --agent에서 대화를 이어간다."""
    parser = argparse.ArgumentParser(description="RFP 문서 질의응답")
    parser.add_argument("--agent", action="store_true", help="대화형 에이전트 사용")
    parser.add_argument(
        "--local-vlm", action="store_true", help="로컬 Qwen과 KURE 사용"
    )
    parser.add_argument("--thread-id", help="다시 열 대화의 ID")
    args = parser.parse_args(argv or [])
    if args.thread_id is not None and (not args.agent or not args.thread_id.strip()):
        parser.error("--thread-id에는 --agent와 비어 있지 않은 대화 ID가 필요합니다.")
    thread_id = args.thread_id or uuid4().hex
    config_path = CONFIG_PATH
    if args.local_vlm:
        config_path = PROJECT_ROOT / "configs" / "rag_local_vlm.yaml"
    else:
        load_dotenv(PROJECT_ROOT / ".env", override=False)
    with ExitStack() as resources:
        try:
            configure_logging(LOG_PATH, logger_name="src" if args.agent else "src.rag")
            config = load_config(config_path, project_root=PROJECT_ROOT)
            if args.local_vlm and not config.generation.local_endpoint:
                raise ValueError("로컬 모델 주소가 설정되지 않았습니다.")
            if args.agent:
                agent = resources.enter_context(open_agent(config))
                if (
                    args.thread_id
                    and not agent.graph.get_state(
                        {"configurable": {"thread_id": thread_id}}
                    ).values
                ):
                    raise ValueError(f"해당 대화를 찾을 수 없습니다. {thread_id}")
            else:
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
            print(f"설정: {config_path}\n로그: {LOG_PATH}")
            raise SystemExit(1) from error

        print(f"로그 파일: {LOG_PATH}")
        if args.agent:
            print(f"대화 ID: {thread_id} | 새 대화: /new")
        else:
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
            if args.agent and question == "/new":
                thread_id = uuid4().hex
                print(f"대화 ID: {thread_id}")
                continue

            started = perf_counter()
            log_offset = LOG_PATH.stat().st_size if LOG_PATH.is_file() else 0
            try:
                if args.agent:
                    result = run_agent(question, agent, thread_id=thread_id)
                else:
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
    main(sys.argv[1:])
