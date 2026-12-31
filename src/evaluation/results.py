"""질문·원본·설정의 스냅샷과 실험별 실행·평가 결과를 보관한다."""

import hashlib
import json
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pandas as pd
import yaml

from src.common.logging_utils import KST


def resolve_index_path(project_root: Path, stored_path: str) -> Path:
    """과거 실행의 DB 경로를 현재 이름으로 연결하고 실험 전용 경로는 유지한다."""
    path = Path(stored_path)
    if path.parent == Path("data"):
        registry = project_root / "evaluation/experiment_versions.yaml"
        indexes = yaml.safe_load(registry.read_text(encoding="utf-8"))["indexes"]
        for name, settings in indexes.items():
            if path.name == settings["previous"]:
                return project_root / "data" / name
    return project_root / path


def _json_default(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"JSON으로 저장할 수 없는 값: {type(value).__name__}")


def canonical_json(value: Any) -> str:
    """스냅샷 비교용으로 키 순서와 공백을 고정한 JSON을 반환한다."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=_json_default,
    )


def fingerprint(value: Any) -> str:
    """질문·원본 스냅샷의 내용 식별값을 반환한다."""
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def save_text(path: Path, text: str) -> None:
    """실행 도중 열어도 완성된 파일만 보이도록 임시 파일을 교체한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def save_json(path: Path, value: Any) -> None:
    """실험 기록을 JSON으로 저장한다."""
    text = json.dumps(
        value, ensure_ascii=False, indent=2, allow_nan=False, default=_json_default
    )
    save_text(path, text + "\n")


def load_json(path: str | Path) -> Any:
    """저장한 JSON 값을 읽는다. 파일·형식 오류는 호출자에게 전달한다."""
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def create_experiment(
    config, rag_config, questions: pd.DataFrame, documents: list[dict], index: dict
) -> Path:
    """고유 실험 폴더를 만들고 실제 질문·원본·설정·프롬프트 사본을 저장한다."""
    from src.rag.citation_review import VERSION as REVIEW_VERSION
    from src.rag.prompts import ANSWER_PROMPTS

    created_at = datetime.now(KST)
    identifier = created_at.strftime("%y%m%d_%H%M") + "_" + uuid4().hex[:8]
    directory = config.output_directory / identifier
    directory.mkdir(parents=True, exist_ok=False)
    question_records = questions.to_dict(orient="records")
    document_hashes = {doc["document_id"]: fingerprint(doc) for doc in documents}
    image_hashes = {}
    for doc in documents:
        save_json(directory / "documents" / f"{doc['document_id']}.json", doc)
        for block in doc["blocks"]:
            if block["type"] != "image":
                continue
            relative = Path(doc["document_id"]) / block["content"]
            source = config.project_root / rag_config.context.image_directory / relative
            image_hashes[relative.as_posix()] = None
            if source.is_file():
                data = source.read_bytes()
                target = directory / "images" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                image_hashes[relative.as_posix()] = hashlib.sha256(data).hexdigest()
    save_json(directory / "questions.json", question_records)
    settings = {"evaluation": asdict(config), "rag": asdict(rag_config)}

    # 설정 경로는 프로젝트 기준으로 저장하며 환경변수·인증 정보는 포함하지 않는다.
    def relative(value):
        if isinstance(value, Path):
            if not value.is_absolute():
                return value.as_posix()
            if value == config.project_root:
                return "."
            return value.relative_to(config.project_root).as_posix()
        if isinstance(value, dict):
            return {key: relative(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [relative(item) for item in value]
        return value

    save_json(
        directory / "manifest.json",
        {
            "schema_version": 2,
            "experiment_id": identifier,
            "created_at": created_at.isoformat(timespec="seconds"),
            "status": "running",
            "question_count": len(questions),
            "dataset_sha256": fingerprint(question_records),
            "corpus_sha256": fingerprint(
                {"documents": document_hashes, "images": image_hashes}
            ),
            "documents": document_hashes,
            "images": image_hashes,
            "settings": relative(settings),
            "prompt_version": rag_config.generation.prompt_version,
            "system_prompt": ANSWER_PROMPTS[rag_config.generation.prompt_version],
            "citation_review_version": REVIEW_VERSION
            if rag_config.generation.citation_review
            else None,
            "index": index,
        },
    )
    return directory


def update_manifest(directory: Path, **fields: Any) -> None:
    """실험 요약 상태를 갱신한다. 질문별 답변과 평가는 별도 파일에 남는다."""
    path = directory / "manifest.json"
    save_json(path, load_json(path) | fields)


def load_answers(directory: str | Path) -> pd.DataFrame:
    """실험의 답변과 검색·컨텍스트 기록을 읽는다. 실패한 문항도 유지한다."""
    path = Path(directory) / "answers" / "answers.json"
    if not path.is_file() or not (records := load_json(path)):
        raise ValueError("실험에 저장된 질문 실행 결과가 없습니다.")
    return pd.DataFrame(records)


def create_evaluation(directory: str | Path) -> Path:
    """재채점 때도 이전 결과를 보존하는 고유 평가 디렉터리를 만든다."""
    identifier = uuid4().hex[:8]
    target = Path(directory) / "evaluations" / identifier
    target.mkdir(parents=True, exist_ok=False)
    return target


def frame_records(frame: pd.DataFrame) -> list[dict]:
    """DataFrame의 미적용·누락 수치를 JSON null로 보존하는 행 목록을 반환한다."""
    return frame.astype(object).where(pd.notna(frame), None).to_dict(orient="records")


def load_snapshot(directory: str | Path):
    """저장된 질문·원본을 검증하고 manifest·질문·실행·원본 DataFrame을 반환한다."""
    from .dataset import validate_questions
    from .execution import load_corpus

    directory = Path(directory)
    manifest = load_json(directory / "manifest.json")
    records = load_json(directory / "questions.json")
    if fingerprint(records) != manifest["dataset_sha256"]:
        raise ValueError("실험의 질문 스냅샷이 변경되었습니다.")
    questions = pd.DataFrame(validate_questions(records))
    docs = load_corpus(directory / "documents")
    if {doc["document_id"]: fingerprint(doc) for doc in docs} != manifest["documents"]:
        raise ValueError("실험의 원본 스냅샷이 변경되었습니다.")
    for relative, expected in manifest.get("images", {}).items():
        image_path = (directory / "images" / relative).resolve()
        if not image_path.is_relative_to((directory / "images").resolve()):
            raise ValueError("이미지 스냅샷 경로가 실험 폴더 밖을 가리킵니다.")
        actual = (
            hashlib.sha256(image_path.read_bytes()).hexdigest()
            if image_path.is_file()
            else None
        )
        if actual != expected:
            raise ValueError("실험의 이미지 스냅샷이 변경되었습니다.")
    runs = load_answers(directory)
    if runs["question_id"].duplicated().any() or not set(runs["question_id"]).issubset(
        questions["question_id"]
    ):
        raise ValueError("실행 결과의 질문 ID가 중복되었거나 질문 세트와 다릅니다.")
    originals = questions.set_index("question_id")["question"]
    if not runs["question"].eq(runs["question_id"].map(originals)).all():
        raise ValueError("실행 결과의 질문 원문이 스냅샷과 다릅니다.")
    return manifest, questions, runs, pd.DataFrame(docs).set_index("document_id")
