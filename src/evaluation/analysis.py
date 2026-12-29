"""실험과 평가 결과를 조회하고 같은 질문·원본을 사용한 실험을 비교한다."""

from pathlib import Path

import pandas as pd

from src.common.logging_utils import to_kst

from .results import frame_records, load_json, load_snapshot


def list_experiments(output_directory: str | Path) -> pd.DataFrame:
    """실험별 상태·설정·데이터 식별값과 저장 위치를 반환한다. 실행하지 않는다."""
    rows = []
    for path in sorted(Path(output_directory).glob("*/manifest.json")):
        manifest = load_json(path)
        rag = manifest["settings"]["rag"]
        answers_path = path.parent / "answers" / "answers.json"
        runs = (
            pd.DataFrame(load_json(answers_path))
            if answers_path.is_file()
            else pd.DataFrame()
        )
        totals = {
            field: runs[field].sum(min_count=1) if field in runs else None
            for field in ("elapsed_seconds", "total_tokens")
        }
        usage_complete = (
            bool(runs["token_usage_complete"].all())
            if "token_usage_complete" in runs
            else False
        )
        rows.append(
            {
                "experiment_id": manifest["experiment_id"],
                "status": manifest["status"],
                "created_at": to_kst(manifest["created_at"]),
                "question_count": manifest["question_count"],
                "succeeded": manifest.get("succeeded"),
                "failed": manifest.get("failed"),
                "model": rag["generation"]["model"],
                "top_k": rag["retrieval"]["top_k"],
                "prompt_version": manifest["prompt_version"],
                "dataset_sha256": manifest["dataset_sha256"],
                "corpus_sha256": manifest["corpus_sha256"],
                "directory": str(path.parent),
                **totals,
                "token_usage_complete": usage_complete,
            }
        )
    return pd.DataFrame(sorted(rows, key=lambda row: row["created_at"]))


def list_evaluations(experiment_directory: str | Path) -> pd.DataFrame:
    """평가 ID·모델·기준 버전·경로를 반환한다."""
    rows = []
    for path in sorted(
        (Path(experiment_directory) / "evaluations").glob("*/manifest.json")
    ):
        manifest = load_json(path)
        rows.append(
            {
                "evaluation_id": manifest["evaluation_id"],
                "status": manifest.get("status", "completed"),
                "model": manifest.get("model"),
                "question_count": len(manifest["question_ids"]),
                "prompt_version": manifest.get("prompt_version"),
                "directory": str(path.parent),
            }
        )
    return pd.DataFrame(rows)


def inspect_case(experiment_directory: str | Path, question_id: str) -> dict:
    """질문의 기대 답변·원본 근거·검색 청크·실제 컨텍스트·답변을 함께 반환한다."""
    _, questions, runs, documents = load_snapshot(experiment_directory)
    selected = questions.loc[questions["question_id"].eq(question_id)]
    if selected.empty:
        raise ValueError(f"없는 질문 ID: {question_id}")
    found = runs.loc[runs["question_id"].eq(question_id)]
    question = selected.iloc[0].to_dict()
    references = [
        ref for group in question["evidence_groups"] for ref in group["alternatives"]
    ]
    evidence = []
    for ref in references:
        doc = documents.loc[ref["document_id"]]
        if ref["kind"] == "metadata":
            evidence.append({**ref, "value": doc["metadata"][ref["field"]]})
        else:
            block = next(
                block for block in doc["blocks"] if block["block_id"] == ref["block_id"]
            )
            evidence.append({**ref, "block": block})
    return {
        "question": question,
        "gold_evidence": evidence,
        "run": frame_records(found)[0] if not found.empty else None,
    }


METRICS = {
    "context_recall": "컨텍스트 리콜",
    "context_precision": "컨텍스트 프리시전",
    "all_context_evidence": "필수 근거 전체 확보율",
    "behavior_match": "응답 행동 정확도",
    "accuracy": "답변 정확성",
    "completeness": "답변 완전성",
    "faithfulness": "주장 근거 충실성",
    "citations": "인용 정확도",
}


def evaluation_table(records: list[dict]) -> pd.DataFrame:
    """문항당 한 행에 핵심 지표와 실제 행동을 펼친다. 미적용·실패는 빈 값이다."""
    rows = []
    for record in records:
        judgment = record["judgment"] or {}
        scores = {
            item["criterion"]: item["score"] for item in judgment.get("criteria", [])
        }
        rows.append(
            {
                "question_id": record["question_id"],
                "tags": record["tags"],
                "status": record["status"],
                "expected_behaviors": record["expected_behaviors"],
                "observed_behavior": judgment.get("observed_behavior"),
                **{key: record.get(key, scores.get(key)) for key in METRICS},
            }
        )
    return pd.DataFrame(rows)


def load_evaluations(evaluation_directory: str | Path) -> pd.DataFrame:
    """저장한 평가 결과에서 문항별 핵심 지표를 읽는다."""
    return evaluation_table(load_json(Path(evaluation_directory) / "evaluations.json"))


def load_answer_scores(evaluation_directory: str | Path) -> pd.DataFrame:
    """완료된 답변의 항목별 점수·이유·근거·오류를 한 행씩 반환한다."""
    directory = Path(evaluation_directory)
    manifest = load_json(directory / "manifest.json")
    rows = []
    for case in load_json(directory / "evaluations.json"):
        if case["status"] != "completed":
            continue
        for item in case["judgment"]["criteria"]:
            rows.append(
                {
                    "experiment_id": manifest["experiment_id"],
                    "evaluation_directory": str(directory),
                    "question_id": case["question_id"],
                    "observed_behavior": case["judgment"]["observed_behavior"],
                    **item,
                }
            )
    return pd.DataFrame(
        rows,
        columns=[
            "experiment_id",
            "evaluation_directory",
            "question_id",
            "observed_behavior",
            "criterion",
            "score",
            "reason",
            "evidence",
            "issues",
        ],
    )


def _require_same_dataset(directories) -> list[Path]:
    paths = [Path(path) for path in directories]
    if not paths:
        raise ValueError("비교할 평가 디렉터리가 필요합니다.")
    manifests = pd.DataFrame([load_json(path / "manifest.json") for path in paths])
    if (
        manifests["dataset_sha256"].nunique() != 1
        or manifests["corpus_sha256"].nunique() != 1
    ):
        raise ValueError("질문 세트와 원본 스냅샷이 같은 실험만 비교할 수 있습니다.")
    return paths


def compare_retrieval(evaluation_directories) -> pd.DataFrame:
    """같은 질문·원본의 검색 점수를 k별 평균과 유효 표본 수로 비교한다."""
    rows = []
    for directory in _require_same_dataset(evaluation_directories):
        manifest = load_json(directory / "manifest.json")
        cases = pd.DataFrame(
            {
                "question_id": case["question_id"],
                "run_status": case["run_status"],
                **result,
            }
            for case in load_json(directory / "evaluations.json")
            for result in case["retrieval"]
        )
        for k, group in cases.groupby("k", sort=True):
            rows.append(
                {
                    "experiment_id": manifest["experiment_id"],
                    "evaluation_directory": str(directory),
                    "k": k,
                    "questions": len(group),
                    "retrieval_samples": int(group["hit_at_k"].notna().sum()),
                    "run_failures": int(group["run_status"].ne("completed").sum()),
                    **{
                        name: group[name].mean()
                        for name in (
                            "hit_at_k",
                            "mrr_at_k",
                            "evidence_coverage_at_k",
                            "all_evidence_at_k",
                        )
                    },
                }
            )
    return pd.DataFrame(rows)


def compare_evaluations(evaluation_directories) -> pd.DataFrame:
    """공통 문항의 핵심 지표별 평균과 유효 표본 수를 비교한다."""
    paths = _require_same_dataset(evaluation_directories)
    frames = [load_evaluations(path).set_index("question_id") for path in paths]
    common = set.intersection(*(set(frame.index) for frame in frames))
    if not common:
        raise ValueError("공통 평가 문항이 없습니다.")
    rows = []
    for directory, frame in zip(paths, frames, strict=True):
        manifest = load_json(directory / "manifest.json")
        for key in METRICS:
            values = frame.loc[sorted(common), key].dropna()
            rows.append(
                {
                    "experiment_id": manifest["experiment_id"],
                    "evaluation_id": manifest["evaluation_id"],
                    "prompt_version": manifest["prompt_version"],
                    "criterion": key,
                    "mean_score": values.mean() if not values.empty else None,
                    "scored_samples": len(values),
                    "common_questions": len(common),
                }
            )
    return pd.DataFrame(rows)
