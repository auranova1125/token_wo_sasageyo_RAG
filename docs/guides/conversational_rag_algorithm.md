# 대화형 rag 에이전트 알고리즘

에이전트는 사용자의 질문을 해석하고, RAG 도구로 근거를 찾은 뒤 답변·재검색·되묻기·보류 중 하나를 선택한다. 한 질문에서 검색 도구를 최대 4회 호출한다. 이미 찾은 근거는 다음 검색에서도 유지한다.

**두 판단을 구분하면 실행 흐름을 읽기 쉽다.** `Plan.scope`는 이전 대화에 비춰 검색 범위를 어떻게 바꿀지 정한다. 실제 문서 ID는 메타데이터 필터가 확정한다. `Decision.action`은 검색 결과를 본 뒤 무엇을 할지 정한다. 파이썬 코드가 두 판단에 필요한 조건을 검사하고, LangGraph는 `state["action"]`을 읽어 다음 함수를 실행한다.

[에이전트 실행법](../../src/agent/MODULE_GUIDE.md) · [검색 설정](../../configs/rag.yaml) · [기존 단일 질문 경로](../../src/rag/MODULE_GUIDE.md)

## 1. 질문 한 건의 실행 단위

`open_agent()`가 검색 도구와 SQLite 체크포인터를 열고 그래프를 컴파일한다. 이후 사용자가 질문할 때마다 `run_agent()`가 같은 그래프를 실행한다. 아래는 [agent/pipeline.py의 실행 코드](../../src/agent/pipeline.py#L107-L121)다.

```python
evidence = Evidence()
state = agent.graph.invoke(
    {"question": question},
    {"configurable": {"thread_id": thread_id}},
    context=Turn(agent.tool, agent.model, evidence),
)
```

같은 `thread_id`로 실행하면 LangGraph가 이전 상태를 복원하고 새 `question`을 반영한다. `Evidence()`는 질문마다 새로 만든다. 따라서 같은 대화에서도 검색 횟수와 출처 번호는 매번 초기화된다.

### `turn = runtime.context`가 하는 일

`Turn(agent.tool, agent.model, evidence)`는 검색 도구, 판단과 답변에 쓰는 모델, 이번 질문의 근거를 담은 객체다. `invoke()`에 `context=`로 전달하면 LangGraph가 각 노드의 `runtime.context`에서 같은 객체를 꺼내 쓸 수 있게 한다.

```python
def search(state: AgentState, runtime: Runtime[Turn]) -> AgentState:
    turn = runtime.context
```

`turn`은 `runtime.context`에 붙인 짧은 이름이다. 대입하는 순간 새 객체를 만들거나 복사하지 않는다. 따라서 `turn.tool.search(...)`와 `runtime.context.tool.search(...)`는 같은 검색 도구를 호출한다.

예를 들어 `search()`에서 `turn.evidence.add(...)`로 원문을 추가하면 `decide()`에서 같은 `turn.evidence.context`를 읽을 수 있다. 이때 **`runtime.context`는 실행에 필요한 객체 묶음**이고, **`turn.evidence.context`는 모델에 전달할 문서 근거**다.

| 이름 | 내용 | 유지 범위 |
| --- | --- | --- |
| `state` | 질문, 대화 이력, 사업 ID, 후보, 직전 인용, 검색어, 다음 행동 | SQLite 체크포인터가 스레드별로 저장 |
| `runtime.context` | `Turn` 객체의 `tool`, `model`, `evidence` | 이번 `invoke()`의 모든 노드가 공유 |
| `turn.evidence.context` | 모델에 보낼 텍스트·이미지와 출처 목록 | 이번 질문의 검색 회차마다 누적 |

노드가 반환한 딕셔너리는 기존 `state`에 반영된다. 예를 들어 `search()`가 `{"action": "decide", "documents": documents, "candidates": ()}`를 반환하면 세 필드가 갱신되고 기존 질문은 남는다. 원문과 이미지는 `Evidence`에 보관하므로 다음 노드에 반환할 필요가 없다. [상태 형식](../../src/agent/state.py#L44-L67) · [검색 노드](../../src/agent/pipeline.py#L23-L60)

## 2. 질문 해석과 사업 범위 결정

`plan()`은 첫 질문을 그대로 검색에 전달한다. 전체 사업·문서를 명시하면 `all`, 그 외에는 `new`다. 후속 질문에서만 최근 6개 질답, 사업 범위, 후보, 되묻기 전 질문, 직전 인용을 모델에 전달해 독립 질문과 `scope`를 받는다.

```mermaid
flowchart TD
    A["run_agent · 질문과 thread_id"] --> H0{"S 번호 요청인가?"}
    H0 -->|예| U["scope = source · 현재 대화방의 출처 조회"]
    U --> Z
    H0 -->|아니요| X{"첫 질문인가?"}
    X -->|예| Y{"전체 사업·문서를 명시했는가?"}
    Y -->|예| W
    Y -->|아니요| N
    X -->|아니요| B["plan · 대화에서 생략된 정보 복원"]
    B --> S{"Plan.scope"}
    S -->|new| N["이전 범위 해제 · 새 사업 지정 필요"]
    S -->|all| W["이전 범위 해제 · 전체 검색 허용"]
    S -->|expand| E["이전 사업 유지 · 새 사업 추가 요청"]
    S -->|inherit| I["이전 사업 유지 요청"]
    S -->|narrow| L["기존 사업 또는 후보 내에서 축소 요청"]
    S -->|reuse| R{"직전 인용을 모두 복원했는가?"}
    S -->|clarify| Q["action = clarify"]
    R -->|예| D["action = answer"]
    R -->|아니요| F["이전 사업이 있으면 inherit · 없으면 new"]
    N --> T["action = search"]
    W --> T
    E --> T
    I --> T
    L --> T
    F --> T
    T --> H["search · 질문과 scope를 RAG에 전달"]
    H --> M{"메타데이터 필터가 범위를 확정했는가?"}
    M -->|예| P["전체 또는 특정 문서에서 검색 · decide로 이동"]
    M -->|아니요| Q
    Q --> Z["finish 노드"]
    D --> Z
```

| `Plan.scope` | 질문 예시 | 코드가 적용하는 범위 |
| --- | --- | --- |
| `new` | “철도 용역은?” | 이전 질문의 의도를 복원하고 새 사업을 필터로 찾는다. |
| `inherit` | “그 사업의 구축 기간은?” | 직전에 확정한 문서 ID를 그대로 쓴다. |
| `narrow` | “두 사업 중 고려대만 알려줘.” | 필터가 기존 사업 또는 되묻기 후보 안에서만 조건을 대조한다. 한 건으로 좁혀지지 않으면 되묻는다. |
| `expand` | “철도 용역도 같이 비교해줘.” | 필터가 찾은 새 문서 ID와 이전 ID를 합친다. |
| `all` | “전체 사업 중 제출 기한이 10월인 사업은?” | 이전 범위를 해제하고 현재 질문으로 필터를 실행한다. 조건이 없으면 전체 문서를 검색한다. |
| `reuse` | “그 금액의 10%는?” | 직전 답변에서 인용한 문서나 청크를 ID로 다시 읽는다. 모두 복원하면 벡터 검색을 생략한다. |
| `clarify` | “제출 기한은?” | 대상이 모호하면 되묻고 다음 질문에서 보충할 내용을 기다린다. |

`plan()`이 반환한 `standalone`은 최종적으로 답할 독립 질문이다. `query`는 이번 검색에 사용할 문장이다. 첫 검색에서는 둘이 같고, 재검색에서는 `query`만 바뀐다.

**범위 판단의 한계**도 있다. 이전 사업이 여러 개일 때 “그 사업”이 모호하다는 판단은 모델에 맡긴다. 모델이 `inherit`를 반환하면 필터는 이전 ID가 현재 문서 목록에 있는지 확인하고 모두 사용한다. 또한 `all`은 검색 범위를 풀어 주지만 상위 10개 검색만으로 전체 사업의 최솟값이나 최댓값을 확정하기는 어렵다.

## 3. 검색 도구 호출과 에이전트 루프

문서 범위는 세 가지 상태로 구분한다. **선택 전**에는 이전 대화의 ID가 참고값으로 남아 있다. 첫 검색에서 필터가 **전체 문서**를 확정하면 `documents=None`, **특정 문서**를 확정하면 `documents=("F001",)`처럼 기록한다. 재검색에서 `fixed`는 이 선택을 유지하라는 도구 호출 옵션이다.

LangGraph는 [그래프 연결 코드](../../src/agent/pipeline.py#L94-L104)에 따라 `plan → search → decide`를 실행한다. `decide`가 재검색을 선택하면 `search`로 돌아간다. 아래 순서도는 각 노드 안의 조건까지 표시한다.

```mermaid
flowchart TD
    S["search · 검색 방식 선택"] --> T{"첫 검색인가?"}
    T -->|예| V["scope에 따라 메타데이터 필터에서 문서 선택"]
    T -->|아니요| W["fixed · 확정한 범위 유지"]
    V --> M{"문서 선택 안내가 있는가?"}
    W --> L{"method"}
    L -->|rag| R
    L -->|keyword| I["같은 문서에서 핵심어 확인"]
    L -->|neighbor| N["선택한 출처 주변 확인"]
    I --> E
    N --> E
    M -->|예| Q["action = clarify"]
    M -->|아니요| R["유형별 멀티쿼리 · RRF · 보강 · 리랭킹 10개"]
    R --> E["Evidence.add · 새 근거 누적"]
    E --> K["Evidence.record · 회차별 순위 기록"]
    K --> J["decide · 독립 질문과 누적 근거 검토"]
    J --> D{"Decision.action"}
    D -->|search| C{"4회 미만이고 새 단서가 있는가?"}
    C -->|예| U["state.query 갱신"]
    U --> S
    C -->|아니요| B["action = abstain"]
    D -->|answer| H{"제공할 근거가 있는가?"}
    H -->|예| A["action = answer"]
    H -->|아니요| B
    D -->|clarify| Q
    D -->|abstain| B
    Q --> F["finish · 되묻기"]
    A --> G["finish · 답변 생성"]
    B --> P["finish · 확인 가능한 부분과 보류 안내"]
    F --> X["이력과 직전 인용 저장 · AgentResult 반환"]
    G --> Y["근거가 있는 답변의 인용 검수"]
    P --> Y
    Y --> X
```

### 검색 도구 한 번의 내부 처리

1. **문서 선택**
   첫 검색은 `scope`와 이전 문서 ID, 후보를 `MetadataFilter.select()`에 전달한다. `inherit`은 기존 ID를 검증해 그대로 쓰고, 나머지는 질문에서 조건을 추출해 해당 범위의 문서 목록과 대조한다. 필터가 안내 문구를 반환하면 검색을 중단한다. 검색에 성공하면 `search()`가 확정된 문서 ID를 `state["documents"]`에 기록한다. 재검색은 `scope="fixed"`로 호출하므로 전체 문서로 확정한 `None`도 유지된다. [검색 도구](../../src/rag/search/tool.py#L57-L109) · [문서 선택](../../src/rag/search/metadata_filter.py#L405-L479)
2. **검색 방식 선택**
   첫 회차에는 `rag`를 사용한다. 재검색에서는 `decide()`가 누락된 항목과 방법을 지정한다. [검색 노드](../../src/agent/pipeline.py) · [추가 조회](../../src/rag/search/followup.py)

   | 방법 | 조건 | 처리 |
   | --- | --- | --- |
   | `rag` | 다른 표현이나 조항을 찾아야 함 | 확정된 범위에서 원본과 재표현을 검색한다. 후보 30개를 결합하고 유형별 1위를 보강한 뒤 10개를 선택한다. |
   | `keyword` | 문서 하나에서 질문에 나온 구체적인 용어가 필요함 | 공백과 기호를 정리하고 핵심어가 모두 나오는 청크를 원문 순서로 찾는다. |
   | `neighbor` | 관련 조항은 있으나 내용이 이어짐 | 출처 C 번호를 지정한다. 같은 블록 앞뒤 조각을 우선하고, 블록을 넘을 때는 동일 섹션의 직전·직후 텍스트만 추가한다. |

3. **회차별 순위**
   RAG는 한 회차 안에서만 RRF를 적용한다. 직접 조회는 벡터 거리가 없으며 기존에 전달된 청크를 제외한다. 다른 C 번호는 각각 추가 조회할 수 있다. 검색 결과가 비었으면 남은 횟수와 새 단서를 보고 다른 방법을 선택하거나 보류한다.
4. **근거 누적**
   `Evidence.add()`는 문서 ID와 청크 ID를 기준으로 중복을 제거하고 새 근거에만 `D`, `C` 번호를 부여한다. `build_context()`는 해당 번호로 원문과 이미지를 구성한다. `Evidence.record()`는 회차별 순위와 출처 번호를 함께 기록한다. [근거 관리](../../src/agent/evidence.py#L25-L62) · [컨텍스트 구성](../../src/rag/context.py#L56) · [순위 기록](../../src/agent/evidence.py#L90-L114)

### 다음 행동을 결정하는 조건

`decide()`는 독립 질문, 이전 검색어 목록, 선택한 사업, 남은 검색 횟수와 누적 원문·이미지를 모델에 전달한다. 모델이 반환한 `Decision.action`을 코드에서 한 번 더 검사한다. [판단 코드](../../src/agent/decision.py#L175-L214)

| `Decision.action` | 조건과 처리 |
| --- | --- |
| `search` | 누락된 항목과 검색 방식에 맞는 검색어·핵심어·출처 번호를 받는다. 이미 4회 검색했거나 검색어가 비어 있거나 반복되면 `abstain`으로 바꾼다. |
| `answer` | 근거가 있으면 답변을 생성한다. 출처가 하나도 없으면 `abstain`으로 바꾼다. |
| `clarify` | 사용자가 알려줘야 할 대상이나 조건을 되묻는다. |
| `abstain` | 추가 검색 단서가 없거나 자료에서 확인할 수 없는 경우에 선택한다. |

중복은 검색 방식별로 비교한다. 표현이 달라도 같은 의미인지는 모델이 판단한다. 네 번째 검색 후 근거가 충분하다면 `answer`로 끝낼 수 있다.

## 4. 두 번 검색하는 질문의 실행 예시

직전 대화에서 고려대 사업을 선택한 상태로 “그 사업의 예산과 구축 기간은?”이라고 묻는 상황을 가정한다. 청크 이름과 검색 순위는 [회차별 순위 검증 테스트](../../tests/test_agent.py#L133-L170)의 예시를 사용했다.

| 단계 | 상태 변화 | 누적 근거 |
| --- | --- | --- |
| `plan` | `scope=inherit`로 이전 사업을 유지한다. `standalone`과 `query`는 모두 “고려대 사업의 예산과 구축 기간은?”이다. | 없음 |
| 첫 검색 | 1위 청크 `a`, 2위 청크 `b`를 찾는다. | `D1`, `C1`, `C2` |
| 첫 판단 | 예산은 확인했고 구축 기간이 부족하다. `action=search`로 정하고 `query`를 “구축 기간”으로 바꾼다. | 유지 |
| 두 번째 검색 | 1위 청크 `c`는 새 출처 `C3`를 받는다. 2위 청크 `a`는 기존 `C1`을 유지한다. | `D1`, `C1`, `C2`, `C3` |
| 두 번째 판단 | `action=answer`로 결정한다. | 유지 |
| `finish` | 최초의 독립 질문에 답한다. 예산에 `[D1]`, 구축 기간에 `[C3]`을 인용했다면 두 출처를 다음 질문용으로 저장한다. | 제공 출처 4개, 인용 출처 2개 |

두 번째 회차의 1위가 `C3`인 이유는 `C`가 이번 질문에서 근거를 추가한 순서를 나타내기 때문이다. 회차별 순위는 `AgentResult.searches`에서 확인한다.

## 5. 최종 답변과 다음 질문

`finish()`는 `clarify`이면 되묻는 문구를 반환하고 `pending_question`에 독립 질문을 저장한다. 근거가 없으면 확인 불가 문구를 반환한다. 일부 근거가 있는 `abstain`은 확인한 부분과 부족한 부분을 구분하도록 답변 모델에 지시한다. [최종 처리](../../src/agent/generation.py#L35-L66)

`open_agent()`는 검색 도구와 별도로 받은 모델을 `AgentModel`에 담는다. `finish()`는 `turn.model.answer_model`로 답변을 생성한다. 답변 모델에는 단일 RAG와 같은 `generation.prompt_version`의 프롬프트, 독립 질문과 누적 컨텍스트를 전달한다. 대화 이력은 `plan()`이 질문을 복원할 때 사용한다. [답변 프롬프트](../../src/rag/prompts.py) · [메시지 구성](../../src/common/model.py#L14-L37)

검수가 켜져 있으면 `finish()`가 답변 생성 후 인용을 확인한다. 근거를 검증한 인용 번호만 바꾸고 검수본을 이력에 저장한다. 답변을 반환할 때는 제공한 출처 전체를 `sources`에, 본문에 등장하는 유효한 인용 ID를 `cited_ids`에 담는다. `last_sources`에는 해당 인용의 원본 식별 정보를 저장한다. 다음 질문이 “그 금액의 10%는?”이면 `reuse`로 선택된 출처를 다시 읽어 새 번호를 부여한다. [인용 추출과 복원](../../src/agent/evidence.py#L64-L88) · [결과 반환](../../src/agent/pipeline.py#L122-L144)

검색 상한은 LLM 호출 횟수와 별개다. 한 번의 RAG 검색에도 여러 질문의 임베딩과 리랭킹이 포함된다. `keyword`와 `neighbor`는 직접 조회하며 `decide()`는 누적된 근거를 다시 확인한다.


## 출처 번호와 후속 조회

검수한 답변에서 실제 인용을 추린 후 `number_sources()`가 실행별 D·C 번호를 스레드별 S 번호에 연결한다. 한 답변의 내부 번호와 표시 번호는 `history`에 남고, 누적 출처는 `source_registry`에 저장한다. 같은 청크가 다른 순위로 검색되어도 같은 표시 번호를 사용한다.

S 번호 요청은 `plan()`에서 감지해 `finish()`로 이동한다. `lookup_sources()`는 현재 대화의 출처만 원문으로 복원한다. 직접 조회는 코드가 처리하고, 인용 설명은 해당 출처가 쓰인 답변과 원문을 모델에 전달한다. 확인할 수 없는 출처는 안내하고, 근거가 일부만 있을 때는 확인된 범위를 표시한다.
