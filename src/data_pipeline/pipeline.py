from .chunking import chunk_document
from .config import PipelineConfig
from .document_intput import load_documents
from .schemas import PipelineResult


def run_pipeline(config: PipelineConfig) -> PipelineResult:
    """입력 → 청킹 → 임베딩 → 저장 → 결과 반환을 연결한다."""
    # 1. 파싱 결과 읽기·검증
    documents = load_documents(config.input_path)

    # 2. 문서별 청킹
    chunks = []
    for document in documents:
        document_chunks = chunk_document(
            document,
            chunk_size=config.chunking.chunk_size,
            chunk_overlap=config.chunking.chunk_overlap,
        )
        chunks.extend(document_chunks)

    # 3. 임베딩 생성 — 후속 구현 의사코드
    # config.embedding 설정은 임베딩 모듈 구현 시 추가한다.
    # 청크 ID별로 text-embedding-3-small의 벡터를 연결한다.
    # 의사코드: embeddings_by_chunk_id = embed_chunks(chunks, config.embedding)

    # 4. 원본 문서·전체 블록·표 구조·서식 저장 — 후속 구현 의사코드
    # config.storage 설정은 저장 모듈 구현 시 추가한다.
    # 의사코드: source_documents_path = save_source_documents(documents, config.storage)

    # 5. Chroma에 검색용 청크·벡터·메타데이터 저장 — 후속 구현 의사코드
    # 원본 블록은 document_id와 block_id로 연결한다.
    # 의사코드: index_path = save_index(chunks, embeddings_by_chunk_id, config.storage)

    # 6. 처리 건수와 확인할 청크 반환
    # 저장 연결 후 source_documents_path와 index_path도 반환 결과에 추가한다.
    return PipelineResult(
        chunks=chunks,
    )
