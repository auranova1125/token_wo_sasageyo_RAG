"""파싱 설정을 읽고 프로젝트 기준 경로와 처리 옵션을 검증한다."""

import logging
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath

import yaml

from src.common.logging_utils import log_event

from .model_requests import MODEL


@dataclass(frozen=True)
class ParsingConfig:
    project_root: Path
    input_directory: Path
    output_directory: Path
    image_directory: Path
    metadata_path: Path
    headings: str = "llm"
    diagrams: bool = True
    captions: bool = True
    model: str = MODEL
    cache_directory: Path | None = None


def _project_path(value: str, root: Path) -> Path:
    """설정·인자의 프로젝트 상대 경로를 해석한다."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("경로는 비어 있지 않은 프로젝트 상대 경로여야 합니다.")
    path = Path(value)
    if path.is_absolute() or "\\" in value or PureWindowsPath(value).drive:
        raise ValueError(f"프로젝트 상대 경로가 아닙니다: {value}")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise ValueError(f"프로젝트 내부의 경로여야 합니다: {value}")
    return resolved


def validate_config(config: ParsingConfig) -> ParsingConfig:
    """입출력 경로의 겹침·존재 여부와 처리 옵션을 검사한다."""
    root = config.project_root.resolve()
    directories = (
        config.input_directory,
        config.output_directory,
        config.image_directory,
    ) + ((config.cache_directory,) if config.cache_directory is not None else ())
    for path in (*directories, config.metadata_path):
        if (
            not path.is_absolute()
            or not path.resolve().is_relative_to(root)
            or path.resolve() == root
        ):
            raise ValueError(f"프로젝트 내부 절대 경로로 해석되어야 합니다: {path}")
    for index, path in enumerate(directories):
        if path.exists() and not path.is_dir():
            raise ValueError(f"디렉터리 경로가 아닙니다: {path}")
        for other in directories[index + 1 :]:
            if path.is_relative_to(other) or other.is_relative_to(path):
                raise ValueError("입력·출력·이미지 디렉터리는 서로 겹칠 수 없습니다.")
    if not config.input_directory.is_dir():
        raise FileNotFoundError(f"원본 디렉터리가 없습니다: {config.input_directory}")
    if not config.metadata_path.is_file():
        raise FileNotFoundError(f"메타데이터 CSV가 없습니다: {config.metadata_path}")
    if config.headings not in {"llm", "rule"}:
        raise ValueError("headings는 llm 또는 rule이어야 합니다.")
    if type(config.diagrams) is not bool:
        raise TypeError("diagrams는 bool이어야 합니다.")
    if type(config.captions) is not bool:
        raise TypeError("captions는 bool이어야 합니다.")
    if not isinstance(config.model, str) or not config.model.strip():
        raise ValueError("model은 비어 있지 않은 문자열이어야 합니다.")
    if config.model == "gpt-6.1-terra":
        protected = (
            root / "data/parsed",
            root / "data/images",
            root / "data/processed/llm_sections",
        )
        targets = (
            config.output_directory,
            config.image_directory,
            config.cache_directory,
        )
        if config.cache_directory is None:
            raise ValueError("Terra 파싱에는 별도의 캐시 경로가 필요합니다.")
        for target in targets:
            for previous in protected:
                target = target.resolve()
                previous = previous.resolve()
                if target.is_relative_to(previous) or previous.is_relative_to(target):
                    raise ValueError("Terra 저장 경로가 기존 파싱 경로와 겹칩니다.")
    return config


def load_config(
    path: str | Path,
    *,
    project_root: str | Path,
    input_directory: str | None = None,
    output_directory: str | None = None,
) -> ParsingConfig:
    """설정을 읽어 검증하고 성공·실패를 공통 로그로 기록한다."""
    try:
        config = _load_config(
            path,
            project_root=project_root,
            input_directory=input_directory,
            output_directory=output_directory,
        )
    except Exception as error:
        log_event(
            __name__,
            "configuration_failed",
            level=logging.ERROR,
            config_path=Path(path),
            reason=f"{type(error).__name__}: {error}",
            exc_info=True,
        )
        raise
    log_event(__name__, "configuration_loaded", config_path=Path(path))
    return config


def _load_config(
    path: str | Path,
    *,
    project_root: str | Path,
    input_directory: str | None = None,
    output_directory: str | None = None,
) -> ParsingConfig:
    """configs 바로 아래 YAML을 읽고 선택적인 CLI 경로를 적용한다."""
    root = Path(project_root).resolve()
    path = Path(path).resolve()
    if path.parent != root / "configs":
        raise ValueError("설정 파일은 프로젝트의 configs 바로 아래에 있어야 합니다.")
    with path.open(encoding="utf-8") as file:
        data = yaml.safe_load(file)
    if not isinstance(data, dict):
        raise TypeError("파싱 설정은 YAML 객체여야 합니다.")
    config = ParsingConfig(
        project_root=root,
        input_directory=_project_path(data["input_directory"], root),
        output_directory=_project_path(data["output_directory"], root),
        image_directory=_project_path(data["image_directory"], root),
        metadata_path=_project_path(data["metadata_path"], root),
        headings=data["headings"],
        diagrams=data["diagrams"],
        captions=data.get("captions", True),
        model=data.get("model", MODEL),
        cache_directory=(
            _project_path(data["cache_directory"], root)
            if data.get("cache_directory") is not None
            else None
        ),
    )
    if input_directory is not None:
        config = replace(config, input_directory=_project_path(input_directory, root))
    if output_directory is not None:
        config = replace(config, output_directory=_project_path(output_directory, root))
    return validate_config(config)
