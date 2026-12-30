"""검색어가 찾는 자료 타입을 LLM으로 고르는 실험용 코드. 검색어 문장은 바꾸지 않는다.

고른 결과는 파일에 저장하고, 프롬프트와 검색어가 같으면 다시 부르지 않는다.
"""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from langchain_core.messages import HumanMessage, SystemMessage

GROUPS = ("text_or_caption", "table", "schedule", "diagram")
HEAD = """당신은 제안요청서에서 답변 근거를 찾는 검색을 돕는 도우미입니다.
사용자 질문과, 그 답변을 찾기 위한 검색 질문 3개가 주어집니다. 각 검색 질문에 필요한 근거가 있을 법한 자료 그룹을 독립적으로 선택하세요.

자료 그룹
- text_or_caption: 본문 설명, 조건, 정의, 지침, 이미지 캡션으로 찾을 수 있는 정보
- table: 항목별 비교, 수치, 금액, 기준, 자격, 요구사항 등의 표
- schedule: 업무별 수행 시기, 단계별 기간, 추진 일정 등의 일정표
- diagram: 조직 구성, 역할 관계, 추진체계, 시스템 연결, 절차 흐름 등의 도식

선택 규칙:
"""
NO_CLAIM = "특정 타입의 자료가 실제로 존재한다고 단정하지 마세요."
UNSURE = "타입을 판단하기 어렵다면 []로 두세요."
ONE_OR_TWO = "유용한 그룹 1개를 우선 선택하세요. 두 형식이 모두 유력하면 2개까지 선택하세요."
IMAGE = "이미지 검색에는 이미지 캡션을 사용합니다. 본문 또는 캡션을 찾을 때는 text_or_caption 하나를 사용하고, text와 image를 따로 반환하지 마세요."
OUTPUT = '검사 과정, 설명, 마크다운, 점수, 확률을 출력하지 말고, 검색 질문 순서대로 그룹 배열 3개를 담은 JSON 배열로만 출력하세요. 형식: [["그룹"], [], ["그룹"]]'
CRITERIA = [
    "비슷해 보이는 자료는 이렇게 구분하세요. 같은 항목이 여러 개 반복되어 칸으로 비교되면 table, 문장으로 풀어 쓴 조건이나 절차이면 text_or_caption, 업무마다 시작과 끝이 기간 막대로 그려지면 schedule, 기관이나 시스템이 선으로 이어지면 diagram입니다.",
    "예시: '제안서 평가 항목별 배점' → [\"table\"], '하자보수 책임의 범위' → [\"text_or_caption\"], '설계와 개발이 겹치는 달' → [\"schedule\"], '사업관리자와 수행팀의 보고 체계' → [\"diagram\"], '기술 부문 배점과 그 산정 방법' → [\"table\", \"text_or_caption\"]",
]
CONTENTS = [
    "검색할 문서에 실제로 있는 표, 일정표, 도식, 이미지의 섹션 제목이 함께 주어집니다. 이 목록에 있는 자료를 근거로 판단하세요. 본문은 거의 모든 섹션에 있으므로 목록에 적지 않았습니다.",
    "찾는 내용과 맞는 섹션 제목이 목록에 있으면 그 자료의 그룹을 선택하세요. 목록에 없는 그룹은 table, schedule, diagram으로 선택하지 마세요.",
    "맞는 섹션이 목록에 없으면 답이 본문에 있을 가능성이 크므로 text_or_caption을 선택하고, 그것도 판단하기 어렵다면 []로 두세요.",
    ONE_OR_TWO,
]
CONTENTS_END = ["목록의 [image]는 이미지입니다. 이미지가 맞으면 text_or_caption을 선택하세요. " + IMAGE, OUTPUT]


def _prompt(rules):
    return HEAD + "\n".join(f"{number}. {rule}" for number, rule in enumerate(rules, start=1))


CONTROL = _prompt([NO_CLAIM, UNSURE, ONE_OR_TWO, IMAGE, OUTPUT])
EXAMPLES = _prompt([NO_CLAIM, UNSURE, ONE_OR_TWO, *CRITERIA, IMAGE, OUTPUT])
PROMPTS = {
    "0_대조군": CONTROL,
    "0b_대조군": CONTROL,
    "0c_대조군": CONTROL,
    "1_확신": _prompt(
        [
            NO_CLAIM,
            "선택한 그룹의 자료는 검색 순위가 올라가고, 나머지 그룹의 자료는 그만큼 밀려납니다. 잘못 고르면 정답이 밀려나므로, 비워 두는 것이 틀리게 고르는 것보다 낫습니다.",
            "답이 그 그룹의 자료에 있다고 확신할 때만 선택하세요. 둘 이상의 그룹 사이에서 헷갈리거나 근거가 질문의 단어뿐이라면 []로 두세요.",
            "그룹은 1개만 선택하세요. 답을 찾으려면 두 그룹의 자료가 모두 있어야 한다고 확신할 때만 2개를 선택하세요.",
            IMAGE,
            OUTPUT,
        ]
    ),
    "2_답의모양": _prompt(
        [
            NO_CLAIM,
            "먼저 검색 질문마다 답이 문서에 어떤 모양으로 적혀 있을지 answer_form에 20자 안팎으로 쓰세요. 예: 조건을 설명하는 문장, 항목별 금액, 업무별 기간 막대, 기관 사이의 관계.",
            "그다음 answer_form에 맞는 그룹을 선택하세요. 질문에 나온 단어가 아니라 답의 모양을 기준으로 판단하세요.",
            UNSURE,
            ONE_OR_TWO,
            IMAGE,
            "설명, 마크다운, 점수, 확률을 출력하지 말고, 검색 질문 순서대로 answer_form과 target_groups만 포함한 객체 3개를 JSON 배열로만 출력하세요.",
        ]
    ),
    "3_확신정도": _prompt(
        [
            NO_CLAIM,
            "그룹을 하나로 정하지 말고, 답이 그 그룹의 자료에 있을 가능성을 0부터 1 사이의 값으로 나누어 주세요. 네 그룹의 합은 1을 넘지 않아야 합니다.",
            "가능성이 거의 없는 그룹은 0으로 두세요. 판단하기 어려우면 합을 1보다 작게 하고, 전혀 알 수 없으면 모두 0으로 두세요.",
            "text_or_caption의 값은 본문과 이미지 캡션에 똑같이 쓰입니다.",
            '설명과 마크다운을 출력하지 말고, 검색 질문 순서대로 네 그룹의 값을 담은 객체 3개를 JSON 배열로만 출력하세요. 형식: [{"text_or_caption": 0.0, "table": 0.0, "schedule": 0.0, "diagram": 0.0}, ...]',
        ]
    ),
    "4_목차": _prompt([*CONTENTS, *CONTENTS_END]),
    "5_기준예시": EXAMPLES,
    "5b_기준예시": EXAMPLES,
    "5c_기준예시": EXAMPLES,
    "45_합침": _prompt([*CONTENTS, *CRITERIA, *CONTENTS_END]),
}


def contents_of(chunks, document_ids):
    """후보 문서에 있는 표·일정표·도식·이미지의 타입과 섹션 제목을 적는다."""
    parts = []
    for number, document_id in enumerate(document_ids, start=1):
        rows = chunks.loc[chunks["document_id"].eq(document_id) & chunks["type"].ne("text"), ["type", "section"]].drop_duplicates()
        lines = [f"[{kind}] {section or '(섹션 없음)'}" for kind, section in rows.itertuples(index=False)]
        parts.append("\n".join([f"문서 {number}", *lines]))
    return "\n\n".join(parts)


def _parse(method, raw):
    """LLM의 답을 검사해 검색어마다 {그룹: p}로 바꾼다. 그룹이 둘이면 0.5씩 준다."""
    answers = json.loads(raw)
    if not isinstance(answers, list) or len(answers) != 3:
        raise ValueError("답이 3개가 아닙니다.")
    if method.startswith("3"):
        for item in answers:
            if set(item) != set(GROUPS) or not all(0 <= value <= 1 for value in item.values()) or sum(item.values()) > 1.001:
                raise ValueError("값이 잘못됐습니다.")
        return answers
    chosen = [item["target_groups"] for item in answers] if method.startswith("2") else answers
    for groups in chosen:
        if len(groups) > 2 or len(set(groups)) != len(groups) or not set(groups) <= set(GROUPS):
            raise ValueError("그룹이 잘못됐습니다.")
    return chosen


def to_weights(groups):
    """고른 그룹을 {그룹: p}로 바꾼다. 3번 방법은 LLM이 준 값을 그대로 쓴다."""
    if isinstance(groups, dict):
        return {group: value for group, value in groups.items() if value > 0}
    return {group: 1 / len(groups) for group in groups}


def select_types(prepared, chunks, model, path):
    """방법마다, 질문마다 검색어 3개의 그룹을 고른다. 저장된 결과가 있으면 LLM을 부르지 않는다."""
    queries = hashlib.sha256(json.dumps({qid: item["queries"] for qid, item in prepared.items()}, ensure_ascii=False).encode()).hexdigest()
    saved = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"queries": queries, "prompts": {}, "choices": {}}
    if saved["queries"] != queries:
        raise ValueError("저장된 결과의 검색어가 지금 검색어와 다릅니다.")

    def ask(method, qid):
        item = prepared[qid]
        text = f"사용자 질문:\n{item['question']}\n\n검색 질문:\n" + "\n".join(f"{i}. {query}" for i, query in enumerate(item["queries"][1:], start=1))
        if method.startswith("4"):
            text += f"\n\n문서에 있는 자료 목록:\n{contents_of(chunks, item['document_ids'])}"
        tokens, errors = 0, []
        for _ in range(2):  # 형식이 틀리면 한 번만 다시 부른다.
            message = model.invoke([SystemMessage(content=PROMPTS[method]), HumanMessage(content=text)])
            tokens += message.usage_metadata["total_tokens"]
            raw = message.content if isinstance(message.content, str) else "".join(b.get("text", "") for b in message.content if isinstance(b, dict))
            try:
                return {"groups": _parse(method, raw), "tokens": tokens, "retried": errors}
            except (ValueError, TypeError, KeyError) as error:
                errors.append(str(error))
        raise RuntimeError(f"{method} {qid}: {errors}")

    asked = 0
    for method, prompt in PROMPTS.items():
        if saved["prompts"].get(method) != prompt:
            saved["prompts"][method], saved["choices"][method] = prompt, {}
        todo = [qid for qid in prepared if qid not in saved["choices"][method]]
        if todo:
            with ThreadPoolExecutor(6) as pool:
                saved["choices"][method] |= dict(zip(todo, pool.map(partial(ask, method), todo)))
            asked += len(todo)
            path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    return saved["choices"], asked


def question_level_prompt(prompt):
    """v3 프롬프트에서 네 문장을 바꿔, 타입을 질문마다 한 번만 고르는 v4 프롬프트를 만든다."""
    changes = [
        ("각 질문에 필요한 근거가 있을 법한 자료 그룹을 독립적으로 선택하세요.", "사용자 질문의 답이 있을 법한 자료 그룹을 질문 전체에 대해 한 번만 선택하세요."),
        ("일반적인 검색 질문으로 작성하고 target_groups를 []로 두세요.", "검색 질문 3개를 모두 일반적인 표현으로 작성하고 target_groups를 []로 두세요."),
        (
            "target_groups에는 해당 질문에 유용한 그룹 1개를 우선 선택하세요. 두 형식이 모두 유력하면 2개까지 선택하세요.",
            "target_groups는 검색 질문마다 고르지 말고 사용자 질문 전체를 기준으로 정하세요. 답이 있을 법한 그룹 1개를 우선 선택하고, 서로 다른 자료가 함께 필요하거나 두 형식이 모두 유력하면 2개까지 선택하세요. 검색 질문 3개는 이 그룹을 함께 사용합니다.",
        ),
        ("query와 target_groups만 포함한 객체 3개를 JSON 배열로만 출력하세요.", "queries(검색 질문 3개의 배열)와 target_groups만 포함한 JSON 객체 하나만 출력하세요."),
    ]
    for old, new in changes:
        if prompt.count(old) != 1:
            raise ValueError(f"바꿀 문장을 찾지 못했습니다: {old}")
        prompt = prompt.replace(old, new)
    return prompt
