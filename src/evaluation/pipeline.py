from pathlib import Path

from .config import EvaluationConfig
from .dataset import load_questions


def run_experiment(config: EvaluationConfig) -> Path:
    """질문 세트로 RAG를 실행하고 결과를 보관할 실험 디렉터리를 반환할 진입점.

    현재는 질문 검증까지만 연결한다. 실행 결과 수집을 구현하기 전에는
    NotImplementedError로 알리며 API를 호출하거나 결과 파일을 만들지 않는다.
    """
    # 1. 질문과 정답 근거 검증
    questions = load_questions(
        config.questions_path, documents_directory=config.documents_directory
    )
    # 2. results.create_experiment(config): 실험 ID·설정·질문 사본 보관
    # 3. execution.run_cases(questions, config, experiment_directory):
    #    기존 RAG를 실행하고 검색 결과·실제 컨텍스트·답변을 질문별로 저장
    # 4. 실험 디렉터리 반환. 실행한 결과의 채점은 아래 진입점에서 별도로 수행
    raise NotImplementedError(
        f"평가 질문 {len(questions)}개를 검증했습니다. RAG 실행과 결과 저장은 다음 단계에서 연결합니다."
    )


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
