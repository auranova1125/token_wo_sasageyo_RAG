"""질문별 실행·평가 기록을 실험 폴더에서 읽을 수 있는 Markdown으로 정리한다."""

import re
from collections import Counter
from html import escape
from pathlib import Path

import pandas as pd

from .analysis import METRICS, evaluation_table
from .report_sources import describe_sources, expected_sources, image_link
from .results import fingerprint, frame_records, load_json, load_snapshot, save_text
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
_CITATION = re.compile(
    r"(?<![A-Za-z0-9_])(?:\[([CD][0-9]+)\]|([CD][0-9]+))(?![A-Za-z0-9_])"
)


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


def _anchor(qid: str) -> str:
    """일반 문항 ID는 Markdown 제목으로, 특수 문자가 있는 ID는 안전한 앵커로 쓴다."""
    if re.fullmatch(r"[A-Za-z0-9_-]+", qid):
        return qid.lower()
    return "question-" + qid.encode().hex()


def _question_link(qid: str) -> str:
    return f"[{_inline(qid)}](#{_anchor(qid)})"


def _heading(qid: str, status: str) -> list[str]:
    title = qid if _anchor(qid) == qid.lower() else _anchor(qid)
    return [
        "",
        f"## {title}",
        "",
        f"**{status}** · [문항 목록으로 돌아가기](#문항-목록)",
        "",
    ]


def _citation_link(qid: str, cid: str, *, external: bool = False) -> str:
    path = "../../answers/answers.md" if external else ""
    return f"[{cid}]({path}#{_anchor(qid)}-{cid.lower()})"


def _source_label(qid: str, source: dict) -> str:
    label = _citation_link(qid, source["citation_id"], external=True)
    label += f" · {source['type']}"
    if source["rank"] is not None:
        label += f" · {source['rank']}위"
    return label


def _link_citations(
    text: str, qid: str, sources: dict, *, external: bool = False
) -> str:
    """실제 출처에 있는 인용 ID만 연결한다. C1, C10, D1을 구별한다."""

    def replace(match: re.Match) -> str:
        cid = match.group(1) or match.group(2)
        if cid not in sources:
            return match.group(0)
        return _citation_link(qid, cid, external=external)

    return _CITATION.sub(replace, text)


def _source_columns(directory: Path, row: dict) -> str:
    preview = _inline(row["preview"])
    if row.get("image") and (link := image_link(directory, *row["image"])):
        preview += f" · [원본 이미지]({link})"
    return f"{row['type']} | `{_inline(row['id'])}` | {_inline(row['location'])} | {preview}"


def _answer_sources(
    directory: Path,
    question: dict,
    run: dict,
    documents: pd.DataFrame,
    rows: list[dict],
) -> list[str]:
    lines = []
    expected = expected_sources(question, run, documents)
    if expected:
        lines.extend(
            [
                "**기대 근거와 확보 상태**",
                "",
                "| 필수 근거 | 출처 유형 | 문서·블록 ID | 위치·필드 | 정답 구절·값 | 검색 | 모델 전달 |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for row in expected:
            columns = _source_columns(directory, row)
            lines.append(
                f"| {_inline(row['label'])} | {columns} | {row['search']} | {row['delivery']} |"
            )
        lines.append("")
    elif "evidence_groups" in question:
        lines.extend(["**기대 근거** 지정된 근거 없음", ""])

    if rows:
        lines.extend(
            [
                "**검색 결과와 전달 출처**",
                "",
                "| 인용 ID | 검색 순위 | 출처 유형 | 문서·블록 ID | 위치 | 내용 미리보기 |",
                "| --- | ---: | --- | --- | --- | --- |",
            ]
        )
        for row in rows:
            cid = row["citation_id"]
            citation = (
                f'<a id="{_anchor(question["question_id"])}-{cid.lower()}"></a>{cid}'
                if cid
                else "미전달"
            )
            rank = (
                row.get("rank_label", f"{row['rank']}위")
                if row["rank"] is not None
                else "—"
            )
            lines.append(f"| {citation} | {rank} | {_source_columns(directory, row)} |")
        lines.append("")
    return lines


def write_answer_report(
    directory: Path,
    questions: list[dict],
    records: list[dict],
    documents: pd.DataFrame,
) -> Path:
    """문항별 기대 답변·실제 답변과 원본 근거·검색 결과를 연결한다."""
    by_id = {record["question_id"]: record for record in records}
    lines = [
        "# 답변 현황",
        "",
        f"실험 `{directory.parent.name}` · {_summary(questions, records)}",
        "",
        "[전체 실행 기록](answers.json)",
        "",
        (
            "문서 메타데이터는 D, 검색 청크는 C로 표시한다. "
            "대화형 에이전트의 S는 대화방에서 실제 인용한 순서다. 검색 순위는 별도 열에서 확인한다."
        ),
        "",
        "## 문항 목록",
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
            f"| {_question_link(qid)} | {status} | {_inline(question['question'])} | {duration} | {usage} |"
        )
        details.extend(_heading(qid, status))
        details.extend(["**질문**", "", escape(question["question"], quote=False), ""])
        if question.get("reference_answer"):
            details.extend(
                [
                    "**기대 답변**",
                    "",
                    escape(question["reference_answer"], quote=False),
                    "",
                ]
            )
        rows = describe_sources(run)
        sources = {row["citation_id"]: row for row in rows if row["citation_id"]}
        if run.get("answer"):
            answer = _link_citations(escape(run["answer"], quote=False), qid, sources)
            details.extend(["**실제 답변**", "", answer, ""])
            if run.get("display_answer") and run["display_answer"] != run["answer"]:
                display = escape(run["display_answer"], quote=False)
                mapping = " · ".join(
                    f"{key} → {value}" for key, value in run["citation_map"].items()
                )
                details.extend(["**사용자 표시 답변**", "", display, "", mapping, ""])
        if error := run.get("error"):
            details.extend(
                ["**실행 오류**", "", escape(error["message"], quote=False), ""]
            )
        details.extend(_answer_sources(directory, question, run, documents, rows))
    path = directory / "answers.md"
    save_text(path, "\n".join(lines + details) + "\n")
    return path


def _metric_summary(table: pd.DataFrame) -> list[str]:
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


def _case_links(table: pd.DataFrame) -> list[str]:
    """상세 판정이 필요한 문항을 근거 확보와 답변 결과에 따라 바로 찾는다."""
    recall = table["context_recall"]
    withheld = table["observed_behavior"].eq("abstain") & table["behavior_match"].eq(
        False
    )
    groups = [
        ("기대와 다른 보류 · 근거 없음", withheld & recall.eq(0)),
        ("기대와 다른 보류 · 일부 또는 전체 확보", withheld & recall.gt(0)),
        (
            "근거 없음 · 답변 제시",
            recall.eq(0) & table["observed_behavior"].eq("answer"),
        ),
        (
            "일부 근거 확보 · 답변 불완전",
            ~withheld
            & recall.between(0, 1, inclusive="neither")
            & table["completeness"].lt(2),
        ),
        (
            "전체 근거 확보 · 감점 있음",
            ~withheld & recall.eq(1) & table[list(CRITERIA)].lt(2).any(axis=1),
        ),
        (
            "전체 근거 확보 · 답변 네 항목 모두 2점",
            recall.eq(1) & table[list(CRITERIA)].eq(2).all(axis=1),
        ),
        ("평가 오류 또는 중단", table["status"].isin(["error", "interrupted"])),
    ]
    lines = [
        "## 주요 사례",
        "",
        "| 구분 | 문항 수 | 바로가기 |",
        "| --- | ---: | --- |",
    ]
    for label, mask in groups:
        ids = table.loc[mask, "question_id"].tolist()
        if ids:
            links = " · ".join(_question_link(qid) for qid in ids)
            lines.append(f"| {label} | {len(ids)} | {links} |")
    if len(lines) == 4:
        return []
    return [*lines, ""]


def _evaluation_details(record: dict, sources: dict) -> list[str]:
    qid = record["question_id"]
    lines = []
    if record.get("error"):
        lines.extend(["**평가 상태**", "", escape(record["error"], quote=False), ""])
    judgment = record["judgment"]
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
            links = []
            for cid in group["relevant_source_ids"]:
                source = sources.get(cid)
                if source is None:
                    links.append(cid)
                    continue
                links.append(_source_label(qid, source))
            lines.append(
                f"| {_inline(group['description'])} | {covered} | {'<br>'.join(links) or '—'} |"
            )
        lines.append("")
    if judgment:
        lines.extend(
            [
                "**응답 행동 판정**",
                "",
                _link_citations(
                    escape(judgment["behavior_reason"], quote=False),
                    qid,
                    sources,
                    external=True,
                ),
                "",
                "| 항목 | 점수 | 판정 이유 | 근거 | 오류 유형 |",
                "| --- | ---: | --- | --- | --- |",
            ]
        )
        for item in judgment["criteria"]:
            score = item["score"] if item["score"] is not None else "미적용"
            evidence = "<br>".join(_inline(value) for value in item["evidence"]) or "—"
            reason = _link_citations(
                _inline(item["reason"]), qid, sources, external=True
            )
            evidence = _link_citations(evidence, qid, sources, external=True)
            issues = ", ".join(item["issues"]) or "—"
            lines.append(
                f"| {METRICS[item['criterion']]} | {score} | {reason} | {evidence} | {issues} |"
            )
        lines.append("")
    if not record["retrieval"]:
        lines.extend(["**검색 결과** 검색 회차 없음", ""])
        return lines
    lines.extend(
        [
            "**검색 결과**",
            "",
            "| 회차 · k | Hit | MRR | 근거 충족률 | 누락 근거 |"
            if "search_round" in record["retrieval"][0]
            else "| k | Hit | MRR | 근거 충족률 | 누락 근거 |",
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
        k_label = str(result["k"])
        if "search_round" in result:
            k_label = f"{result['search_round']}차 · {k_label}"
        lines.append(
            f"| {k_label} | {hit} | {mrr_text} | "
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
    table = evaluation_table(records)
    revised = (directory / "questions.json").is_file()
    answer_label = (
        "실제 답변·출처표 보기" if revised else "기대 답변·실제 답변·출처표 보기"
    )
    lines = [
        "# 평가 현황",
        "",
        f"실험 `{directory.parent.parent.name}` · 평가 `{directory.name}` · {_summary(questions, records)}",
        "",
        "[실험 답변](../../answers/answers.md) · [평가 기록](evaluations.json)",
        "",
        *(
            [
                "[재채점에 사용한 정답지](questions.json) · 실험 답변에는 최초 정답지가 표시됩니다.",
                "",
            ]
            if revised
            else []
        ),
        *_metric_summary(table),
        *_case_links(table),
        "## 문항 목록",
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
            f"| {_question_link(qid)} | {status} | {recall} | {precision} | {covered} | {expected} | {observed} | {match} | {' | '.join(values)} |"
        )
        details.extend(_heading(qid, status))
        details.extend(
            [
                escape(question["question"], quote=False),
                "",
                *(
                    [
                        f"**재채점 기대 답변** {escape(question['reference_answer'], quote=False)}",
                        "",
                    ]
                    if revised
                    else []
                ),
                f"[{answer_label}](../../answers/answers.md#{_anchor(qid)})",
                "",
                f"리콜 {recall} · 프리시전 {precision} · 전체 확보 {covered} · 기대 행동 {expected} · 실제 행동 {observed} · {match}",
                "",
            ]
        )
        run = answers.get(qid, {})
        sources = {
            row["citation_id"]: row
            for row in describe_sources(run)
            if row["citation_id"]
        }
        cited = {
            match.group(1) or match.group(2)
            for match in _CITATION.finditer(run.get("answer") or "")
        }
        labels = [
            _source_label(qid, source)
            for cid, source in sources.items()
            if cid in cited
        ]
        if labels:
            details.extend(["**답변에 인용된 출처**", "", " / ".join(labels), ""])
        details.extend(_evaluation_details(record, sources))
    path = directory / "evaluations.md"
    save_text(path, "\n".join(lines + details) + "\n")
    return path


def rebuild_reports(experiment_directory: str | Path) -> list[Path]:
    """저장된 실험과 평가 JSON에서 Markdown만 다시 생성한다."""
    directory = Path(experiment_directory)
    manifest, questions, runs, documents = load_snapshot(directory)
    items = questions.to_dict(orient="records")
    records = frame_records(runs)
    answers = {run["question_id"]: run for run in records}
    paths = [write_answer_report(directory / "answers", items, records, documents)]
    for path in sorted((directory / "evaluations").glob("*/evaluations.json")):
        evaluation = load_json(path.parent / "manifest.json")
        source_hash = evaluation.get(
            "source_dataset_sha256", evaluation["dataset_sha256"]
        )
        if source_hash != manifest["dataset_sha256"] or any(
            evaluation[key] != manifest[key]
            for key in ("experiment_id", "corpus_sha256")
        ):
            raise ValueError(f"실험과 평가 기록이 일치하지 않습니다. {path.parent}")
        evaluation_items = items
        if (path.parent / "questions.json").is_file():
            evaluation_items = load_json(path.parent / "questions.json")
        if fingerprint(evaluation_items) != evaluation["dataset_sha256"]:
            raise ValueError(f"평가의 정답지 스냅샷이 변경되었습니다. {path.parent}")
        by_id = {question["question_id"]: question for question in evaluation_items}
        results = load_json(path)
        selected = [by_id[row["question_id"]] for row in results]
        paths.append(write_evaluation_report(path.parent, selected, answers, results))
    return paths
