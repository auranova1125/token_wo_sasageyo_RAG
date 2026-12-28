from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

import yaml


@dataclass(frozen=True)
class EvaluationConfig:
    """평가 질문·RAG 설정·결과 저장 위치. 경로는 프로젝트 루트에서 해석한다."""

    project_root: Path
    questions_path: Path
    documents_directory: Path
    rag_config_path: Path
    output_directory: Path
    judge_model: str = "gpt-6-luna"


def load_config(path: str | Path, *, project_root: str | Path) -> EvaluationConfig:
    """configs 바로 아래의 YAML을 읽어 평가 설정을 반환한다.

    설정 위치와 프로젝트 기준 상대 경로를 검사한다. 질문·RAG 설정의 내용은
    각 로더에서 검증하며, 이 함수는 API 호출이나 결과 폴더 생성을 하지 않는다.
    """
    project_root = Path(project_root).resolve()
    config_path = Path(path)
    if not config_path.is_absolute():
        config_path = project_root / config_path
    config_path = config_path.resolve()
    if config_path.parent != project_root / "configs":
        raise ValueError(
            "평가 설정 파일은 프로젝트 루트의 configs 바로 아래에 있어야 합니다."
        )

    with config_path.open(encoding="utf-8") as file:
        data = yaml.safe_load(file)
    if not isinstance(data, dict):
        raise TypeError("평가 설정 파일은 YAML 객체 형식이어야 합니다.")

    paths = {}
    for field in (
        "questions_path",
        "documents_directory",
        "rag_config_path",
        "output_directory",
    ):
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"{field}에는 프로젝트 기준 상대 경로 문자열이 필요합니다."
            )
        relative_path = Path(value)
        if relative_path.is_absolute() or PureWindowsPath(value).drive:
            raise ValueError(f"{field}는 프로젝트 기준 상대 경로여야 합니다.")
        resolved = (project_root / relative_path).resolve()
        if not resolved.is_relative_to(project_root):
            raise ValueError(f"{field}가 프로젝트 루트 밖을 가리킵니다.")
        paths[field] = resolved

    judge_model = data.get("judge_model", "gpt-6-luna")
    if not isinstance(judge_model, str) or not judge_model.strip():
        raise ValueError("judge_model은 비어 있지 않은 문자열이어야 합니다.")
    return EvaluationConfig(project_root=project_root, judge_model=judge_model, **paths)
