import logging
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

import yaml

from src.common.logging_utils import log_event
from src.common.schemas import DocumentMetadata

from .prompts import ANSWER_PROMPTS, PROMPT_VERSION

RERANK_FINAL_K = 10


@dataclass(frozen=True)
class RetrievalConfig:
    """기존 Chroma 컬렉션과 같은 임베딩 모델·거리 기준을 사용하는 검색 설정."""

    persist_directory: Path
    collection_name: str
    embedding_model: str
    top_k: int
    distance_metric: str = "cosine"
    multi_query: bool = False
    rerank: bool = False
    guided_search: bool = False
    rerank_types: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContextConfig:
    """답변에 제공할 문서 필드와 프로젝트 기준 상대 이미지 디렉터리."""

    metadata_fields: tuple[str, ...]
    image_directory: Path


@dataclass(frozen=True)
class GenerationConfig:
    """답변 모델과 선택적인 로컬 vLLM 주소."""

    model: str
    prompt_version: str = PROMPT_VERSION
    citation_review: bool = False
    local_endpoint: str | None = None


@dataclass(frozen=True)
class MetadataFilterConfig:
    """검색 전에 문서를 고르는 필터. 끄면 전체 문서에서 검색한다."""

    enabled: bool
    model: str
    documents_directory: Path


@dataclass(frozen=True)
class RagConfig:
    """검색·컨텍스트·생성 모듈이 공유하는 검증 완료 설정."""

    project_root: Path
    retrieval: RetrievalConfig
    context: ContextConfig
    generation: GenerationConfig
    metadata_filter: MetadataFilterConfig | None = None


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name)
    if not isinstance(value, dict):
        raise TypeError(f"{name} 설정은 YAML 객체 형식이어야 합니다.")
    return value


def _required_text(section: dict[str, Any], field: str, *, name: str) -> str:
    value = section.get(field)
    if not isinstance(value, str):
        raise TypeError(f"{name}.{field}는 문자열이어야 합니다.")
    if not value.strip():
        raise ValueError(f"{name}.{field}는 비어 있을 수 없습니다.")
    return value


def _metadata_filter(
    data: dict[str, Any], project_root: Path
) -> MetadataFilterConfig | None:
    """설정에 metadata_filter가 없으면 필터를 쓰지 않는다."""
    if "metadata_filter" not in data:
        return None
    name = "metadata_filter"
    section = _section(data, name)
    enabled = section.get("enabled")
    if type(enabled) is not bool:
        raise TypeError("metadata_filter.enabled는 true 또는 false여야 합니다.")
    return MetadataFilterConfig(
        enabled=enabled,
        model=_required_text(section, "model", name=name),
        documents_directory=(
            project_root / _required_text(section, "documents_directory", name=name)
        ).resolve(),
    )


def load_config(path: str | Path, *, project_root: str | Path) -> RagConfig:
    """프로젝트의 configs 바로 아래 YAML을 읽어 RagConfig를 반환한다.

    경로·필수 필드·값이 잘못되면 로그를 남기고 예외를 전달한다. DB·API는 열지 않는다.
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


def _load_config(path: str | Path, *, project_root: str | Path) -> RagConfig:
    """configs 바로 아래의 설정을 읽는다. DB·모델은 초기화하지 않는다."""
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

    retrieval = _section(data, "retrieval")
    persist_directory = Path(
        _required_text(retrieval, "persist_directory", name="retrieval")
    )
    if not persist_directory.is_absolute():
        persist_directory = project_root / persist_directory
    persist_directory = persist_directory.resolve()
    if persist_directory.exists() and not persist_directory.is_dir():
        raise ValueError(f"저장 경로가 디렉터리가 아닙니다: {persist_directory}")

    top_k = retrieval.get("top_k")
    if type(top_k) is not int:
        raise TypeError("retrieval.top_k는 정수여야 합니다.")
    if top_k <= 0:
        raise ValueError("retrieval.top_k는 0보다 커야 합니다.")
    multi_query = retrieval.get("multi_query", False)
    if type(multi_query) is not bool:
        raise TypeError("retrieval.multi_query는 true 또는 false여야 합니다.")
    rerank = retrieval.get("rerank", False)
    if type(rerank) is not bool:
        raise TypeError("retrieval.rerank는 true 또는 false여야 합니다.")
    if rerank and (not multi_query or top_k != RERANK_FINAL_K):
        raise ValueError(
            f"v4 리랭킹은 retrieval.multi_query=true, top_k={RERANK_FINAL_K}이 필요합니다."
        )

    rerank_types = retrieval.get("rerank_types", [])
    if not isinstance(rerank_types, list):
        raise TypeError("retrieval.rerank_types는 유형 목록이어야 합니다.")
    supported = ("schedule", "diagram", "table")
    if any(kind not in supported for kind in rerank_types):
        raise ValueError(
            "retrieval.rerank_types에는 schedule, diagram, table을 지정하세요."
        )
    if rerank_types and not rerank:
        raise ValueError("유형별 후보 보강에는 retrieval.rerank=true가 필요합니다.")

    distance_metric = _required_text(retrieval, "distance_metric", name="retrieval")
    if distance_metric not in {"cosine", "l2", "ip"}:
        raise ValueError(
            "retrieval.distance_metric은 cosine, l2, ip 중 하나여야 합니다."
        )
    guided_search = retrieval.get("guided_search", False)
    if type(guided_search) is not bool:
        raise TypeError("retrieval.guided_search는 true 또는 false여야 합니다.")
    # multi_query를 끄면 단일 검색을 쓰므로 guided_search도 적용하지 않는다.
    if guided_search and multi_query and distance_metric != "cosine":
        raise ValueError(
            "guided_search는 retrieval.distance_metric=cosine이 필요합니다."
        )

    context = _section(data, "context")
    image_directory = Path(_required_text(context, "image_directory", name="context"))
    if image_directory.is_absolute() or PureWindowsPath(str(image_directory)).drive:
        raise ValueError(
            "context.image_directory는 프로젝트 기준 상대 경로여야 합니다."
        )
    image_path = (project_root / image_directory).resolve()
    if not image_path.is_relative_to(project_root):
        raise ValueError("context.image_directory가 프로젝트 루트 밖을 가리킵니다.")
    if image_path.exists() and not image_path.is_dir():
        raise ValueError("context.image_directory는 디렉터리 경로여야 합니다.")
    metadata_fields = context.get("metadata_fields")
    if not isinstance(metadata_fields, list) or not all(
        isinstance(field, str) for field in metadata_fields
    ):
        raise TypeError("context.metadata_fields는 문자열 목록이어야 합니다.")
    if not metadata_fields:
        raise ValueError("context.metadata_fields는 비어 있을 수 없습니다.")
    unknown_fields = set(metadata_fields) - DocumentMetadata.__annotations__.keys()
    if unknown_fields:
        raise ValueError(f"알 수 없는 메타데이터 필드: {sorted(unknown_fields)}")
    if len(metadata_fields) != len(set(metadata_fields)):
        raise ValueError("context.metadata_fields에 중복 필드를 지정할 수 없습니다.")

    generation = _section(data, "generation")
    endpoint = generation.get("local_endpoint")
    if endpoint is not None:
        from src.common.kure import KURE_MODEL
        from src.common.local_vlm import QWEN_MODEL, validate_endpoint

        if not isinstance(endpoint, str):
            raise ValueError("generation.local_endpoint는 문자열이어야 합니다.")
        endpoint = validate_endpoint(endpoint)
        if (
            generation.get("model") != QWEN_MODEL
            or data.get("metadata_filter", {}).get("model") != QWEN_MODEL
        ):
            raise ValueError(
                "로컬 생성과 메타데이터 필터에 같은 Qwen 모델이 필요합니다."
            )
        if retrieval.get("embedding_model") != KURE_MODEL:
            raise ValueError("로컬 생성에는 KURE 임베딩을 사용해야 합니다.")
    prompt_version = generation.get("prompt_version", PROMPT_VERSION)
    if not isinstance(prompt_version, str) or prompt_version not in ANSWER_PROMPTS:
        raise ValueError(
            f"generation.prompt_version은 {list(ANSWER_PROMPTS)} 중 하나여야 합니다."
        )
    citation_review = generation.get("citation_review", False)
    if type(citation_review) is not bool:
        raise TypeError("generation.citation_review는 true 또는 false여야 합니다.")
    return RagConfig(
        project_root=project_root,
        retrieval=RetrievalConfig(
            persist_directory=persist_directory,
            collection_name=_required_text(
                retrieval, "collection_name", name="retrieval"
            ),
            embedding_model=_required_text(
                retrieval, "embedding_model", name="retrieval"
            ),
            top_k=top_k,
            distance_metric=distance_metric,
            multi_query=multi_query,
            rerank=rerank,
            guided_search=guided_search,
            rerank_types=tuple(kind for kind in supported if kind in rerank_types),
        ),
        context=ContextConfig(
            metadata_fields=tuple(metadata_fields), image_directory=image_directory
        ),
        generation=GenerationConfig(
            model=_required_text(generation, "model", name="generation"),
            prompt_version=prompt_version,
            citation_review=citation_review,
            local_endpoint=endpoint,
        ),
        metadata_filter=_metadata_filter(data, project_root),
    )
