"""실험 실행과 저장 결과의 채점을 별도 진입점으로 연결한다."""

from pathlib import Path

from src.common.logging_utils import log_event
from src.rag.config import load_config as load_rag_config

from .config import EvaluationConfig
from .dataset import load_questions
from .execution import inspect_index, load_corpus, run_cases
from .results import create_experiment, load_answers, update_manifest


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
    log_event(__name__, "evaluation_experiment_started", experiment_id=directory.name)
    try:
        run_cases(questions, rag_config, directory, progress=progress)
    except KeyboardInterrupt:
        update_manifest(directory, status="interrupted")
        raise
    except Exception as error:
        update_manifest(
            directory, status="failed", error=f"{type(error).__name__}: {error}"
        )
        raise
    runs = load_answers(directory)
    update_manifest(
        directory,
        status="completed",
        succeeded=int(runs["status"].eq("completed").sum()),
        failed=int(runs["status"].eq("error").sum()),
    )
    log_event(__name__, "evaluation_experiment_completed", experiment_id=directory.name)
    return directory


def evaluate_experiment(
    experiment_directory: str | Path, *, ks: tuple[int, ...] | None = None
) -> Path:
    """저장된 실험의 검색·컨텍스트 근거를 채점하고 새 평가 폴더를 반환한다.

    RAG·API를 호출하지 않는다. 기본 k는 1·3·실제 검색 개수 중 가능한 값이다.
    """
    from .results import create_evaluation, frame_records, load_snapshot, save_json
    from .retrieval import evaluate_retrieval

    manifest, questions, runs, documents = load_snapshot(experiment_directory)
    top_k = manifest["settings"]["rag"]["retrieval"]["top_k"]
    if ks is None:
        ks = tuple(sorted({min(1, top_k), min(3, top_k), top_k}))
    if not ks or any(type(k) is not int or not 1 <= k <= top_k for k in ks):
        raise ValueError("k는 실제 검색 개수 이하의 양의 정수여야 합니다.")
    cases, groups = evaluate_retrieval(
        questions, runs, documents, ks=tuple(sorted(set(ks)))
    )
    directory = create_evaluation(experiment_directory, "retrieval")
    save_json(
        directory / "manifest.json",
        {
            "experiment_id": manifest["experiment_id"],
            "dataset_sha256": manifest["dataset_sha256"],
            "corpus_sha256": manifest["corpus_sha256"],
            "kind": "retrieval",
            "ks": ks,
        },
    )
    save_json(directory / "cases.json", frame_records(cases))
    save_json(directory / "groups.json", frame_records(groups))
    return directory
