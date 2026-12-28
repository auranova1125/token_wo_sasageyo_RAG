"""실제 PDF 실험용 중간 블록과 이미지를 별도 폴더에 저장한다."""
import argparse
import json
from datetime import datetime
from pathlib import Path
import unicodedata
from copy import deepcopy
from .pdf_processing_integration import prepare_pdf_blocks
from .spec import load_metadata
from .common_rules import finalize
from .pdf_extract import pdf_headings

ROOT = Path(__file__).resolve().parents[2]


def export_intermediate(project_root, destination, document_ids):
    root = Path(project_root).resolve()
    destination = Path(destination).resolve()
    metadata = load_metadata(root / 'data/raw/data_list.csv')
    by_id = {did: (name, meta) for name, (did, meta) in metadata.items()}
    sources = {unicodedata.normalize('NFC', p.name): p for p in (root / 'data/raw/documents').glob('*.pdf')}
    for did in document_ids:
        if did not in by_id or by_id[did][0] not in sources:
            raise ValueError(f'PDF 목록과 문서 ID를 연결하지 못했습니다: {did}')
    destination.mkdir(parents=True, exist_ok=False)
    (destination / 'parsed').mkdir()
    (destination / 'images').mkdir()
    rows=[]
    for did in document_ids:
        name, meta=by_id[did]
        source=sources[name]
        image_dir=destination / 'images' / did
        result=prepare_pdf_blocks(source,image_dir,did)
        for crop in result['crops']:
            with (image_dir / crop['filename']).open('xb') as file:
                file.write(crop['png'])
        for block in result['blocks']:
            if block.get('type') == 'image' and not (image_dir / block['file']).is_file():
                raise FileNotFoundError(f'{did} 이미지 블록의 파일이 없습니다: {block.get("file")}')
        blocks=deepcopy(result['blocks'])
        for block in blocks:
            if block.get('type') == 'diagram' and block.get('_pdf_diagram_markdown'):
                block['type'] = 'table'
        finalize(blocks, did, heading_fn=pdf_headings, image_dir=None)
        for block in blocks:
            if block.get('_pdf_diagram_markdown'):
                block['type'] = 'diagram'
                block['content'] = block['_pdf_diagram_markdown']
        document={'document_id':did, 'source_path':source.relative_to(root).as_posix(),
                  'format':'pdf_intermediate_v1', 'metadata':meta,
                  'physical_page_numbers':True,
                  'limitations':['heading_path는 기존 제목 규칙의 결과이며 원문과 대조가 필요합니다.',
                                 '물리 페이지와 인쇄 쪽번호는 별도로 기록됩니다.',
                                 '이미지 경계와 판단 보류 후보는 원문 대조가 필요합니다.'],
                  'printed_pages':[{'page':key[0],'side':key[1],'printed_page':value}
                                   for key,value in result['printed_pages'].items()],
                  'blocks':blocks, 'review':result['review']}
        json_path=destination / 'parsed' / f'{did}.json'
        with json_path.open('x', encoding='utf-8') as f:
            json.dump(document,f,ensure_ascii=False,indent=2)
        rows.append({'document_id':did,'blocks':len(result['blocks']),
                     'images':sum(p.is_file() for p in image_dir.iterdir()),
                     'review':len(result['review'])})
        print(did, '블록',rows[-1]['blocks'],'이미지',rows[-1]['images'],'검토',rows[-1]['review'],flush=True)
    return rows


def main():
    ap=argparse.ArgumentParser(description='PDF 중간 JSON과 이미지를 별도 폴더에 저장')
    ap.add_argument('document_ids', nargs='+')
    ap.add_argument('--output', required=True, help='아직 존재하지 않는 결과 디렉터리')
    args=ap.parse_args()
    export_intermediate(ROOT,args.output,args.document_ids)

if __name__ == '__main__':
    main()
