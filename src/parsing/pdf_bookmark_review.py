"""PDF 책갈피를 적용한 검토용 파싱. 결과 이미지는 호출자가 지정한 빈 폴더에 저장한다."""
from pathlib import Path
import pymupdf
from parsing.common_rules import finalize
from parsing.pdf_extract import extract_pdf, pdf_headings_with_bookmarks
from parsing.pdf_page_numbers import collect_printed_pages


def parse_pdf_with_bookmarks(path, document_id, image_dir):
    path, image_dir = Path(path), Path(image_dir)
    if image_dir.exists() and any(image_dir.iterdir()):
        raise FileExistsError(f'기존 이미지 보호: 비어 있는 폴더가 필요합니다: {image_dir}')
    with pymupdf.open(path) as pdf:
        bookmarks, page_count = pdf.get_toc(), pdf.page_count
    trace = {}
    blocks = extract_pdf(path, image_dir, document_id, trace=trace)
    printed_pages, number_status = collect_printed_pages(path, trace)
    markdown, summary = finalize(
        blocks, document_id, image_dir=image_dir,
        heading_fn=lambda items: pdf_headings_with_bookmarks(items, bookmarks),
    )
    return {'path': path, 'filename': path.name, 'page_count': page_count,
            'bookmarks': bookmarks, 'blocks': blocks, 'summary': summary,
            'markdown': markdown, 'image_dir': image_dir,
            'printed_pages': printed_pages, 'number_status': number_status}
