from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ChunkingConfig:
    chunk_size: int
    chunk_overlap: int


@dataclass(frozen=True)
class PipelineConfig:
    input_path: Path
    chunking: ChunkingConfig


def load_config(path: str | Path, *, project_root: str | Path) -> PipelineConfig:
    project_root = Path(project_root).resolve()
    config_path = Path(path).resolve()
    expected_directory = project_root / "configs"

    if config_path.parent != expected_directory:
        raise ValueError(
            f"설정 파일은 {expected_directory} 바로 아래에 있어야 합니다. "
            f"전달된 경로: {config_path}"
        )

    if not config_path.is_file():
        raise FileNotFoundError(f"설정 파일을 찾을 수 없습니다: {config_path}")

    with config_path.open(encoding="utf-8") as file:
        data = yaml.safe_load(file)

    if not isinstance(data, dict):
        raise ValueError("설정 파일은 YAML 객체 형식이어야 합니다.")

    chunking = ChunkingConfig(**data["chunking"])

    if chunking.chunk_size <= 0:
        raise ValueError("chunk_size는 0보다 커야 합니다.")

    if not 0 <= chunking.chunk_overlap < chunking.chunk_size:
        raise ValueError("chunk_overlap은 0 이상, chunk_size 미만이어야 합니다.")

    input_path = Path(data["input_path"])

    if not input_path.is_absolute():
        input_path = (project_root / input_path).resolve()

    return PipelineConfig(
        input_path=input_path,
        chunking=chunking,
    )
