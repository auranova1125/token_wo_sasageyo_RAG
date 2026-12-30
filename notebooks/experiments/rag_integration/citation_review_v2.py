"""저장된 답변의 인용 묶음별 근거 검수. 질문·초안·실제 컨텍스트만 검수에 사용한다."""

from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from src.evaluation.answer import judge_answer
from src.evaluation.prompts import JUDGE_SYSTEM_PROMPT, load_rubric
from src.evaluation.results import fingerprint, load_json, load_snapshot, save_json
from src.rag.citation_review import PROMPT, VERSION, review_answer
from src.rag.config import load_config

from .generation_review import BASELINE, OUTPUT, SOURCE

RESULTS = OUTPUT.parent / "citation_v2"


def run(output=RESULTS):
    """기존 답변 30개와 새 프롬프트의 Q13·Q16을 검수하고 변경된 답변만 다시 채점한다."""
    _, questions, runs, documents = load_snapshot(SOURCE)
    rows = runs.set_index("question_id").to_dict("index")
    questions = questions.set_index("question_id", drop=False).to_dict("index")
    baseline = load_json(BASELINE / "manifest.json")
    assert (
        baseline["system_prompt"] == JUDGE_SYSTEM_PROMPT
        and baseline["rubric"] == load_rubric()
    )
    grades = {
        r["question_id"]: r["judgment"]
        for r in load_json(BASELINE / "evaluations.json")
    }
    model = load_config("configs/rag.yaml", project_root=Path.cwd()).generation.model
    settings = {
        "source": str(SOURCE),
        "source_hash": fingerprint(rows),
        "version": VERSION,
        "prompt": PROMPT,
        "model": model,
        "judge_model": baseline["model"],
    }
    path = output / "manifest.json"
    if path.exists() and load_json(path) != settings:
        raise ValueError("설정이 달라졌습니다. 새 결과 경로를 사용하세요.")
    save_json(path, settings)
    load_dotenv()
    with OpenAI(timeout=90, max_retries=2) as client:
        for qid in ("Q16", "Q13", *[key for key in rows if key not in {"Q16", "Q13"}]):
            row = rows[qid]
            trials = [("v4", row["answer"], grades[qid])]
            if qid in {"Q13", "Q16"}:
                draft = load_json(OUTPUT / f"{qid}.json")["draft"]
                trials.append(("v5", draft["answer"], draft["grade"]))
            for stage, answer, grade in trials:
                path = output / stage / f"{qid}.json"
                if not path.exists():
                    result = review_answer(
                        client, model, row["question"], answer, row["context"]
                    )
                    save_json(
                        path, {**result, "original": answer, "baseline_grade": grade}
                    )
                result = load_json(path)
                if result["original"] != answer:
                    raise ValueError("저장된 초안이 달라졌습니다.")
                if "grade" not in result:
                    if answer == result["answer"]:
                        result["grade"] = grade
                    else:
                        record = {
                            "expected_behaviors": questions[qid]["expected_behaviors"]
                        }
                        judge_answer(
                            record,
                            questions[qid],
                            {**row, "answer": result["answer"]},
                            documents,
                            SOURCE,
                            client=client,
                            model=baseline["model"],
                            instructions=JUDGE_SYSTEM_PROMPT + "\n" + load_rubric(),
                        )
                        if record["status"] != "completed":
                            raise RuntimeError(record["error"])
                        result.update(
                            grade=record["judgment"],
                            judge_tokens=record["total_tokens"],
                        )
                    save_json(path, result)
                print(stage, qid, result["changes"], flush=True)


if __name__ == "__main__":
    run()
