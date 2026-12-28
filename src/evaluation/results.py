"""질문·원본·설정의 스냅샷과 실험별 실행·평가 결과를 보관한다."""

import hashlib
import json
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pandas as pd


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


def save_json(path: Path, value: Any) -> None:
    """JSON을 임시 파일에 기록한 뒤 교체한다. 다른 실험의 파일은 변경하지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(
            value, ensure_ascii=False, indent=2, allow_nan=False, default=_json_default
        )
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def load_json(path: str | Path) -> Any:
    """저장한 JSON 값을 읽는다. 파일·형식 오류는 호출자에게 전달한다."""
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def create_experiment(
    config, rag_config, questions: pd.DataFrame, documents: list[dict], index: dict
) -> Path:
    """고유 실험 폴더를 만들고 실제 질문·원본·설정·프롬프트 사본을 저장한다."""
    from src.rag.prompts import PROMPT_VERSION, SYSTEM_PROMPT

    identifier = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8]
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
            "schema_version": 1,
            "experiment_id": identifier,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "status": "running",
            "question_count": len(questions),
            "dataset_sha256": fingerprint(question_records),
            "corpus_sha256": fingerprint(
                {"documents": document_hashes, "images": image_hashes}
            ),
            "documents": document_hashes,
            "images": image_hashes,
            "settings": relative(settings),
            "prompt_version": PROMPT_VERSION,
            "system_prompt": SYSTEM_PROMPT,
            "index": index,
        },
    )
    return directory


def update_manifest(directory: Path, **fields: Any) -> None:
    """실험 요약 상태를 갱신한다. 개별 질문 결과는 별도 파일에 남는다."""
    path = directory / "manifest.json"
    save_json(path, load_json(path) | fields)


def save_case(directory: Path, ordinal: int, record: dict) -> None:
    """질문 순번 파일에 결과를 즉시 저장한다. 질문 ID를 경로로 사용하지 않는다."""
    save_json(directory / "runs" / f"{ordinal:04d}.json", record)


def load_runs(directory: str | Path) -> pd.DataFrame:
    """실험의 질문별 실행 기록을 읽는다. 실패 행도 유지한다."""
    files = sorted((Path(directory) / "runs").glob("*.json"))
    if not files:
        raise ValueError("실험에 저장된 질문 실행 결과가 없습니다.")
    return pd.DataFrame([load_json(path) for path in files])


def create_evaluation(directory: str | Path, kind: str) -> Path:
    """재채점 때도 이전 결과를 보존하는 고유 평가 디렉터리를 만든다."""
    identifier = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8]
    target = Path(directory) / "evaluations" / f"{kind}_{identifier}"
    target.mkdir(parents=True, exist_ok=False)
    return target
