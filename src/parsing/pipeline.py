"""입력 탐색·문서 파싱·형식 검사·저장을 순서대로 연결한다."""

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from src.common.logging_utils import log_event, log_run
from src.data_pipeline.document_input import validate_document

from .config import ParsingConfig, validate_config
from .document_format import collect_document_errors
from .document_input import discover_documents
from .document_parser import parse_document
from .schemas import ParsingResult
from .storage import save_document


def run_pipeline(
    config: ParsingConfig,
    document_ids: Sequence[str] = (),
    *,
    progress: Callable[[str], None] | None = None,
) -> ParsingResult:
    """선택 문서를 처리하고 성공·실패·건너뜀 수를 반환한다. 문서별 오류는 기록 후 계속한다."""
    with log_run(__name__, "parsing_run"):
        validate_config(config)
        tasks, failed, skipped = discover_documents(config, document_ids)
        config.output_directory.mkdir(parents=True, exist_ok=True)
        succeeded = 0
        for index, (path, did, metadata) in enumerate(tasks, 1):
            stage = "parsing"
            try:
                # PDF 기존 결과를 사전 승인 없이 덮어쓰지 않는다.
                if path.suffix.lower() == ".pdf" and (
                    (config.output_directory / f"{did}.json").exists()
                    or (config.image_directory / did).exists()
                ):
                    raise FileExistsError(f"기존 PDF 결과가 있습니다: {did}")
                pdf_log = []
                with TemporaryDirectory(
                    prefix=f".{did}-", dir=config.output_directory
                ) as temp:
                    work = Path(temp)
                    document = parse_document(
                        path,
                        did,
                        metadata,
                        project_root=config.project_root,
                        image_root=work / "images",
                        image_reference_root=config.image_directory,
                        headings=config.headings,
                        diagrams=config.diagrams,
                        captions=config.captions,
                        pdf_log=pdf_log,
                    )
                    stage = "validation"
                    if document["document_id"] != did:
                        raise ValueError(
                            "파싱 결과의 document_id가 처리 대상과 다릅니다."
                        )
                    errors = collect_document_errors(
                        document, image_directory=work / "images" / did
                    )
                    if path.suffix.lower() == ".pdf":
                        validate_document(document)
                    if errors:
                        raise ValueError("; ".join(errors))
                    stage = "saving"
                    staged_json = work / f"{did}.json"
                    save_document(document, work / "images" / did, staged_json, config)
                succeeded += 1
                for item in pdf_log:
                    log_event(__name__, "pdf_review_needed", document_id=did,
                              candidate_id=item.get("candidate"), page=item.get("page"),
                              block=item.get("block"), reason=item.get("reason", "부분 겹침 검토"))
                log_event(
                    __name__,
                    "parsing_document_completed",
                    document_id=did,
                    source_path=path,
                    block_count=len(document["blocks"]),
                    pdf_review_count=len(pdf_log),
                )
                status = "완료"
            except Exception as error:  # noqa: BLE001 - 문서별 실패를 격리하고 다음 문서를 처리한다.
                failed += 1
                log_event(
                    __name__,
                    "parsing_document_failed",
                    level=logging.ERROR,
                    source_path=path,
                    document_id=did,
                    stage=stage,
                    reason=f"{type(error).__name__}: {error}",
                    exc_info=True,
                )
                status = "실패"
            if progress is not None:
                progress(f"[{index}/{len(tasks)}] {did}: {status}")
        log_event(
            __name__,
            "parsing_summary",
            succeeded=succeeded,
            failed=failed,
            skipped=skipped,
            output_directory=config.output_directory,
        )
        return ParsingResult(config.output_directory, succeeded, failed, skipped)
