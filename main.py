from pathlib import Path
from pprint import pprint

from dotenv import load_dotenv

from src.data_pipeline.config import load_config as load_data_config
from src.data_pipeline.logging_utils import configure_logging
from src.data_pipeline.pipeline import run_pipeline as run_data_pipeline

PROJECT_ROOT = Path(__file__).resolve().parent
DATA_CONFIG_PATH = PROJECT_ROOT / "configs" / "data_pipeline.yaml"
DATA_LOG_PATH = PROJECT_ROOT / "artifacts" / "logs" / "data_pipeline.jsonl"


def prepare_data():
    configure_logging(DATA_LOG_PATH)
    config = load_data_config(DATA_CONFIG_PATH, project_root=PROJECT_ROOT)
    return run_data_pipeline(config)


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    result = prepare_data()
    # retriever
    # prompt
    # llm
    pprint(result)


if __name__ == "__main__":
    main()
