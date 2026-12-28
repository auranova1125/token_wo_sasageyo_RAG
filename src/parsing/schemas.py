"""파싱 내부 입력과 실행 진입점에 반환할 결과 형식."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.common.schemas import DocumentMetadata

type ExtractedBlock = dict[str, Any]
type DocumentSource = tuple[Path, str, DocumentMetadata]


@dataclass(frozen=True)
class ParsingResult:
    """실행 진입점에 반환하는 저장 경로와 처리 건수."""

    output_directory: Path
    succeeded: int
    failed: int
    skipped: int
