"""질문별 실행·평가 기록을 실험 폴더에서 읽을 수 있는 Markdown으로 정리한다."""

from collections import Counter
from html import escape
from pathlib import Path

from .analysis import METRICS, evaluation_table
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
}


def _inline(text: str) -> str:
    """표 셀의 줄바꿈과 구분자, 원문에 들어 있는 HTML을 안전하게 표시한다."""
    return escape(text, quote=False).replace("|", "&#124;").replace("\n", "<br>")


def _summary(questions: list[dict], records: list[dict]) -> str:
    counts = Counter(record["status"] for record in records)
    counts["pending"] += len(questions) - len(records)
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
        f"실험 `{directory.parent.name}` · {_summary(questions, records)}",
        "",
        "[전체 실행 기록](answers.json)",
        "",
        "| 문항 | 상태 | 질문 | 소요 시간(초) | 토큰 |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    details = []
    for question in questions:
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
        details.append("</details>")
    path = directory / "answers.md"
    save_text(path, "\n".join(lines + details) + "\n")
    return path


def _metric_summary(records: list[dict]) -> list[str]:
    table = evaluation_table(records)
    lines = [
        "## 핵심 지표",
        "",
        "| 지표 | 평균 | 유효 문항 |",
        "| --- | ---: | ---: |",
    ]
    for key, label in METRICS.items():
        values = table[key].dropna()
        fmt = ".2f" if key in CRITERIA else ".1%"
        mean = format(values.mean(), fmt) if not values.empty else "—"
        lines.append(f"| {label} | {mean} | {len(values)} |")
    withheld = table.loc[
        table["observed_behavior"].eq("abstain") & table["behavior_match"].eq(False)
    ]
    recall = withheld["context_recall"]
    lines.extend(
        [
            "",
            (
                f"**기대 행동과 다른 보류 {len(withheld)}건** · 근거 없음 {recall.eq(0).sum()}건 · "
                f"일부 확보 {recall.between(0, 1, inclusive='neither').sum()}건 · "
                f"전체 확보 {recall.eq(1).sum()}건 · 미확인 {recall.isna().sum()}건"
            ),
            "",
        ]
    )
    return lines


def _evaluation_details(record: dict) -> list[str]:
    lines = []
    if record.get("error"):
        lines.extend(["**평가 상태**", "", escape(record["error"], quote=False), ""])
    judgment = record["judgment"]
    if judgment:
        lines.extend(
            [
                "**응답 행동 판정**",
                "",
                escape(judgment["behavior_reason"], quote=False),
                "",
                "| 항목 | 점수 | 판정 이유 | 근거 | 오류 유형 |",
                "| --- | ---: | --- | --- | --- |",
            ]
        )
        for item in judgment["criteria"]:
            score = item["score"] if item["score"] is not None else "미적용"
            evidence = "<br>".join(_inline(value) for value in item["evidence"]) or "—"
            issues = ", ".join(item["issues"]) or "—"
            lines.append(
                f"| {METRICS[item['criterion']]} | {score} | {_inline(item['reason'])} | {evidence} | {issues} |"
            )
        lines.append("")
    if record["evidence_groups"]:
        lines.extend(
            [
                "**필수 근거**",
                "",
                "| 근거 | 전달 여부 | 관련 출처 |",
                "| --- | --- | --- |",
            ]
        )
        for group in record["evidence_groups"]:
            covered = {True: "확보", False: "누락", None: "미확인"}[
                group["context_covered"]
            ]
            ids = ", ".join(group["relevant_source_ids"]) or "—"
            lines.append(f"| {_inline(group['description'])} | {covered} | {ids} |")
        lines.append("")
    lines.extend(
        [
            "**검색 결과**",
            "",
            "| k | Hit | MRR | 근거 충족률 | 누락 근거 |",
            "| ---: | --- | ---: | ---: | --- |",
        ]
    )
    for result in record["retrieval"]:
        hit = {True: "성공", False: "실패", None: "—"}[result["hit_at_k"]]
        mrr = result["mrr_at_k"]
        coverage = result["evidence_coverage_at_k"]
        missing = (
            "<br>".join(_inline(text) for text in result["missing_retrieval_groups"])
            or "—"
        )
        mrr_text = f"{mrr:.3f}" if mrr is not None else "—"
        lines.append(
            f"| {result['k']} | {hit} | {mrr_text} | "
            f"{format(coverage, '.0%') if coverage is not None else '—'} | {missing} |"
        )
    lines.append("")
    return lines


def write_evaluation_report(
    directory: Path,
    questions: list[dict],
    answers: dict[str, dict],
    records: list[dict],
) -> Path:
    """검색·컨텍스트·답변 평가를 한 문항씩 비교하는 보고서를 저장한다."""
    lines = [
        "# 평가 현황",
        "",
        f"실험 `{directory.parent.parent.name}` · 평가 `{directory.name}` · {_summary(questions, records)}",
        "",
        "[실험 답변](../../answers/answers.md) · [평가 기록](evaluations.json)",
        "",
        *_metric_summary(records),
        "## 문항별 결과",
        "",
        "| 문항 | 상태 | 리콜 | 프리시전 | 전체 확보 | 기대 행동 | 실제 행동 | 행동 일치 | 정확성 | 완전성 | 충실성 | 인용 |",
        "| --- | --- | ---: | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    details = []
    for question, record in zip(questions, records, strict=True):
        qid = question["question_id"]
        status = _STATUS[record["status"]]
        expected = " 또는 ".join(
            _BEHAVIOR[key] for key in question["expected_behaviors"]
        )
        judgment = record["judgment"] or {}
        observed = _BEHAVIOR.get(judgment.get("observed_behavior"), "—")
        scores = {
            item["criterion"]: item["score"] for item in judgment.get("criteria", [])
        }
        values = [
            str(scores[key])
            if scores.get(key) is not None
            else "미적용"
            if key in scores
            else "—"
            for key in CRITERIA
        ]
        recall, precision = [
            format(record[key], ".0%") if record[key] is not None else "—"
            for key in ("context_recall", "context_precision")
        ]
        covered = {True: "예", False: "아니요", None: "—"}[
            record["all_context_evidence"]
        ]
        match = {True: "일치", False: "불일치", None: "—"}[record["behavior_match"]]
        lines.append(
            f"| {qid} | {status} | {recall} | {precision} | {covered} | {expected} | {observed} | {match} | {' | '.join(values)} |"
        )
        details.extend(["", "<details>", f"<summary>{qid} · {status}</summary>"])
        details.extend(_answer_details(question, answers.get(qid, {})))
        details.extend(_evaluation_details(record))
        details.append("</details>")
    path = directory / "evaluations.md"
    save_text(path, "\n".join(lines + details) + "\n")
    return path
