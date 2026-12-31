"""질문이 가리키는 문서를 메타데이터로 고른다. LLM은 양식을 채우고 비교는 코드가 한다."""

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from openai import OpenAI
from pydantic import BaseModel

from src.common.local_vlm import LocalVLMClient, parse_structured
from src.common.logging_utils import log_event

from ..config import MetadataFilterConfig

FILTER_PROMPT_VERSION = "metadata-filter-v8"

FILTER_PROMPT = """사용자의 질문을 읽고, 어느 사업이나 기관의 문서를 묻는지 찾아 양식을 채운다.
질문에 답하지 않는다.

[채우기 전에 확인할 것]
모든 칸은 null에서 시작한다. 아래 세 가지를 모두 만족하는 값만 적는다. 하나라도 확실하지 않으면 null로 둔다.
1. 질문에 직접 나온 값이다. 다른 칸이나 알고 있는 지식으로 짐작한 값이 아니다.
2. 질문이 그 칸의 뜻으로 말한 값이다. 모양이 비슷하다는 이유만으로 적지 않는다.
3. 어느 문서인지 고르는 단서다. 알고 싶은 답이나, 문서 안에서 찾아볼 위치가 아니다.
빈칸은 틀린 것이 아니다. 잘못 채운 칸 하나가 맞는 문서를 돌려보내게 한다.

[어느 칸에도 적지 않는 것]
- 문서 안의 번호: 요구사항 번호, 표·서식·별지·조항·쪽 번호, 법령이나 고시의 번호
- 문서 안의 이름: 표, 서식, 제출 서류, 기능, 화면, 부서의 이름
- 문서 안의 금액과 날짜: 보증금, 벌금, 하도급 기준 금액, 사업 기간, 제출 기한
- 질문이 뜻을 물어본 단어

[칸마다 적는 기준]
- project_names: 질문이 사업명이나 그 일부를 말했을 때만 적는다. [사업명 목록]에 있는 이름을 처음부터 끝까지 글자 그대로 쓴다. 줄여 말해도 목록에서 하나로 정해지면 적는다. 기관명, 금액, 날짜만 말한 질문에서 사업명을 골라 적지 않는다.
- organizations: 질문이 발주 기관으로 말한 이름. 줄여 말했거나 목록의 이름에 괄호가 더 붙어 있어도, [기관명 목록]에서 하나로 정해지면 목록에 있는 이름을 글자 그대로 쓴다. 사업명을 보고 기관명을 채우지 않는다.
- unmatched_names: 질문이 사업이나 기관으로 부른 이름인데, 줄여 말한 것까지 따져 봐도 두 목록에 없는 것. "○○ 사업"처럼 이름으로 불렀으면 summary_keywords가 아니라 여기에 적는다. 질문에 나온 그대로 쓴다.
- budget: 질문이 사업 전체의 금액으로 말한 값. "50억짜리 사업"처럼 하나로 말했을 때 원 단위 정수로 쓴다.
- budget_min, budget_max: "10억 이상", "5억 이하"처럼 범위로 말한 사업 전체의 금액. 이때 budget은 null로 둔다.
- deadline_from, deadline_to: 질문이 입찰 마감일이라고 말한 날짜의 범위. "2024년 6월에 마감한"이면 2024-06-01과 2024-06-30이다. 하루를 말하면 둘 다 그날을 쓴다.
- published_from, published_to: 질문이 공고일이라고 말한 날짜의 범위. 쓰는 방법은 마감일과 같다.
- bid_start_from, bid_start_to: 질문이 입찰 시작일이라고 말한 날짜의 범위. 쓰는 방법은 마감일과 같다.
- notice_id: 질문이 "공고번호"나 "공고"라고 부른 번호. 질문에 나온 그대로 쓴다.
- notice_round: 질문이 "공고 차수"나 "차수"라고 부른 숫자.
- summary_keywords: 질문이 사업명 대신 하는 일로 사업을 가리킬 때, 그 일을 나타내는 핵심 단어. 사업명을 적었으면 null로 둔다.

[헷갈릴 때]
- 금액, 날짜, 번호가 무엇인지 알려 달라는 질문은 단서가 아니므로 null로 둔다.
- 사업명에 들어 있는 연도는 날짜 칸에 적지 않는다. 연도를 알 수 없는 날짜는 null로 둔다.
- 문서를 고르는 조건들이 서로 맞지 않아 보여도 고치지 않는다. 질문에 나온 대로 적는다."""


class QueryConditions(BaseModel):
    """LLM이 채우는 양식. None은 질문이 그 조건을 말하지 않았다는 뜻이다."""

    project_names: list[str] | None  # 사업명
    organizations: list[str] | None  # 발주 기관명
    budget: int | None  # 하나로 말한 금액(원)
    unmatched_names: list[str] | None  # 목록에서 못 찾은 사업명·기관명
    budget_min: int | None  # 금액이 이 값 이상
    budget_max: int | None  # 금액이 이 값 이하
    deadline_from: date | None  # 입찰 마감일이 이날부터
    deadline_to: date | None  # 입찰 마감일이 이날까지
    published_from: date | None  # 공고일이 이날부터
    published_to: date | None  # 공고일이 이날까지
    notice_id: str | None  # 공고 번호
    notice_round: int | None  # 공고 차수
    bid_start_from: date | None  # 입찰 시작일이 이날부터
    bid_start_to: date | None  # 입찰 시작일이 이날까지
    summary_keywords: list[str] | None  # 사업 내용을 가리키는 핵심 단어


@dataclass(frozen=True)
class DocumentInfo:
    """문서를 고를 때 비교하는 값. None이나 빈 글자는 메타데이터가 비어 모른다는 뜻이다."""

    project_name: str
    organizations: tuple[str, ...]
    budget: int | None
    deadline: str
    published: str
    bid_start: str
    notice_id: str | None
    notice_round: int | None
    summary: str
    body: tuple[str, ...]  # 문단·표·그림 설명. 메타데이터에 없는 이름을 찾을 때 쓴다.


@dataclass(frozen=True)
class DocumentSelection:
    """고른 문서와 이유. document_ids가 None이면 전체에서 검색한다.

    message가 있으면 답변하지 않고 이 안내 문구를 돌려준다.
    """

    reason: str
    document_ids: tuple[str, ...] | None = None
    candidates: tuple[str, ...] = ()
    message: str | None = None


Catalog = dict[str, DocumentInfo]
SearchScope = Literal["new", "inherit", "narrow", "expand", "all"]

NO_CONDITION = "조건 없음"
NOT_FOUND = "맞는 사업 없음"
AMBIGUOUS = "맞는 사업이 여러 개"
PROJECT_MISMATCH = "사업과 기관이 어긋남"
VALUE_MISMATCH = "말한 조건이 문서와 다름"

_COMMON_WORDS = {"사업", "용역", "구축", "프로젝트"}
_EXACT_FIELDS = (
    "budget",
    "budget_min",
    "budget_max",
    "deadline_from",
    "deadline_to",
    "published_from",
    "published_to",
    "notice_id",
    "notice_round",
    "bid_start_from",
    "bid_start_to",
)


def _clean(text: str) -> str:
    """눈에 같아 보이는 한글이 다르게 저장된 경우를 맞춘다."""
    return unicodedata.normalize("NFC", text).strip()


def _words(texts: list[str]) -> set[str]:
    """비교할 단어만 남긴다. 어느 사업에나 있는 말은 뺀다."""
    words = re.findall(r"[0-9a-z가-힣]+", _clean(" ".join(texts)).lower())
    return set(words) - _COMMON_WORDS


def _block_text(block: dict[str, Any]) -> str:
    if block["type"] == "image":
        text = (block.get("attributes") or {}).get("generated_image_caption") or ""
    else:
        text = block["content"]
    return _clean(text).lower()


def load_catalog(directory: Path) -> Catalog:
    """파싱 문서의 메타데이터와 본문을 문서 ID별로 읽는다. API·DB는 쓰지 않는다."""
    catalog: Catalog = {}
    for path in sorted(directory.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        metadata = document["metadata"]
        budget = metadata.get("budget")
        catalog[document["document_id"]] = DocumentInfo(
            project_name=_clean(metadata.get("project_name") or ""),
            organizations=tuple(
                _clean(name) for name in metadata.get("organization") or []
            ),
            # 0원과 1원은 실제 금액이 아니라 금액을 적지 않은 공고다.
            budget=budget if (budget or 0) > 1 else None,
            deadline=(metadata.get("bid_end_date") or "")[:10],
            published=(metadata.get("published_date") or "")[:10],
            bid_start=(metadata.get("bid_start_date") or "")[:10],
            notice_id=metadata.get("notice_id"),
            notice_round=metadata.get("notice_round"),
            summary=_clean(metadata.get("summary") or "").lower(),
            body=tuple(_block_text(block) for block in document["blocks"]),
        )
    if not catalog:
        raise FileNotFoundError(f"메타데이터를 읽을 파싱 문서가 없습니다: {directory}")
    return catalog


def build_instructions(catalog: Catalog) -> str:
    """지시문 뒤에 사업명과 기관명 목록을 붙인다.

    둘을 짝지어 보여 주지 않는다. 짝을 보면 LLM이 어긋난 조건을 스스로 고칠 수 있다.
    """
    projects = sorted({d.project_name for d in catalog.values() if d.project_name})
    organizations = sorted({o for d in catalog.values() for o in d.organizations})
    return "\n".join(
        [
            FILTER_PROMPT,
            "\n[사업명 목록]",
            *projects,
            "\n[기관명 목록]",
            *organizations,
        ]
    )


def _full_name(name: str, catalog: Catalog) -> str:
    """LLM이 사업명 일부를 빼고 적었을 때, 딱 한 사업명의 일부이면 원래 이름을 쓴다."""
    name = _clean(name)
    matched = {
        d.project_name for d in catalog.values() if name and name in d.project_name
    }
    return matched.pop() if len(matched) == 1 else name


def _inside(value, start, end) -> bool | None:
    """범위 안이면 True, 밖이면 False. 조건이 없으면 True, 문서 값을 모르면 None."""
    if start is None and end is None:
        return True
    if not value:
        return None
    return (start is None or value >= start) and (end is None or value <= end)


def _fits(document: DocumentInfo, conditions: QueryConditions) -> bool | None:
    """모든 조건이 맞으면 True, 하나라도 다르면 False, 비어 있어 모르면 None."""

    def days(name):
        values = (getattr(conditions, f"{name}_{side}") for side in ("from", "to"))
        return [value.isoformat() if value else None for value in values]

    low, high = conditions.budget_min, conditions.budget_max
    if conditions.budget is not None:  # 하나로 말한 금액은 10% 안쪽이면 같다고 본다.
        low, high = conditions.budget * 0.9, conditions.budget * 1.1
    answers = [
        _inside(document.budget, low, high),
        _inside(document.deadline, *days("deadline")),
        _inside(document.published, *days("published")),
        _inside(document.bid_start, *days("bid_start")),
    ]
    for field in ("notice_id", "notice_round"):
        wanted, value = getattr(conditions, field), getattr(document, field)
        if wanted is not None:
            same = str(value) == str(wanted).strip()
            answers.append(None if value is None else same)
    if False in answers:
        return False
    return None if None in answers else True


def _find_in_body(
    names: list[str], document_ids: list[str], catalog: Catalog
) -> list[str]:
    """이름의 단어가 한 문단·표·그림 설명에 모두 나오는 문서만 남긴다."""
    for name in names:
        words = _words([name])
        document_ids = [
            document_id
            for document_id in document_ids
            if words
            and any(
                all(word in text for word in words)
                for text in catalog[document_id].body
            )
        ]
    return document_ids


def _narrow_by_summary(
    document_ids: list[str], keywords: list[str] | None, catalog: Catalog
) -> list[str]:
    """핵심 단어가 사업 요약에 모두 있는 문서만 남긴다."""
    words = _words(keywords or [])
    return [
        document_id
        for document_id in document_ids
        if words and all(word in catalog[document_id].summary for word in words)
    ]


def select_documents(
    conditions: QueryConditions, catalog: Catalog
) -> DocumentSelection:
    """채운 양식을 문서 메타데이터와 비교해 검색할 문서나 안내 문구를 정한다."""

    def stop(reason, candidates=()):
        candidates = tuple(candidates)
        message = _guide(reason, conditions, candidates, catalog)
        return DocumentSelection(reason, (), candidates, message)

    projects = {_full_name(name, catalog) for name in conditions.project_names or []}
    organizations = {_clean(name) for name in conditions.organizations or []}
    unmatched = conditions.unmatched_names
    by_project = [i for i, d in catalog.items() if d.project_name in projects]
    by_organization = [
        i for i, d in catalog.items() if organizations & set(d.organizations)
    ]
    found = by_project or by_organization

    # 1. 이름을 하나도 말하지 않았으면 나머지 칸으로만 고른다.
    if not projects and not organizations and not unmatched:
        exact = any(getattr(conditions, name) is not None for name in _EXACT_FIELDS)
        matched = [i for i, d in catalog.items() if _fits(d, conditions)]
        narrowed = _narrow_by_summary(matched, conditions.summary_keywords, catalog)
        if not exact and not narrowed:
            return DocumentSelection(NO_CONDITION)
        matched = narrowed or matched
        if len(matched) == 1:
            return DocumentSelection("이름 말고 다른 칸으로 찾음", tuple(matched))
        return stop(AMBIGUOUS, matched) if matched else stop(NOT_FOUND)

    # 2. 이름으로 고르고, 사업과 기관이 서로 맞는지 본다.
    if (projects and not by_project) or (organizations and not by_organization):
        return stop(NOT_FOUND, found)
    if by_project and organizations:
        owners = {o for i in by_project for o in catalog[i].organizations}
        if organizations - owners:
            others = [i for i in by_organization if i not in by_project]
            return stop(PROJECT_MISMATCH, by_project + others)

    # 3. 메타데이터에 없는 이름은 바로 돌려보내지 않고 본문에서 한 번 더 찾는다.
    reason = "이름으로 찾음"
    if unmatched:
        in_body = _find_in_body(unmatched, found or list(catalog), catalog)
        if not in_body:
            return stop(NOT_FOUND, found)
        if not found and len(in_body) > 1:
            return stop(AMBIGUOUS, in_body)
        reason, found = "본문에서 찾음", in_body

    # 4. 나머지 조건으로 좁힌다. 비교 질문은 어느 사업의 조건인지 몰라 좁히지 않는다.
    if len(projects) <= 1:
        fits = {i: _fits(catalog[i], conditions) for i in found}
        left = [i for i in found if fits[i]] or [i for i in found if fits[i] is None]
        if not left:
            return stop(VALUE_MISMATCH, found)
        keywords = conditions.summary_keywords
        found = _narrow_by_summary(left, keywords, catalog) or left
    return DocumentSelection(reason, tuple(found))


def _guide(
    reason: str,
    conditions: QueryConditions,
    candidates: tuple[str, ...],
    catalog: Catalog,
) -> str:
    """답변 대신 보여 줄 안내 문구. 사업명은 실제 목록에서만 가져온다."""
    if reason == AMBIGUOUS:
        lines = [f"조건에 맞는 사업이 {len(candidates)}개입니다. 어느 사업인가요?"]
    elif reason == NOT_FOUND:
        lines = ["해당하는 사업을 찾지 못했습니다."]
        if conditions.unmatched_names:
            lines.append(f"찾지 못한 이름: {', '.join(conditions.unmatched_names)}")
    else:
        lines = [f"말씀하신 조건이 서로 맞지 않습니다. ({reason})"]
    if candidates and reason != AMBIGUOUS:
        lines.append("혹시 이 사업을 찾으시나요?")
    for document_id in candidates[:5]:
        document = catalog[document_id]
        budget = f"{document.budget:,}원" if document.budget else "금액 모름"
        organizations = ", ".join(document.organizations) or "기관 모름"
        lines.append(f"- {document.project_name} ({organizations}, {budget})")
    if len(candidates) > 5:
        lines.append(f"- 그 밖에 {len(candidates) - 5}개")
    return "\n".join(lines)


def extract_conditions(
    question: str, *, instructions: str, model: str, client: OpenAI
) -> QueryConditions:
    """LLM이 질문을 읽고 양식을 채운다. 사용한 토큰을 기록한다."""
    response = parse_structured(
        client,
        model=model,
        instructions=instructions,
        input=question,
        text_format=QueryConditions,
    )
    usage = response.usage
    log_event(
        __name__,
        "token_usage",
        api="chat.completions" if isinstance(client, LocalVLMClient) else "responses",
        model=response.model,
        usage_source="api" if usage is not None else "unavailable",
        usage=(
            vars(usage)
            if isinstance(client, LocalVLMClient)
            else usage.model_dump()
            if usage is not None
            else None
        ),
    )
    if response.output_parsed is None:
        raise ValueError("질문의 조건을 양식으로 받지 못했습니다.")
    return response.output_parsed


class MetadataFilter:
    """문서 목록을 한 번만 읽어 두고 질문마다 검색할 문서를 고른다."""

    def __init__(self, config: MetadataFilterConfig, *, client: OpenAI):
        self._model = config.model
        self._client = client
        self._catalog = load_catalog(config.documents_directory)
        self._instructions = build_instructions(self._catalog)
        log_event(
            __name__,
            "metadata_filter_ready",
            model=config.model,
            prompt_version=FILTER_PROMPT_VERSION,
            document_count=len(self._catalog),
        )

    def project_names(self, document_ids: tuple[str, ...]) -> dict[str, str]:
        """대화에서 확인한 문서 ID에 해당하는 현재 사업명을 반환한다."""
        return {
            key: self._catalog[key].project_name
            for key in document_ids
            if key in self._catalog
        }

    def select(
        self,
        question: str,
        *,
        scope: SearchScope = "all",
        previous: tuple[str, ...] = (),
        candidates: tuple[str, ...] = (),
    ) -> DocumentSelection:
        """대화의 범위 변경 요청을 실제 문서 ID 또는 되묻기 안내로 변환한다."""
        if scope == "inherit":
            if previous and all(key in self._catalog for key in previous):
                return DocumentSelection("이전 사업 유지", previous)
            return DocumentSelection(
                "사업 미지정", (), message="어느 사업에 대해 질문하셨나요?"
            )

        catalog = self._catalog
        instructions = self._instructions
        if scope == "narrow":
            allowed = candidates or previous
            catalog = {
                key: self._catalog[key] for key in allowed if key in self._catalog
            }
            if not catalog:
                return DocumentSelection(
                    "사업 미지정", (), message="어느 사업에 대해 질문하셨나요?"
                )
            instructions = build_instructions(catalog)

        def resolve(prompt: str) -> tuple[QueryConditions, DocumentSelection]:
            parsed = extract_conditions(
                question, instructions=prompt, model=self._model, client=self._client
            )
            return parsed, select_documents(parsed, catalog)

        attempts = 1
        try:
            conditions, selection = resolve(instructions)
            has_name = (
                conditions.project_names
                or conditions.unmatched_names
                or conditions.organizations
            )
            if (
                scope in {"new", "all"}
                and has_name
                and selection.reason in {NOT_FOUND, AMBIGUOUS}
            ):
                log_event(
                    __name__,
                    "metadata_filter_retry",
                    scope=scope,
                    reason=selection.reason,
                    conditions=conditions.model_dump(mode="json", exclude_none=True),
                )
                # 이전 결과나 후보를 모델에 넘기지 않고 같은 목록으로 처음부터 판단한다.
                attempts += 1
                retry_conditions, retry_selection = resolve(
                    "질문의 사업명 일부와 발주 기관명을 각각 목록과 대조하세요. "
                    "사업명을 특정할 수 없으면 임의로 고르지 마세요.\n\n" + instructions
                )
                # 이름이 사라져도 전체 사업으로 검색 범위를 넓히지 않는다.
                if retry_selection.reason != NO_CONDITION:
                    conditions, selection = retry_conditions, retry_selection
        except Exception as error:
            log_event(
                __name__,
                "metadata_filter_failed",
                level=logging.ERROR,
                reason=f"{type(error).__name__}: {error}",
            )
            raise
        if scope == "narrow":
            matched = selection.document_ids
            if matched is None or len(matched) > 1:
                choices = matched or tuple(catalog)
                message = _guide(AMBIGUOUS, conditions, choices, catalog)
                selection = DocumentSelection(AMBIGUOUS, (), choices, message)
            elif selection.message and not selection.candidates:
                choices = tuple(catalog)
                message = _guide(selection.reason, conditions, choices, catalog)
                selection = DocumentSelection(selection.reason, (), choices, message)
        elif scope in {"new", "expand"} and selection.document_ids is None:
            selection = DocumentSelection(
                "사업 미지정", (), message="어느 사업에 대해 질문하셨나요?"
            )
        elif scope == "expand" and selection.document_ids:
            combined = tuple(dict.fromkeys((*previous, *selection.document_ids)))
            selection = DocumentSelection("사업 범위 확대", combined)

        log_event(
            __name__,
            "metadata_filter_completed",
            prompt_version=FILTER_PROMPT_VERSION,
            scope=scope,
            attempts=attempts,
            conditions=conditions.model_dump(mode="json", exclude_none=True),
            result=selection.reason,
            document_ids=selection.document_ids,
            candidates=selection.candidates,
            stopped=selection.message is not None,
        )
        return selection
