from pathlib import Path
from pprint import pprint

from dotenv import load_dotenv

from src.common.logging_utils import configure_logging

from .config import load_config
from .pipeline import run_pipeline
from .schemas import PipelineResult

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "configs" / "data_pipeline.yaml"
LOG_PATH = PROJECT_ROOT / "artifacts" / "logs" / "data_pipeline.jsonl"


def prepare_data() -> PipelineResult:
    """로그 출력을 설정하고 데이터 준비를 한 번 실행한다."""
    configure_logging(LOG_PATH, logger_name="src.data_pipeline")
    print(f"로그 파일: {LOG_PATH}")
    config = load_config(CONFIG_PATH, project_root=PROJECT_ROOT)
    return run_pipeline(config)


def main() -> None:
    """환경변수를 읽고 데이터 준비를 한 번 실행해 결과를 출력하는 CLI 진입점."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    pprint(prepare_data())


if __name__ == "__main__":
    main()
