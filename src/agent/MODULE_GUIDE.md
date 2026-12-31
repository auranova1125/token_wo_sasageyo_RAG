# agent 모듈 가이드

`uv run python main.py --agent`로 대화를 시작한다. `/new`는 대화 ID를 새로 발급한다. 종료한 대화는 `uv run python main.py --agent --thread-id <ID>`로 다시 연다. 대화형 검색에는 메타데이터 필터가 필요하다.

```python
from pathlib import Path

from src.agent.pipeline import open_agent, run_agent
from src.common.logging_utils import configure_logging
from src.rag.config import load_config

root = Path.cwd()
config = load_config(root / "configs/rag.yaml", project_root=root)
configure_logging(root / "artifacts/logs/rag.jsonl", logger_name="src")

with open_agent(config) as agent:
    first = run_agent(
        "서민금융 채팅 상담시스템 구축 사업의 예산은?", agent, thread_id="demo"
    )
    capture = {}
    second = run_agent(
        "그 사업의 구축 기간은?", agent, thread_id="demo", capture=capture
    )
    print(second.display_answer, second.display_sources)
```

## 함수 연결

[대화형 rag 에이전트 알고리즘](../../docs/guides/conversational_rag_algorithm.md)에서 범위 결정과 재검색 분기를 순서도로 확인할 수 있다.

대화형 실행은 [RAG 검색 도구](../rag/search/tool.py)에서 순위표를 받고 [공통 컨텍스트 구성](../rag/context.py)으로 원문과 이미지를 읽는다. 답변은 `agent/generation.py`에서 생성한다.

- `agent/pipeline.py`의 LangGraph는 `plan → search → decide → finish` 순서로 진행한다. 범위가 모호하면 되묻고, 직전 인용만으로 충분하면 원본을 조회해 답한다. 청크를 찾지 못하면 다시 검색한다. `decide`에서 새 단서가 있으면 검색을 반복한다. 검색 도구는 같은 질문에서 최초 검색을 포함해 최대 4회 호출한다. 같은 방식으로 같은 대상을 반복하거나 새 단서가 없으면 보류한다.
- `agent/decision.py`는 최근 6개 질답, 확인한 사업, 후보, 되묻기 전 질문을 바탕으로 독립 질문과 범위 변경 방식인 `scope`를 정한다. 새 스레드의 첫 질문은 플래닝 모델을 건너뛰고 원문 그대로 검색한다. 전체 사업·문서가 명시되면 `all`, 그 외에는 `new`로 시작한다. `agent_plan.planner_used`로 모델 호출 여부를 확인한다. 메타데이터 필터가 문서 ID를 확정하고, 검색 노드가 `state["documents"]`에 기록한다. 재검색은 `fixed`로 전체 문서 또는 특정 문서 범위를 유지한다.
- 새 사업 또는 전체 검색에서 메타데이터 필터가 이름으로 사업을 찾지 못하거나 후보가 모호하면 원래 질문과 같은 범위의 목록으로 조건 추출을 한 번 더 시도한다. 재시도 후에도 모호하면 사용자에게 확인한다.
- `decide()`는 빠진 항목 `missing`과 재검색 방식 `method`를 정한다. `rag`는 확정된 범위에서 질의를 바꾼다. `keyword`는 문서 한 건 안에서 질문에 나온 핵심어의 동시 출현을 찾는다. `neighbor`는 C 번호에서 같은 블록의 앞뒤 조각 또는 같은 섹션의 인접 텍스트를 확인한다. 일정표에 주차만 나온 경우에는 더 구체적인 날짜나 기준일을 찾을 단서가 있는지 판단한다.
- `agent/generation.py`는 누적 근거와 단일 RAG의 `generation.prompt_version` 설정으로 답변을 생성한 뒤 `citation_review`가 켜져 있으면 인용을 검수한다. 최종 답변의 출처만 직전 인용으로 보관한다. 되묻기나 근거가 없는 보류는 생성과 검수를 생략한다.
- `agent/evidence.py`는 회차별 순위를 따로 기록하고 문서 ID와 청크 ID로 중복을 제거한다. 답변에는 모든 회차의 근거를 전달한다. `D`와 `C`는 각 질문에서 1부터 시작해 따로 증가한다. 예를 들어 두 번째 검색의 1위 청크가 `C6`일 수 있다.
- `agent/state.py`는 SQLite에 저장할 `AgentState`, 이번 질문에만 쓸 `Turn`, 반환할 `AgentResult`를 정의한다. `capture`를 지정하면 평가용으로 `context`와 `searches`를 담는다.
- `AgentResult.searches`에는 검색 방식, 누락 항목, 검색어, 문서 범위, 후보, 회차별 순위와 출처 번호가 있다. `sources`는 전달한 전체 근거이고 `cited_ids`는 답변에 등장한 실제 출처 ID다. `behavior`는 `answer`, `clarify`, `abstain` 중 하나다.
- `artifacts/agent/checkpoints.sqlite3`에 대화 이력과 마지막 인용 출처를 저장한다. 청크 본문과 원본 이미지는 실행 중에만 사용한다. `artifacts/logs/rag.jsonl`에서 `thread_id`로 대화를, `run_id`로 질문 한 건을 찾는다. `agent_plan`, `agent_search_completed`, `agent_decision`, `agent_answer`에 판단·근거·인용이 남는다.


## 대화방별 출처 조회

`finish()`는 검수된 답변의 실제 인용을 등장 순서대로 `S1`, `S2`로 연결한다. 문서 메타데이터는 문서 ID로, 본문과 이미지는 문서 ID와 청크 ID로 구별한다. 근거 유형이 다르면 별도 출처다. 이미 인용한 근거는 같은 대화에서 번호를 재사용한다.

`AgentResult.answer`와 `cited_ids`는 평가와 후속 질문에서 쓰는 내부 답변과 인용이다. CLI와 UI는 `display_answer`와 `display_sources`를 사용한다. `citation_map`은 이번 실행의 내부 번호와 표시 번호를 연결한다. SQLite의 스레드별 `source_registry`에는 식별자와 원문 위치를, `history`에는 실행 ID, 두 답변과 번호 매핑을 저장한다. PDF의 인쇄 쪽수가 확인되면 `인쇄 5쪽 · 파일 8페이지`처럼 표시한다.

- 표·일정표·도식·이미지를 직접 보여줄 필요가 있으면 `decide()`가 이번 턴의 C 번호를 `display_ids`로 선택한다. `finish()`는 최종 인용에 남은 번호만 S 번호로 바꿔 `AgentResult.attachments`와 대화 이력에 기록한다. 웹 UI가 해당 원문을 답변 아래에 표시한다.
- “S2 다시 보여줘”는 해당 대화에서 원문을 직접 조회한다. 시각 자료는 같은 번호로 다시 첨부한다.
- “S2를 인용한 근거를 설명해줘”는 관련 답변과 해당 원문을 함께 확인한다. 답변을 특정하기 어렵다면 되묻는다.
- 설명 초안에서 모델이 표시 번호를 그대로 쓰면 이번 질문에서 원문을 복원한 번호만 내부 D/C 번호로 바꿔 검수한다. 다른 표시 번호는 `[출처 확인 불가]`로 처리한다.
- 등록되지 않은 번호와 원문 조회 실패를 구별한다. 일부만 확인되면 확인된 자료와 누락을 함께 보여준다.
- 이전 체크포인트에서는 새로 인용한 출처부터 등록한다. 문서가 갱신되면 당시 원문을 재현할 수 있는지 확인하는 기능은 후속 과제다.
