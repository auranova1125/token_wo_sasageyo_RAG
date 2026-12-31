"""실험 D의 입력 검증, KURE 인덱스 구축과 Terra 평가."""

from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter

import pandas as pd

from src.common import kure
from src.common.logging_utils import configure_logging
from src.data_pipeline.chunking import chunk_document
from src.data_pipeline.config import load_config as load_data_config
from src.data_pipeline.embedding import build_embedding_text
from src.data_pipeline.pipeline import run_pipeline
from src.rag.config import load_config as load_rag_config

from .agent import load_dialogues, run_agent_experiment
from .config import load_config
from .dataset import load_questions
from .execution import inspect_index, load_corpus
from .pipeline import evaluate_experiment
from .results import load_json, save_json
from .retrieval import match_retrieval_reference, reference_block


def audit_inputs(documents, chunking, questions=None) -> dict:
    """실제 입력의 길이와 블록별 청크 연결을 검사한다. 임베딩은 호출하지 않는다."""
    rows = []
    table_chunks = []
    for document in documents:
        chunks = chunk_document(
            document,
            chunk_size=chunking.chunk_size,
            chunk_overlap=chunking.chunk_overlap,
            table_max_chars=chunking.table_max_chars,
        )
        blocks = {block["block_id"]: block for block in document["blocks"]}
        table_chunks.append(chunks.loc[chunks["type"].eq("table")])
        for _, chunk in chunks.iterrows():
            block = blocks[chunk.block_id]
            if block["type"] != chunk["type"]:
                raise ValueError(f"블록 타입 불일치: {chunk.block_id}")
            text = build_embedding_text(chunk)
            rows.append(
                {
                    "type": chunk["type"],
                    "block_id": chunk.block_id,
                    "tokens": kure.token_count(text),
                    "chunk_id": chunk.chunk_id,
                }
            )
    frame = pd.DataFrame(rows)
    if frame.empty or not frame.chunk_id.is_unique:
        raise ValueError("입력 청크가 없거나 청크 ID가 중복됩니다.")
    summary = frame.groupby("type").tokens.agg(["count", "max", "median"])
    over = frame.loc[frame.tokens.gt(kure.KURE_LIMIT)]
    split = frame.loc[frame["type"].eq("table")].groupby("block_id").size()
    evidence = []
    if questions is not None:
        source = pd.DataFrame(documents).set_index("document_id")
        tables = pd.concat(table_chunks, ignore_index=True)
        tables["rank"] = tables["sequence_in_block"] + 1
        for question in questions.to_dict(orient="records"):
            for group in question["evidence_groups"]:
                for ref in group["alternatives"]:
                    if (
                        ref["kind"] != "block"
                        or reference_block(source, ref)["type"] != "table"
                    ):
                        continue
                    relevant = tables.loc[tables.block_id.eq(ref["block_id"])]
                    _, complete = match_retrieval_reference(ref, relevant, source)
                    evidence.append(
                        {
                            "question_id": question["question_id"],
                            "block_id": ref["block_id"],
                            "parts": len(relevant),
                            "complete": complete,
                            "direct": any(
                                all(q in text for q in ref["quotes"])
                                for text in relevant.content
                            ),
                        }
                    )
    return {
        "table_evidence": evidence,
        "documents": len(documents),
        "chunks": len(frame),
        "by_type": summary.to_dict(orient="index"),
        "over_limit": over.to_dict(orient="records"),
        "split_tables": int(split.gt(1).sum()),
    }


def validate_inputs(config, data, rag):
    """두 설정이 같은 자료와 DB를 사용하며 실제 평가 근거가 존재하는지 확인한다."""
    if (
        data.input_path != config.documents_directory
        or rag.metadata_filter.documents_directory != data.input_path
        or rag.retrieval.persist_directory != data.storage.persist_directory
        or rag.retrieval.collection_name != data.storage.collection_name
        or rag.retrieval.distance_metric != data.storage.distance_metric
        or rag.retrieval.embedding_model != data.embedding.model
        or data.embedding.model != kure.KURE_MODEL
    ):
        raise ValueError("KURE 적재와 검색 설정이 일치하지 않습니다.")
    documents = load_corpus(data.input_path)
    if len(documents) != 98:
        raise ValueError(f"Terra 문서 98개가 필요합니다. 실제 {len(documents)}개")
    questions = load_questions(
        config.questions_path, documents_directory=data.input_path
    )
    dialogues = config.questions_path.with_name("agent_questions.json")
    turns, _, _ = load_dialogues(dialogues, documents)
    if len(questions) != 30 or len(turns) != 21:
        raise ValueError("평가 대상은 독립 30문항과 연속 대화 21턴입니다.")
    return documents, dialogues, pd.concat([questions, turns], ignore_index=True)


def build_index(data, rag, documents, directory: Path, questions):
    """장치별 적재 성능과 저장된 문서·벡터의 일치 여부를 기록한다."""
    import psutil
    import torch

    audit = audit_inputs(documents, data.chunking, questions)
    save_json(directory / "input_audit.json", audit)
    if any(row["type"] != "table" for row in audit["over_limit"]):
        raise ValueError(
            "일반 표 이외의 입력이 한도를 넘었습니다. input_audit.json을 확인하세요."
        )
    cuda = data.embedding.device == "cuda"
    if cuda:
        torch.cuda.reset_peak_memory_stats()
    started = perf_counter()
    result = run_pipeline(data)
    if cuda:
        torch.cuda.synchronize()
    elapsed = perf_counter() - started
    if result.chunks.embedding.isna().any():
        raise ValueError("임베딩 실패 청크가 있습니다. 적재 로그를 확인하세요.")
    index = inspect_index(rag, documents)
    if (
        index["chunk_count"] != len(result.chunks)
        or index["chunk_count"] != audit["chunks"]
    ):
        raise ValueError("청크 수가 입력과 DB에서 다릅니다.")
    save_json(
        directory / "build.json",
        {
            "index": index,
            "device": data.embedding.device,
            "seconds": elapsed,
            "chunks_per_second": len(result.chunks) / elapsed,
            "device_name": torch.cuda.get_device_name() if cuda else "cpu",
            "gpu_peak_bytes": torch.cuda.max_memory_allocated() if cuda else None,
            "gpu_reserved_peak_bytes": torch.cuda.max_memory_reserved()
            if cuda
            else None,
            "rss_bytes": psutil.Process().memory_info().rss,
            "library_versions": result.chunks.library_versions.iloc[0],
        },
    )


def run_experiments(config, dialogues, directory, *, score=False):
    """질답을 저장하고 명시한 경우에만 별도로 채점한다."""
    record = directory / "comparison.json"
    ids = load_json(record) if record.exists() else {}
    for name, path in (("independent", None), ("dialogues", dialogues)):
        if score and name not in ids:
            raise ValueError(f"{name} 질답 기록이 없습니다.")
        if name not in ids:
            run = run_agent_experiment(config, dialogue_path=path, progress=print)
            ids[name] = {"experiment_id": run.name}
            save_json(record, ids)
        if score and "evaluation_id" not in ids[name]:
            run = config.output_directory / ids[name]["experiment_id"]
            evaluation = evaluate_experiment(
                run, model=config.judge_model, progress=print
            )
            ids[name]["evaluation_id"] = evaluation.name
            save_json(record, ids)
    return ids


def main():
    parser = ArgumentParser(description="KURE 실험 D의 준비와 실행")
    parser.add_argument("stage", choices=("audit", "build", "run", "score", "compare"))
    parser.add_argument("--reference", type=Path, help="실험 C의 comparison.json")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    config = load_config("configs/evaluation_kure.yaml", project_root=root)
    data = load_data_config("configs/data_pipeline_kure.yaml", project_root=root)
    rag = load_rag_config(config.rag_config_path, project_root=root)
    directory = config.output_directory / "kure_d"
    configure_logging(root / "artifacts/logs/kure.jsonl", logger_name="src")
    documents, dialogues, questions = validate_inputs(config, data, rag)
    if args.stage == "audit":
        save_json(
            directory / "input_audit.json",
            audit_inputs(documents, data.chunking, questions),
        )
    elif args.stage == "build":
        build_index(data, rag, documents, directory, questions)
    elif args.stage == "compare":
        from .embedding_comparison import compare_embeddings

        if args.reference is None:
            parser.error("compare에는 --reference로 실험 C의 기록을 지정하세요.")
        compare_embeddings(config, rag, args.reference, directory)
    else:
        from dotenv import load_dotenv

        load_dotenv(root / ".env", override=False)
        if args.stage == "score" and not (directory / "comparison.json").exists():
            parser.error("먼저 실험 D 질답 결과를 준비하세요.")
        print(
            run_experiments(config, dialogues, directory, score=args.stage == "score")
        )


if __name__ == "__main__":
    main()
