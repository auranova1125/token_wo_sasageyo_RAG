"""파싱 실행 범위·경로를 받아 공통 파이프라인을 실행한다."""

import argparse
import logging
from pathlib import Path

from dotenv import load_dotenv

from src.common.logging_utils import configure_logging, log_event

from .config import load_config
from .pipeline import run_pipeline

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "configs/parsing.yaml"
LOG_PATH = PROJECT_ROOT / "artifacts/logs/parsing.jsonl"


def main(argv: list[str] | None = None) -> int:
    """파싱 CLI를 실행하고 전체 성공은 0, 실패·중단은 1 또는 130을 반환한다."""
    parser = argparse.ArgumentParser(
        prog="python -m src.parsing",
        description="등록된 HWP·PDF를 문서별 JSON으로 파싱한다.",
    )
    parser.add_argument("document_id", nargs="*", help="처리할 문서 ID")
    parser.add_argument(
        "--all", action="store_true", help="입력 폴더의 전체 등록 문서 처리"
    )
    parser.add_argument("--input-dir", help="프로젝트 기준 원본 폴더 상대 경로")
    parser.add_argument("--output-dir", help="프로젝트 기준 JSON 출력 폴더 상대 경로")
    args = parser.parse_args(argv)
    if args.all and args.document_id:
        parser.error("--all과 문서 ID는 함께 지정할 수 없습니다.")
    if not args.all and not args.document_id:
        parser.error("처리할 문서 ID 또는 --all을 지정해야 합니다.")
    configure_logging(LOG_PATH, logger_name="src.parsing")
    try:
        load_dotenv(PROJECT_ROOT / ".env")
        config = load_config(
            CONFIG_PATH,
            project_root=PROJECT_ROOT,
            input_directory=args.input_dir,
            output_directory=args.output_dir,
        )
        result = run_pipeline(config, args.document_id, progress=print)
        print(
            f"파싱 완료: 성공 {result.succeeded}건 / 실패 {result.failed}건 / 건너뜀 {result.skipped}건"
        )
        if result.failed:
            return 1
        return 0
    except KeyboardInterrupt:
        print("\n파싱을 중단했습니다.")
        return 130
    except Exception as error:  # noqa: BLE001 - CLI 경계에서 오류를 기록하고 종료 코드로 전달한다.
        log_event(
            "src.parsing",
            "parsing_initialization_failed",
            level=logging.ERROR,
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
