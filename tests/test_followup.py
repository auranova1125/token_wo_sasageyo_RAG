import json
from unittest.mock import Mock

from src.rag.search.followup import keyword_search, neighbor_search


def test_keyword_scope_and_neighbors_follow_original_block_order(tmp_path):
    blocks = [
        {"block_id": f"F001-b{i}", "type": kind, "position": {"section": section}}
        for i, (kind, section) in enumerate(
            [("text", "A"), ("table", "A"), ("text", "A"), ("text", "B"), ("text", "A")]
        )
    ]
    (tmp_path / "F001.json").write_text(json.dumps({"blocks": blocks}))
    entries = []
    for index, seq, content in [
        (0, 0, "앞"),
        (1, 0, "교체인력 인건비"),
        (1, 1, "다음"),
        (2, 0, "뒤"),
        (3, 0, "다른 절"),
        (4, 0, "건너뜀"),
    ]:
        b = blocks[index]
        entries.append(
            dict(
                b,
                document_id="F001",
                content=content,
                sequence_in_block=seq,
                position=json.dumps(b["position"]),
                metadata="{}",
                attributes="{}",
            )
        )
    collection = Mock()
    collection.get.return_value = {
        "ids": list("abcdef"),
        "metadatas": entries,
        "documents": [r["content"] for r in entries],
    }
    found = keyword_search(collection, "F001", ["교체 인력", "인건비"], set(), 10)
    assert list(found.chunk_id) == ["b"]
    assert keyword_search(collection, "F001", ["교체 인력", "인건비"], {"b"}, 10).empty
    assert collection.get.call_args.kwargs["where"] == {"document_id": "F001"}

    def neighbors(key, excluded):
        return list(
            neighbor_search(
                collection, {"document_id": "F001", "chunk_id": key}, tmp_path, excluded
            ).chunk_id
        )

    assert neighbors("b", set()) == ["a", "c"]
    assert neighbors("c", {"b"}) == ["d"]
    assert neighbors("d", set()) == []
    assert neighbors("e", set()) == []
