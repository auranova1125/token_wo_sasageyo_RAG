"""저장한 검색 결과로 답변을 만들고 채점한다. 팀 평가 함수의 기록 형식을 그대로 쓴다.

프로젝트 루트에서 조건 이름을 주고 실행한다. 이미 끝난 조건은 건너뛴다.
    python notebooks/experiments/block_metadata/run_answers.py base visual_0.5
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import pandas as pd
from dotenv import load_dotenv

from src.common.logging_utils import configure_logging
from src.evaluation.config import load_config
from src.evaluation.dataset import load_questions
from src.evaluation.execution import load_corpus
from src.evaluation.pipeline import evaluate_experiment, run_prepared_experiment
from src.evaluation.results import load_json, save_json, update_manifest
from src.rag.config import load_config as load_rag_config

OUT = ROOT / "artifacts/experiments/block_metadata"


def main(names, suffix=""):
    load_dotenv(ROOT / ".env")
    config = load_config("configs/evaluation.yaml", project_root=ROOT)
    rag = load_rag_config(config.rag_config_path, project_root=ROOT)
    questions = load_questions(config.questions_path, documents_directory=config.documents_directory)
    documents = load_corpus(config.documents_directory)
    for name in names:
        record_path = OUT / "runs" / f"{name}{suffix}.json"
        record = load_json(record_path) if record_path.is_file() else {}
        if record.get("evaluation"):
            print(name, "이미 끝남", flush=True)
            continue
        # 여러 조건을 동시에 돌려도 섞이지 않도록 로그 파일을 조건마다 나눈다.
        configure_logging(ROOT / "artifacts/logs/block_metadata" / f"{name}{suffix}.jsonl", logger_name="src")
        search = load_json(OUT / "searches" / f"{name}.json")
        found = {row["question"]: pd.DataFrame(row["chunks"]) for row in search["questions"]}
        if set(found) != set(questions["question"]):
            raise ValueError(f"{name}: 저장한 검색 결과와 평가 질문이 다릅니다.")
        if "experiment" not in record:
            directory = run_prepared_experiment(
                config, rag, questions, documents, search["index"], retriever=found.__getitem__
            )
            update_manifest(directory, block_metadata_weighting=search["condition"])
            record = {**search["condition"], "experiment": directory.name}
            save_json(record_path, record)
        directory = config.output_directory / record["experiment"]
        evaluation = evaluate_experiment(directory)
        save_json(record_path, {**record, "evaluation": evaluation.name})
        print(name, directory.name, evaluation.name, flush=True)


if __name__ == "__main__":
    arguments = sys.argv[1:]
    # --again을 주면 같은 검색 결과로 답변과 채점을 한 번 더 해서 따로 저장한다.
    again = "--again" in arguments
    main([a for a in arguments if a != "--again"], suffix="_again" if again else "")
