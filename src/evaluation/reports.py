"""질문별 실행·자동 채점 기록을 실험 폴더에서 읽을 수 있는 Markdown으로 정리한다."""

from collections import Counter
from html import escape
from pathlib import Path

from .results import save_text
from .schemas import CRITERIA

_STATUS = {
    "completed": "완료",
    "error": "오류",
    "interrupted": "중단",
    "skipped": "건너뜀",
    "pending": "미실행",
}
_BEHAVIOR = {
    "answer": "답변",
    "abstain": "보류",
    "clarify": "확인 질문",
    "other": "기타",
}
_CRITERIA = {
    "accuracy": "정확성",
    "completeness": "완전성",
    "faithfulness": "근거 충실성",
    "citations": "인용",
    "behavior": "응답 행동",
}


def _inline(text: str) -> str:
    """표 셀의 줄바꿈과 구분자, 원문에 들어 있는 HTML을 안전하게 표시한다."""
    return escape(text, quote=False).replace("|", "&#124;").replace("\n", "<br>")


def _summary(questions: list[dict], records: list[dict]) -> str:
    counts = Counter(record["status"] for record in records)
    counts["pending"] = len(questions) - len(records)
    parts = [f"전체 {len(questions)}건"]
    parts.extend(
        f"{label} {counts[key]}건" for key, label in _STATUS.items() if counts[key]
    )
    return " · ".join(parts)


def _answer_details(question: dict, run: dict) -> list[str]:
    lines = ["", "**질문**", "", escape(question["question"], quote=False), ""]
    if question.get("reference_answer"):
        lines.extend(
            ["**기대 답변**", "", escape(question["reference_answer"], quote=False), ""]
        )
    if run.get("answer"):
        lines.extend(["**실제 답변**", "", escape(run["answer"], quote=False), ""])
    if run.get("error"):
        error = run["error"]
        message = error.get("message", "") if isinstance(error, dict) else error
        lines.extend(["**실행 오류**", "", escape(message, quote=False), ""])
    return lines


def write_answer_report(
    directory: Path, questions: list[dict], records: list[dict]
) -> Path:
    """실험의 전체 문항과 실행 상태를 표시하고 답변·검색 출처를 펼쳐 볼 수 있게 한다."""
    by_id = {record["question_id"]: record for record in records}
    lines = [
        "# 답변 현황",
        "",
        f"실험 `{directory.name}` · {_summary(questions, records)}",
        "",
        "| 문항 | 상태 | 질문 | 소요 시간(초) | 토큰 |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    details = []
    for ordinal, question in enumerate(questions, 1):
        qid = question["question_id"]
        run = by_id.get(qid, {})
        status = _STATUS[run.get("status", "pending")]
        seconds = run.get("elapsed_seconds")
        tokens = run.get("total_tokens")
        duration = f"{seconds:.2f}" if seconds is not None else "—"
        usage = f"{tokens:,}" if tokens is not None else "—"
        if run.get("token_usage_complete") is False and tokens is not None:
            usage += " (일부)"
        lines.append(
            f"| {qid} | {status} | {_inline(question['question'])} | {duration} | {usage} |"
        )
        if not run:
            continue
        details.extend(["", "<details>", f"<summary>{qid} · {status}</summary>"])
        details.extend(_answer_details(question, run))
        sources = (run.get("context") or {}).get("sources", [])
        if sources:
            details.extend(["**전달된 출처**", ""])
            for source in sources:
                location = source.get("block_id", "문서 메타데이터")
                details.append(
                    f"- `{source['citation_id']}` · `{source['document_id']}` · `{location}`"
                )
            details.append("")
        details.extend([f"[실행 기록](runs/{ordinal:04d}.json)", "", "</details>"])
    path = directory / "answers.md"
    save_text(path, "\n".join(lines + details) + "\n")
    return path


def write_automatic_report(
    directory: Path, questions: list[dict], runs: list[dict], records: list[dict]
) -> Path:
    """선택한 문항의 자동 평가 점수·판정 이유·근거를 답변과 함께 저장한다."""
    by_id = {record["question_id"]: record for record in records}
    run_by_id = {run["question_id"]: run for run in runs}
    labels = " | ".join(_CRITERIA[key] for key in CRITERIA)
    lines = [
        "# 자동 평가 현황",
        "",
        f"평가 `{directory.name}` · {_summary(questions, records)}",
        "",
        "[실험 답변](../../answers.md) · [자동 평가 기록](cases.json)",
        "",
        f"| 문항 | 상태 | 기대 행동 | 관찰 행동 | {labels} |",
        "| --- | --- | --- | --- |" + " ---: |" * len(CRITERIA),
    ]
    details = []
    for question in questions:
        qid = question["question_id"]
        record = by_id.get(qid, {})
        status = _STATUS[record.get("status", "pending")]
        expected = " 또는 ".join(
            _BEHAVIOR[key] for key in question["expected_behaviors"]
        )
        judgment = record.get("judgment") or {}
        observed = _BEHAVIOR.get(judgment.get("observed_behavior"), "—")
        criteria = {item["criterion"]: item for item in judgment.get("criteria", [])}
        values = (
            [
                str(criteria[key]["score"])
                if criteria[key]["score"] is not None
                else "미적용"
                for key in CRITERIA
            ]
            if criteria
            else ["—"] * len(CRITERIA)
        )
        lines.append(
            f"| {qid} | {status} | {expected} | {observed} | {' | '.join(values)} |"
        )
        if not record:
            continue
        details.extend(["", "<details>", f"<summary>{qid} · {status}</summary>"])
        details.extend(_answer_details(question, run_by_id.get(qid, {})))
        if record.get("error"):
            details.extend(
                ["**채점 상태**", "", escape(record["error"], quote=False), ""]
            )
        if criteria:
            details.extend(
                [
                    "| 항목 | 점수 | 판정 이유 | 근거 | 오류 유형 |",
                    "| --- | ---: | --- | --- | --- |",
                ]
            )
            for key, score in zip(CRITERIA, values, strict=True):
                item = criteria[key]
                reason = _inline(item["reason"])
                evidence = (
                    "<br>".join(_inline(value) for value in item["evidence"]) or "—"
                )
                issues = ", ".join(item["issues"]) or "—"
                details.append(
                    f"| {_CRITERIA[key]} | {score} | {reason} | {evidence} | {issues} |"
                )
            details.append("")
        details.append("</details>")
    path = directory / "automatic.md"
    save_text(path, "\n".join(lines + details) + "\n")
    return path
