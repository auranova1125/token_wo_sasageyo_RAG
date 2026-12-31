from argparse import ArgumentParser
from pathlib import Path
from pprint import pprint

import pandas as pd
import tiktoken
from dotenv import load_dotenv

from src.common import kure
from src.common.logging_utils import configure_logging

from .config import load_config
from .pipeline import run_pipeline
from .schemas import PipelineResult
from .storage import read_chunks

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "configs" / "data_pipeline.yaml"
LOG_PATH = PROJECT_ROOT / "artifacts" / "logs" / "data_pipeline.jsonl"


def prepare_data() -> PipelineResult:
    """로그 출력을 설정하고 데이터 준비를 한 번 실행한다."""
    configure_logging(LOG_PATH, logger_name="src.data_pipeline")
    print(f"로그 파일: {LOG_PATH}")
    config = load_config(CONFIG_PATH, project_root=PROJECT_ROOT)
    return run_pipeline(config)


def print_chunk(chunk: pd.Series) -> None:
    """청크 행의 원본 연결 정보·글자 수·토큰 수를 표시하고 같은 본문은 한 번만 출력한다."""
    content = chunk["content"]
    embedding_text = chunk["embedding_text"]
    if chunk["embedding_model"] == kure.KURE_MODEL:
        token_count = kure.token_count(embedding_text)
    else:
        encoding = tiktoken.encoding_for_model(chunk["embedding_model"])
        token_count = len(encoding.encode(embedding_text, disallowed_special=()))
    print(f"청크 ID: {chunk['chunk_id']}")
    print(
        f"문서: {chunk['document_id']} | 블록: {chunk['block_id']} | 타입: {chunk['type']}"
    )
    print(f"블록 내 순번: {chunk['sequence_in_block']}")
    print(f"원본: {chunk['source_path']}")
    print(f"파싱 JSON: {chunk['parsed_document_file']}")
    print(f"원문 글자 수: {len(content):,}자")
    print(f"임베딩 입력 글자 수: {len(embedding_text):,}자")
    print(f"임베딩 토큰 수 ({chunk['embedding_model']}): {token_count:,}개")
    print("\n위치:")
    pprint(chunk["position"], sort_dicts=False)
    if content == embedding_text:
        print(f"\n청크 내용 (원문 = 임베딩 입력):\n{content}")
    else:
        print(f"\n청크 원문:\n{content}")
        print(f"\n임베딩 입력:\n{embedding_text}")
    print("\n문서 메타데이터:")
    pprint(chunk["metadata"], sort_dicts=False)
    print("\n부가 정보:")
    pprint(chunk["attributes"], sort_dicts=False)


def main(argv: list[str] | None = None) -> None:
    """run은 파이프라인을 실행하고 show-chunk는 저장된 청크를 조회한다.

    인자 없이 실행하면 사용법을 표시한다. 조회에 환경변수·임베딩·답변 모델은 필요하지 않다.
    """
    parser = ArgumentParser(
        prog="python -m src.data_pipeline", description="데이터 적재와 저장된 청크 조회"
    )
    commands = parser.add_subparsers(dest="command", title="작업")
    commands.add_parser("run", help="검증 → 청킹 → 임베딩 → DB 적재")
    lookup = commands.add_parser("show-chunk", help="청크 ID로 원문과 메타데이터 조회")
    lookup.add_argument("chunk_id", help="DB에 저장된 청크 ID")
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return
    if args.command == "run":
        load_dotenv(PROJECT_ROOT / ".env", override=False)
        pprint(prepare_data())
        return

    configure_logging(LOG_PATH, logger_name="src.data_pipeline")
    config = load_config(CONFIG_PATH, project_root=PROJECT_ROOT)
    chunks = read_chunks(config.storage, chunk_ids=[args.chunk_id])
    if chunks.empty:
        print(f"청크를 찾을 수 없습니다: {args.chunk_id}")
        raise SystemExit(1)
    print_chunk(chunks.iloc[0])


if __name__ == "__main__":
    main()
