"""검색어에서 사업명을 빼고, 비교 질문을 문서별 검색어로 나누는 실험용 코드.

결과는 파일에 저장하고, 프롬프트와 검색어가 같으면 LLM을 다시 부르지 않는다.
"""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor

from langchain_core.messages import HumanMessage, SystemMessage

REQUIREMENT_CODE = re.compile(r"[A-Z]{2,4}-\d{2,3}")  # PSR-002 같은 요구사항 번호
STRIP_PROMPT = """당신은 문서 검색용 질문을 다듬는 도우미입니다.
검색할 문서는 이미 정해져 있으므로 검색 질문에 사업명과 기관명이 필요하지 않습니다. 주어진 검색 질문 3개에서 사업명과 발주기관명만 빼세요.

규칙:
1. 함께 주어진 문서 정보의 사업명과 기관명, 그리고 이를 줄이거나 다르게 부른 표현을 빼세요. "이 사업", "해당 용역" 같은 말로 바꾸지 말고, 문장이 어색하지 않게 조사만 고치세요.
2. 찾으려는 내용, 조건, 요구사항 번호, 서류와 일정의 이름, 시스템의 부분을 가리키는 말은 빼지 마세요.
3. 사업명이나 기관명이 바로 찾으려는 내용이면 그 말은 남기세요.
4. 나머지 표현은 바꾸지 말고, 새로운 내용을 더하지 마세요.
5. 설명 없이 고친 검색 질문 3개를 순서대로 담은 JSON 문자열 배열로만 출력하세요."""
SPLIT_PROMPT = """당신은 여러 문서를 비교하는 질문을 문서별 검색 질문으로 나누는 도우미입니다.
사용자 질문과 검색할 문서들의 정보가 주어집니다. 문서마다 따로 검색하므로, 각 문서에서 찾아야 할 내용만 담은 검색 질문을 문서마다 3개씩 작성하세요.

규칙:
1. 사용자 질문에서 그 문서에 해당하는 내용만 쓰고, 다른 문서와 비교하는 표현은 쓰지 마세요.
2. 검색할 문서는 이미 정해져 있으므로 사업명과 기관명은 쓰지 마세요. "이 사업" 같은 말로 바꾸지도 마세요.
3. 질문 3개는 서로 다른 표현이나 관점으로 쓰되, 사용자 질문에서 확인할 수 없는 날짜, 수치 또는 사실을 만들지 마세요.
4. 설명 없이 문서 순서대로 검색 질문 3개의 배열을 담은 JSON 배열로만 출력하세요. 형식: [["질문", "질문", "질문"], ["질문", "질문", "질문"]]"""
NAME_LEFT = "이전 답에는 사업명이 남아 있어 규칙 2에 어긋납니다. 사업명과 기관명을 모두 빼고 다시 작성하세요."


def _is_three(value):
    return isinstance(value, list) and len(value) == 3 and all(isinstance(text, str) and text.strip() for text in value)


def _ask(model, system, text, is_valid):
    """JSON 답과 쓴 토큰을 돌려준다. 형식이 틀리면 한 번만 다시 부른다."""
    tokens = 0
    for _ in range(2):
        message = model.invoke([SystemMessage(content=system), HumanMessage(content=text)])
        tokens += message.usage_metadata["total_tokens"]
        raw = message.content if isinstance(message.content, str) else "".join(b.get("text", "") for b in message.content if isinstance(b, dict))
        try:
            answer = json.loads(raw)
        except ValueError:
            continue
        if is_valid(answer):
            return answer, tokens
    raise RuntimeError("LLM의 답이 정한 형식과 다릅니다.")


def has_project_name(query, project_name):
    """사업명의 단어(두 글자 이상)가 둘 넘게 들어 있으면 사업명이 남은 것으로 본다."""
    words = {word for word in re.findall(r"\w+", project_name) if len(word) >= 2}
    return sum(word in query for word in words) > 2


def _rewrite(item, metadata, model):
    document_ids = item["document_ids"]
    info = "문서 정보:\n" + "\n".join(
        f"{number}. 사업명: {metadata[document_id]['project_name']} / 기관명: {', '.join(metadata[document_id]['organization'] or [])}"
        for number, document_id in enumerate(document_ids, start=1)
    )
    listed = "\n".join(f"{number}. {query}" for number, query in enumerate(item["queries"][1:], start=1))
    stripped, tokens = _ask(model, STRIP_PROMPT, f"{info}\n\n검색 질문:\n{listed}", _is_three)
    result = {"strip": stripped, "tokens": tokens}
    if len(document_ids) < 2:
        return result

    def is_split(answer):
        return isinstance(answer, list) and len(answer) == len(document_ids) and all(map(_is_three, answer))

    question = f"사용자 질문:\n{item['question']}\n\n{info}"
    split, used = _ask(model, SPLIT_PROMPT, question, is_split)
    result["tokens"] += used
    if any(has_project_name(query, metadata[document_id]["project_name"]) for document_id, queries in zip(document_ids, split) for query in queries):
        result["split_first"] = dict(zip(document_ids, split))
        again = f"{question}\n\n이전 답:\n{json.dumps(split, ensure_ascii=False)}\n\n{NAME_LEFT}"
        split, used = _ask(model, SPLIT_PROMPT, again, is_split)
        result["tokens"] += used
    return result | {"split": dict(zip(document_ids, split))}


def rewrite_queries(prepared, metadata, model, model_name, embed, path):
    """질문마다 사업명을 뺀 검색어 3개와, 문서가 둘 이상이면 문서별 검색어 3개를 돌려준다. 원래 질문은 바꾸지 않는다."""
    source = {qid: item["queries"] for qid, item in prepared.items()}
    key = hashlib.sha256(json.dumps([STRIP_PROMPT, SPLIT_PROMPT, model_name, source], ensure_ascii=False).encode()).hexdigest()
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved["key"] != key:
            raise ValueError("저장된 결과의 프롬프트나 검색어가 지금과 다릅니다.")
        return saved["questions"], saved["vectors"]
    with ThreadPoolExecutor(6) as pool:
        rewritten = dict(zip(prepared, pool.map(lambda item: _rewrite(item, metadata, model), prepared.values())))
    texts = sorted({query for item in rewritten.values() for queries in (item["strip"], *item.get("split", {}).values()) for query in queries})
    vectors = dict(zip(texts, embed(texts)))
    path.write_text(json.dumps({"key": key, "questions": rewritten, "vectors": vectors}, ensure_ascii=False), encoding="utf-8")
    return rewritten, vectors
