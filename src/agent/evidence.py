"""한 질문에서 확보한 근거와 검색 회차별 순위를 관리한다."""

import re
from dataclasses import dataclass, field

import pandas as pd

from src.common.logging_utils import log_event
from src.rag.context import build_context, document_rows
from src.rag.schemas import RagContext, SearchResult, SourceReference
from src.rag.search.tool import RagSearch

from .state import Hit, SearchRound


@dataclass
class Evidence:
    """이번 실행에만 보관하는 원문과 이미지. 체크포인터에는 출처 식별자만 남긴다."""

    context: RagContext = field(default_factory=lambda: RagContext([], []))
    searches: list[SearchRound] = field(default_factory=list)
    document_citations: dict[str, str] = field(default_factory=dict)
    chunk_citations: dict[str, str] = field(default_factory=dict)
    restored_citations: dict[str, str] = field(default_factory=dict)
    display_ids: list[str] = field(default_factory=list)
    captured_chunks: list[pd.DataFrame] | None = None

    def visual_sources(self) -> dict[str, str]:
        """이번 턴에 실제로 제공한 시각 자료의 내부 인용 번호와 유형."""
        return {
            source["citation_id"]: source["block_type"]
            for source in self.context.sources
            if source.get("block_type") in {"table", "image", "schedule", "diagram"}
        }

    def add(
        self, tool: RagSearch, chunks: pd.DataFrame, *, metadata_only: bool = False
    ) -> None:
        """새 문서와 청크에만 번호를 부여하고 이번 회차의 근거를 추가한다."""
        if chunks.empty:
            return
        new_documents = [
            row["document_id"]
            for row in document_rows(chunks, tool.config.context)
            if row["document_id"] not in self.document_citations
        ]
        documents = {
            key: f"D{index}"
            for index, key in enumerate(new_documents, len(self.document_citations) + 1)
        }
        new_chunks = {}
        if not metadata_only:
            chunks = chunks.drop_duplicates("chunk_id")
            chunks = chunks.loc[~chunks["chunk_id"].isin(self.chunk_citations)]
            new_chunks = {
                key: f"C{index}"
                for index, key in enumerate(
                    chunks["chunk_id"], len(self.chunk_citations) + 1
                )
            }
        if not documents and not new_chunks:
            return
        addition = build_context(
            chunks,
            tool.config.context,
            project_root=tool.config.project_root,
            document_citations=documents,
            chunk_citations=new_chunks,
        )
        self.document_citations.update(documents)
        self.chunk_citations.update(new_chunks)
        self.context.content.extend(addition.content)
        self.context.sources.extend(addition.sources)

    def reuse(self, tool: RagSearch, sources: list[SourceReference]) -> bool:
        """직전 인용을 모두 복원했을 때만 이번 질문의 근거로 사용한다."""
        restored = Evidence()
        for source in sources:
            row = tool.read_source(source)
            if row is None:
                return False
            restored.add(
                tool, pd.DataFrame([row]), metadata_only="chunk_id" not in source
            )
        supplied = {
            s.get("chunk_id", s["document_id"]) for s in restored.context.sources
        }
        if not all(s.get("chunk_id", s["document_id"]) in supplied for s in sources):
            return False
        self.context = restored.context
        self.document_citations = restored.document_citations
        self.chunk_citations = restored.chunk_citations
        return True

    def cited_sources(self, answer: str) -> list[SourceReference]:
        """답변에서 직접 인용한 실제 출처만 등장 순서대로 반환한다."""
        sources = {s["citation_id"]: s for s in self.context.sources}
        ids = dict.fromkeys(re.findall(r"\[([DC]\d+)\]", answer))
        return [sources[key] for key in ids if key in sources]

    def record(
        self,
        query: str,
        result: SearchResult,
        *,
        method: str = "rag",
        missing: str = "",
    ) -> None:
        """도구 내부 RRF의 순위와 최종 컨텍스트의 번호를 별개로 기록한다."""
        ids = {s.get("chunk_id"): s["citation_id"] for s in self.context.sources}
        hits = [
            Hit(
                rank=int(row.rank),
                chunk_id=row.chunk_id,
                document_id=row.document_id,
                block_id=row.block_id,
                type=row.type,
                citation_id=ids.get(row.chunk_id),
            )
            for row in result.chunks.itertuples(index=False)
        ]
        selection = result.selection
        search = SearchRound(
            number=len(self.searches) + 1,
            query=query,
            method=method,
            missing=missing,
            document_ids=selection.document_ids if selection else None,
            candidates=selection.candidates if selection else (),
            selection_reason=selection.reason if selection else None,
            hits=hits,
        )
        self.searches.append(search)
        if self.captured_chunks is not None and not result.chunks.empty:
            self.captured_chunks.append(
                result.chunks.assign(search_round=search["number"])
            )
        log_event(__name__, "agent_search_completed", **search)
