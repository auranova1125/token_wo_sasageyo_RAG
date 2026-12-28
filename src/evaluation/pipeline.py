"""실험 실행과 저장 결과의 채점을 별도 진입점으로 연결한다."""

from pathlib import Path

from src.common.logging_utils import log_run
from src.rag.config import load_config as load_rag_config

from .config import EvaluationConfig
from .dataset import load_questions
from .execution import inspect_index, load_corpus, run_cases
from .results import create_experiment, load_runs, update_manifest


def run_experiment(config: EvaluationConfig, *, progress=None) -> Path:
    """질문·원본·DB를 확인한 뒤 RAG 결과를 새 실험 폴더에 저장하고 경로를 반환한다.

    질문별 오류는 계속 처리하며 초기화 실패·중단도 실험 상태에 기록한다.
    """
    questions = load_questions(
        config.questions_path, documents_directory=config.documents_directory
    )
    rag_config = load_rag_config(
        config.rag_config_path, project_root=config.project_root
    )
    documents = load_corpus(config.documents_directory)
    index = inspect_index(rag_config, documents)
    directory = create_experiment(config, rag_config, questions, documents, index)
    try:
        with log_run(__name__, "evaluation_experiment", experiment_id=directory.name):
            run_cases(questions, rag_config, directory, progress=progress)
    except KeyboardInterrupt:
        update_manifest(directory, status="interrupted")
        raise
    except Exception as error:
        update_manifest(
            directory, status="failed", error=f"{type(error).__name__}: {error}"
        )
        raise
    runs = load_runs(directory)
    update_manifest(
        directory,
        status="completed",
        succeeded=int(runs["status"].eq("completed").sum()),
        failed=int(runs["status"].eq("error").sum()),
    )
    return directory


def evaluate_experiment(experiment_directory: str | Path) -> Path:
    """저장된 실험의 검색 결과를 채점하고 평가 결과 디렉터리를 반환할 진입점.

    현재는 연결 순서만 정의한다. RAG를 다시 실행하지 않으며 자동 답변 평가도
    호출하지 않는다. 검색 채점을 구현하기 전에는 NotImplementedError로 알린다.
    """
    # 1. results.load_runs(experiment_directory): 당시 질문·정답 근거·실행 결과 읽기
    # 2. retrieval.evaluate_retrieval(runs): Hit@k·MRR@k·필수 근거 포함 여부 계산
    # 3. results.save_scores(...): 검색 평가 결과 저장 후 디렉터리 반환
    # 사람의 답변 검토와 모델을 호출하는 자동 답변 평가는 후속 단계에서 따로 연결
    raise NotImplementedError(
        "저장 결과 평가는 실행 결과 형식과 검색 평가 지표를 구현한 뒤 연결합니다."
    )
