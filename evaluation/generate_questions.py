"""파싱 JSON과 질문 유형으로 OpenAI에서 평가 문항 초안을 만드는 독립 실행 예시."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
PROMPT = Path(__file__).with_name("QUESTION_PROMPT.md")
QUESTION_TYPES = (
    "text",
    "table",
    "schedule",
    "diagram",
    "metadata",
    "section",
    "requirements",
    "merged_cells",
    "condition",
    "alternative_evidence",
    "multi_evidence",
    "cross_document",
    "date",
    "proper_noun",
    "agency_abbreviation",
    "ambiguous",
    "follow_up",
)


def read_document(path: Path) -> dict:
    """원본 JSON에서 질문의 근거로 사용할 본문과 메타데이터를 읽는다."""
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    return {
        "document_id": document["document_id"],
        "metadata": {
            key: value
            for key, value in document["metadata"].items()
            if key not in {"summary", "file_format"} and value is not None
        },
        "blocks": [
            {
                "block_id": block["block_id"],
                "type": block["type"],
                "content": block["content"],
                "position": block.get("position", {}),
            }
            for block in document["blocks"]
            if block["type"] in {"text", "table", "schedule", "diagram"}
        ],
    }


def generate_questions(
    client: OpenAI, documents: list[dict], types: list[str]
) -> list[dict]:
    """입력한 유형 순서대로 질문을 생성하고 저장용 ID를 부여한다."""
    response = client.responses.create(
        model="gpt-6-luna",
        store=False,
        instructions=PROMPT.read_text(encoding="utf-8"),
        input=json.dumps(
            {"question_types": types, "documents": documents}, ensure_ascii=False
        ),
        text={"format": {"type": "json_object"}},
    )
    drafts = json.loads(response.output_text)["questions"]
    if len(drafts) != len(types):
        raise ValueError("요청한 유형별로 한 문항씩 생성되지 않았습니다.")
    questions = []
    for number, (kind, draft) in enumerate(zip(types, drafts, strict=True), 1):
        if kind not in draft["tags"] or not draft["evidence_groups"]:
            raise ValueError(f"{number}번 문항의 유형 또는 근거를 확인해주세요.")
        questions.append({**draft, "question_id": f"Q{number:02d}"})
    return questions


def main() -> None:
    parser = argparse.ArgumentParser(description="파싱 JSON으로 평가 질문 초안 만들기")
    parser.add_argument("documents", nargs="+", type=Path, help="파싱 JSON 파일")
    parser.add_argument("--types", nargs="+", required=True, choices=QUESTION_TYPES)
    args = parser.parse_args()
    documents = [read_document(path) for path in args.documents]
    if (
        "cross_document" in args.types
        and len({doc["document_id"] for doc in documents}) < 2
    ):
        parser.error("cross_document에는 서로 다른 문서가 두 개 이상 필요합니다.")

    load_dotenv(ROOT / ".env", override=False)
    with OpenAI(timeout=60.0, max_retries=2) as client:
        questions = generate_questions(client, documents, args.types)
    output = (
        ROOT / "artifacts" / "question_generation" / uuid4().hex[:8] / "questions.json"
    )
    output.parent.mkdir(parents=True, exist_ok=False)
    output.write_text(
        json.dumps(questions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(output.relative_to(ROOT))


if __name__ == "__main__":
    main()
