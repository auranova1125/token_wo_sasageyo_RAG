import logging
import math
import re
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path

import yaml

from src.common.kure import KURE_MODEL
from src.common.logging_utils import log_event

from .table_chunking import MAX_CHARS


@dataclass(frozen=True)
class ChunkingConfig:
    chunk_size: int
    chunk_overlap: int
    table_max_chars: int | None = MAX_CHARS


@dataclass(frozen=True)
class EmbeddingConfig:
    model: str
    batch_size: int
    section_weight: float = 0.0  # 표·일정표·도식 벡터에 섞는 섹션 벡터의 비율
    device: str = "cpu"


@dataclass(frozen=True)
class StorageConfig:
    persist_directory: Path
    collection_name: str
    distance_metric: str = "cosine"


@dataclass(frozen=True)
class PipelineConfig:
    input_path: Path
    chunking: ChunkingConfig
    embedding: EmbeddingConfig
    storage: StorageConfig


def load_config(path: str | Path, *, project_root: str | Path) -> PipelineConfig:
    """configs 바로 아래 YAML을 읽고 경로·처리 옵션을 검증해 PipelineConfig를 반환한다.

    잘못된 설정은 로그 후 예외로 전달한다. 입력 JSON을 읽거나 DB·API를 열지는 않는다.
    """
    try:
        config = _load_config(path, project_root=project_root)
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


def _load_config(path: str | Path, *, project_root: str | Path) -> PipelineConfig:
    """YAML의 입력·청킹·임베딩·저장 설정을 검증하고 상대 경로를 해석한다."""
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
        raise TypeError("설정 파일은 YAML 객체 형식이어야 합니다.")

    input_path = Path(data["input_path"])

    if not input_path.is_absolute():
        input_path = (project_root / input_path).resolve()

    chunking = ChunkingConfig(**data["chunking"])
    limit = chunking.table_max_chars
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("table_max_chars는 양수 또는 null이어야 합니다.")

    if chunking.chunk_size <= 0:
        raise ValueError("chunk_size는 0보다 커야 합니다.")

    if not 0 <= chunking.chunk_overlap < chunking.chunk_size:
        raise ValueError("chunk_overlap은 0 이상, chunk_size 미만이어야 합니다.")

    embedding = EmbeddingConfig(**data["embedding"])
    if embedding.device not in ("cpu", "cuda") or (
        embedding.model != KURE_MODEL and embedding.device != "cpu"
    ):
        raise ValueError("KURE 적재 장치는 cpu 또는 cuda여야 합니다.")

    if embedding.batch_size <= 0:
        raise ValueError("embedding.batch_size는 0보다 커야 합니다.")
    weight = embedding.section_weight
    if type(weight) not in (int, float):
        raise TypeError("embedding.section_weight는 숫자여야 합니다.")
    if not math.isfinite(weight) or weight < 0:
        raise ValueError("embedding.section_weight는 0 이상이어야 합니다.")

    storage_data = data["storage"]
    if not isinstance(storage_data, dict):
        raise TypeError("storage 설정은 YAML 객체 형식이어야 합니다.")

    for field in ("persist_directory", "collection_name", "distance_metric"):
        value = storage_data[field]
        if not isinstance(value, str):
            raise TypeError(f"storage.{field}는 문자열이어야 합니다.")
        if not value.strip():
            raise ValueError(f"storage.{field}는 비어 있을 수 없습니다.")

    persist_directory = Path(storage_data["persist_directory"])
    if not persist_directory.is_absolute():
        persist_directory = project_root / persist_directory
    persist_directory = persist_directory.resolve()
    if persist_directory.exists() and not persist_directory.is_dir():
        raise ValueError(f"저장 경로가 디렉터리가 아닙니다: {persist_directory}")

    collection_name = storage_data["collection_name"]
    if (
        re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,510}[a-z0-9]", collection_name) is None
        or ".." in collection_name
    ):
        raise ValueError(
            "storage.collection_name은 3~512자이며 영문 소문자·숫자로 시작하고 끝나야 합니다. "
            "중간에는 영문 소문자·숫자·점·하이픈·밑줄을 허용하며 연속된 점은 사용할 수 없습니다."
        )
    try:
        ip_address(collection_name)
    except ValueError:
        pass
    else:
        raise ValueError("storage.collection_name에는 IP 주소를 사용할 수 없습니다.")

    distance_metric = storage_data["distance_metric"]
    if distance_metric not in {"cosine", "l2", "ip"}:
        raise ValueError("storage.distance_metric은 cosine, l2, ip 중 하나여야 합니다.")

    storage = StorageConfig(
        persist_directory=persist_directory,
        collection_name=collection_name,
        distance_metric=distance_metric,
    )

    return PipelineConfig(
        input_path=input_path,
        chunking=chunking,
        embedding=embedding,
        storage=storage,
    )
