import pandas as pd
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableLambda

from src.rag.pipeline import _compose_chain, run_rag
from src.rag.schemas import RagContext, RagResult, SourceReference


def test_lcel_keeps_question_chunks_and_sources_across_independent_calls():
    calls = []
    source: SourceReference = {
        "citation_id": "C1",
        "evidence_type": "image",
        "document_id": "F001",
        "file_name": None,
        "source_path": "data/raw/documents/example.hwp",
        "chunk_id": "chunk-001",
        "block_id": "image-001",
        "position": {"page_start": None},
        "image_path": "data/images/F001/example.png",
    }

    def retrieve(state):
        assert set(state) == {"question"}
        calls.append("retrieve")
        return pd.DataFrame({"chunk_id": ["chunk-001"], "content": [state["question"]]})

    def context(state):
        calls.append("context")
        assert state["chunks"].iloc[0]["content"] == state["question"]
        return RagContext(
            content=[
                {"type": "text", "text": state["question"]},
                {"type": "image", "base64": "AA==", "mime_type": "image/png"},
            ],
            sources=[source],
        )

    def answer(state):
        calls.append("answer")
        assert state["context"].sources == [source]
        # 이미지 파일 판독이나 API 호출 없이 LangChain 메시지 전달 형식을 확인한다.
        message = HumanMessage(content_blocks=state["context"].content)
        assert message.content_blocks[0]["text"] == state["question"]
        assert message.content_blocks[1]["base64"] == "AA=="
        return state["question"] + " 답변"

    def result(state):
        calls.append("result")
        assert isinstance(state["chunks"], pd.DataFrame)
        return RagResult(answer=state["answer"], sources=state["context"].sources)

    chain = _compose_chain(
        retrieval_step=RunnableLambda(retrieve),
        context_step=RunnableLambda(context),
        answer_chain=RunnableLambda(answer),
        result_builder=RunnableLambda(result),
    )
    assert calls == []
    for question in ["제출 기한은?", "사업 예산은?"]:
        assert run_rag(question, chain) == RagResult(
            answer=question + " 답변", sources=[source]
        )
    assert calls == ["retrieve", "context", "answer", "result"] * 2
