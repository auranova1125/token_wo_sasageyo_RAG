"""PDF 전용 JSON·이미지 내보내기. 기존 HWP 실행 경로는 사용하지 않는다."""
import argparse
import json
import re
import shutil
import tempfile
import unicodedata
from pathlib import Path

from parsing.pdf_bookmark_review import parse_pdf_with_bookmarks
from parsing.spec import load_metadata, to_spec
from data_pipeline.document_input import validate_document

ROOT = Path(__file__).resolve().parents[2]


def convert_pdf_result(result, document_id, source_path, metadata):
    image_base = f"data/images/{document_id}"
    doc = to_spec(result['blocks'], document_id, source_path, metadata, image_base)
    for block in doc['blocks']:
        position = block.get('position', {})
        if block['type'] == 'image':
            name = position.pop('image', None)
            if not name or Path(name).name != name:
                raise ValueError(f"이미지 이름을 확인할 수 없습니다: {block['block_id']}")
            relative = f'{image_base}/{name}'
            block['content'] = relative
            position['image_path'] = relative
            block.get('attributes', {}).pop('image_path', None)
        if block['type'] == 'table' and block.get('attributes', {}).get('kind') == 'schedule':
            block['type'] = 'schedule'
    validate_document(doc)
    return doc


def export_pdf(document_id, root=ROOT):
    root = Path(root).resolve()
    if not re.fullmatch(r'F\d{3}', document_id):
        raise ValueError('문서 ID는 F와 세 자리 숫자여야 합니다.')
    records = load_metadata(root / 'data/raw/data_list.csv')
    matches = [(name, meta) for name, (did, meta) in records.items() if did == document_id]
    if len(matches) != 1:
        raise ValueError(f'목록에서 문서 ID를 유일하게 찾을 수 없습니다: {document_id}')
    name, metadata = matches[0]
    if Path(name).suffix.lower() != '.pdf':
        raise ValueError('PDF 문서 ID만 처리합니다.')
    matches = [p for p in (root / 'data/raw/documents').iterdir()
               if p.is_file() and unicodedata.normalize('NFC', p.name) == name]
    if len(matches) != 1:
        raise ValueError('목록에 대응하는 PDF가 없거나 둘 이상입니다.')
    source = matches[0]
    json_path = root / 'data/parsed' / f'{document_id}.json'
    image_path = root / 'data/images' / document_id
    if json_path.exists() or image_path.exists():
        raise FileExistsError(f'기존 결과 보호: {json_path} 또는 {image_path}')
    with tempfile.TemporaryDirectory(prefix='pdf-export-') as staging:
        staged_images = Path(staging) / document_id
        result = parse_pdf_with_bookmarks(source, document_id, staged_images)
        doc = convert_pdf_result(result, document_id, source.relative_to(root).as_posix(), metadata)
        for block in doc['blocks']:
            if block['type'] == 'image' and not (staged_images / Path(block['content']).name).is_file():
                raise FileNotFoundError(f"참조 이미지 없음: {block['content']}")
        json_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.parent.mkdir(parents=True, exist_ok=True)
        # 현재 실행에서 만든 파일만 실패 시 정리한다.
        created_dir = False
        created_json = False
        try:
            with json_path.open('x', encoding='utf-8') as f:
                created_json = True
                try:
                    image_path.mkdir(exist_ok=False)
                    created_dir = True
                    for image in staged_images.iterdir():
                        with image.open('rb') as src, (image_path / image.name).open('xb') as dst:
                            shutil.copyfileobj(src, dst)
                    json.dump(doc, f, ensure_ascii=False, indent=2)
                except Exception:
                    if created_dir:
                        shutil.rmtree(image_path)
                    raise
        except Exception:
            # open('x') 자체가 실패했다면 남의 기존 파일을 건드리지 않는다.
            if created_json:
                json_path.unlink(missing_ok=True)
            raise
    return doc, result['summary']


def main():
    parser = argparse.ArgumentParser(description='PDF를 파이프라인 입력 JSON으로 변환')
    parser.add_argument('document_id', nargs='+')
    args = parser.parse_args()
    for document_id in args.document_id:
        doc, summary = export_pdf(document_id)
        print(f"{document_id}: 블록 {len(doc['blocks'])}, 책갈피 미연결 {len(summary.get('bookmark_review', []))}")


if __name__ == '__main__':
    main()
