import pandas as pd
from langchain_core.runnables import RunnableLambda

from src.rag.pipeline import _compose_chain, run_rag


def test_lcel_keeps_question_chunks_and_sources_across_independent_calls():
    calls = []

    def retrieve(state):
        assert set(state) == {"question"}
        calls.append("retrieve")
        return pd.DataFrame({"chunk_id": ["chunk-001"], "content": [state["question"]]})

    def context(state):
        calls.append("context")
        assert state["chunks"].iloc[0]["content"] == state["question"]
        return {"sources": state["chunks"]["chunk_id"].tolist()}

    def answer(state):
        calls.append("answer")
        assert state["context"]["sources"] == ["chunk-001"]
        return state["question"] + " 답변"

    def result(state):
        calls.append("result")
        assert isinstance(state["chunks"], pd.DataFrame)
        return {"answer": state["answer"], "sources": state["context"]["sources"]}

    chain = _compose_chain(
        retrieval_step=RunnableLambda(retrieve),
        context_step=RunnableLambda(context),
        answer_chain=RunnableLambda(answer),
        result_builder=RunnableLambda(result),
    )
    assert calls == []
    for question in ["제출 기한은?", "사업 예산은?"]:
        assert run_rag(question, chain) == {
            "answer": question + " 답변",
            "sources": ["chunk-001"],
        }
    assert calls == ["retrieve", "context", "answer", "result"] * 2
