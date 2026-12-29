"""실험·채점 결과를 조회하고 같은 데이터의 실험 및 사람·자동 판정을 비교한다."""

from pathlib import Path

import pandas as pd

from src.common.logging_utils import to_kst

from .results import load_json, load_snapshot


def list_experiments(output_directory: str | Path) -> pd.DataFrame:
    """실험별 상태·설정·데이터 식별값과 저장 위치를 반환한다. 실행하지 않는다."""
    rows = []
    for path in sorted(Path(output_directory).glob("*/manifest.json")):
        manifest = load_json(path)
        rag = manifest["settings"]["rag"]
        answers_path = path.parent / "answers" / "answers.json"
        runs = pd.DataFrame(load_json(answers_path)) if answers_path.is_file() else pd.DataFrame()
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
    """채점 종류·모델·평가자와 경로를 반환한다. 최신 결과를 임의로 선택하지 않는다."""
    rows = []
    for path in sorted(
        (Path(experiment_directory) / "evaluations").glob("*/manifest.json")
    ):
        manifest = load_json(path)
        rows.append(
            {
                "kind": manifest["kind"],
                "status": manifest.get("status", "completed"),
                "model": manifest.get("model"),
                "reviewer": manifest.get("reviewer"),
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
        "run": found.iloc[0].to_dict() if not found.empty else None,
    }


def load_answer_scores(evaluation_directory: str | Path) -> pd.DataFrame:
    """사람·자동 평가의 항목별 점수·이유·근거·오류를 한 행씩 반환한다."""
    directory = Path(evaluation_directory)
    manifest = load_json(directory / "manifest.json")
    if manifest["kind"] not in {"human", "automatic"}:
        raise ValueError("답변 평가 디렉터리가 필요합니다.")
    rows = []
    for case in load_json(directory / "cases.json"):
        if case["status"] != "completed":
            continue
        for item in case["judgment"]["criteria"]:
            rows.append(
                {
                    "experiment_id": manifest["experiment_id"],
                    "evaluation_directory": str(directory),
                    "kind": manifest["kind"],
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
            "kind",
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
        if manifest["kind"] != "retrieval":
            raise ValueError("검색 평가 디렉터리를 선택해주세요.")
        cases = pd.DataFrame(load_json(directory / "cases.json"))
        for k, group in cases.groupby("k", sort=True):
            rows.append(
                {
                    "experiment_id": manifest["experiment_id"],
                    "evaluation_directory": str(directory),
                    "k": k,
                    "questions": len(group),
                    "retrieval_samples": int(group["hit_at_k"].notna().sum()),
                    "context_samples": int(group["context_coverage"].notna().sum()),
                    "run_failures": int(group["run_status"].ne("completed").sum()),
                    **{
                        name: group[name].mean()
                        for name in (
                            "hit_at_k",
                            "mrr_at_k",
                            "evidence_coverage_at_k",
                            "all_evidence_at_k",
                            "context_coverage",
                        )
                    },
                }
            )
    return pd.DataFrame(rows)


def compare_reviews(human_directory, automatic_directory) -> pd.DataFrame:
    """같은 실행 답변에 대한 사람·자동 점수와 이유를 나란히 반환한다."""
    paths = _require_same_dataset([human_directory, automatic_directory])
    manifests = [load_json(path / "manifest.json") for path in paths]
    if [m["kind"] for m in manifests] != ["human", "automatic"] or manifests[0][
        "experiment_id"
    ] != manifests[1]["experiment_id"]:
        raise ValueError("같은 실험의 사람 평가와 자동 평가를 순서대로 지정해주세요.")
    human, automatic = [load_answer_scores(path) for path in paths]
    merged = human.merge(
        automatic,
        on=["question_id", "criterion"],
        how="outer",
        suffixes=("_human", "_automatic"),
        validate="one_to_one",
        indicator=True,
    )
    paired = merged["_merge"].eq("both")
    scored = paired & merged["score_human"].notna() & merged["score_automatic"].notna()
    merged["score_difference"] = (
        merged["score_automatic"] - merged["score_human"]
    ).where(scored)
    merged["agreement"] = (
        merged["score_human"].eq(merged["score_automatic"]).where(scored)
    )
    merged["applicability_agreement"] = (
        merged["score_human"].isna().eq(merged["score_automatic"].isna()).where(paired)
    )
    return merged.drop(columns="_merge")


def compare_answer_experiments(evaluation_directories) -> pd.DataFrame:
    """공통으로 평가한 질문만 사용해 답변 항목별 평균과 표본 수를 비교한다."""
    paths = _require_same_dataset(evaluation_directories)
    frames = [load_answer_scores(path) for path in paths]
    common = set.intersection(*(set(frame["question_id"]) for frame in frames))
    if not common:
        raise ValueError("공통으로 채점 완료한 질문이 없습니다.")
    scores = pd.concat(frames, ignore_index=True)
    scores = scores.loc[scores["question_id"].isin(common)]
    return (
        scores.groupby(
            ["experiment_id", "evaluation_directory", "kind", "criterion"],
            sort=False,
            dropna=False,
        )
        .agg(
            mean_score=("score", "mean"),
            scored_samples=("score", "count"),
            common_questions=("question_id", "nunique"),
        )
        .reset_index()
    )
