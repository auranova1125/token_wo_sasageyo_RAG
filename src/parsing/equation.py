"""한글 수식 편집기의 식(스크립트)을 읽을 수 있는 글로 바꾼다.

예: 평점=입찰가격평가`배점한도 TIMES LEFT ( {최저입찰가격} over {해당입찰가격} RIGHT )
 → 평점 = 입찰가격평가 배점한도 × (최저입찰가격 / 해당입찰가격)
한글은 식을 "{분자} over {분모}" 같은 글자로 저장한다. 이 프로젝트 문서에 나온 명령만 기호로 바꾸고,
모르는 명령은 버리지 않고 그대로 남긴다.
"""

import re

SYMBOLS = {
    "TIMES": "×",
    "DIV": "÷",
    "CDOTS": "⋯",
    "BULLET": "•",
    "SUM": "∑",
    "SQRT": "√",
    "LEQ": "≤",
    "GEQ": "≥",
    "NEQ": "≠",
    "LEFT": "",
    "RIGHT": "",
    "RM": "",
    "IT": "",
    "BOLD": "",
}
TOKEN = re.compile(r"[{}^_]|[^\s{}^_`~]+")  # `와 ~는 식 안의 빈칸
OPERATOR = re.compile(r"[-+=×÷/]")


def wrap(text):
    """분자·분모·첨자가 여러 항이면 괄호로 묶는다. 이미 전체가 괄호 하나로 묶여 있으면 그대로 둔다."""
    if not OPERATOR.search(text):
        return text
    depth = 0
    for i, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if depth == 0:
            return text if ch == ")" and i == len(text) - 1 else f"({text})"
    return f"({text})"


def parse(tokens):
    """토큰을 "}"나 끝까지 읽어 글 조각을 잇는다."""
    parts = []

    def operand():
        """over·^·_ 뒤에 오는 한 덩어리 ({…} 또는 낱말 하나)."""
        if not tokens:
            return ""
        token = tokens.pop(0)
        return parse(tokens) if token == "{" else SYMBOLS.get(token.upper(), token)

    while tokens:
        token = tokens.pop(0)
        if token == "}":
            break
        if token == "{":
            parts.append(parse(tokens))
        elif token.upper() == "OVER":
            top = parts.pop() if parts else ""
            parts.append(f"{wrap(top)} / {wrap(operand())}")
        elif token in "^_":
            base = parts.pop() if parts else ""
            parts.append(f"{base}{token}{wrap(operand())}")
        elif token.upper() == "SQRT":
            parts.append("√" + wrap(operand()))
        elif symbol := SYMBOLS.get(token.upper(), token):
            parts.append(symbol)
    return tidy(" ".join(p for p in parts if p))


def tidy(text):
    text = re.sub(r"\s*([-+=×÷])\s*", r" \1 ", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return re.sub(r"\s+([)\]])", r"\1", text).strip()


def equation_text(script):
    tokens, parts = TOKEN.findall(script), []
    while tokens:  # 짝이 안 맞는 "}"가 있어도 뒤를 버리지 않는다
        parts.append(parse(tokens))
    return re.sub(r"\s+", " ", " ".join(p for p in parts if p))
