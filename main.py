import logging
from pathlib import Path
from pprint import pprint

from src.data_pipeline.config import load_config as load_data_config
from src.data_pipeline.logging_utils import configure_logging, log_event
from src.data_pipeline.pipeline import run_pipeline as run_data_pipeline

PROJECT_ROOT = Path(__file__).resolve().parent
DATA_CONFIG_PATH = PROJECT_ROOT / "configs" / "data_pipeline.yaml"
DATA_LOG_PATH = PROJECT_ROOT / "artifacts" / "logs" / "data_pipeline.jsonl"


def prepare_data():
    configure_logging(DATA_LOG_PATH)
    try:
        config = load_data_config(DATA_CONFIG_PATH, project_root=PROJECT_ROOT)
    except Exception as error:
        log_event(
            "src.data_pipeline.config",
            "configuration_failed",
            level=logging.ERROR,
            config_path=DATA_CONFIG_PATH,
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        raise
    log_event(
        "src.data_pipeline.config", "configuration_loaded", config_path=DATA_CONFIG_PATH
    )
    return run_data_pipeline(config)


def main() -> None:
    result = prepare_data()
    # retriever
    # prompt
    # llm
    pprint(result)


if __name__ == "__main__":
    main()
