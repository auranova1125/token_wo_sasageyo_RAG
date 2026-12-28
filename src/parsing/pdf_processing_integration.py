"""PDF 전용 중간 블록 처리. JSON 변환은 수행하지 않는다."""
from pathlib import Path
from copy import deepcopy
import pymupdf
from .extractors.pdf_extractor import extract_pdf
from .pdf_diagram_experiment import analyze_page, replace_diagram_blocks
from .pdf_table_cell_images import build_block_cell_image_plan, apply_cell_image_plans
from .pdf_page_numbers import collect_printed_pages
from .pdf_table_join import join_pdf_tables


def prepare_pdf_blocks(path, image_dir, document_id):
    """PDF 블록·페이지 정보·검토 항목을 반환한다. 기존 이미지 파일은 지우지 않는다."""
    trace = {}
    blocks = extract_pdf(path, image_dir, document_id, trace=trace, capture_cell_sources=True,
                         defer_table_join=True)
    for order, block in enumerate(blocks, 1):
        if block.get('type') == 'table':
            block['_source_table_orders'] = [order]
    printed, page_review = collect_printed_pages(path, trace)
    candidates, review, plans = [], [], []
    with pymupdf.open(path) as pdf:
        for page in pdf:
            rows, stats = analyze_page(page, trace[page.number + 1], document_id, page.number + 1)
            candidates.extend(rows)
            if stats.get('표 탐지 오류'):
                review.append({'page': page.number+1, 'reason':stats['표 탐지 오류']})
        review.extend({'candidate': c['후보 ID'], 'reason': c['자동 분류 근거']}
                      for c in candidates if c['자동 분류'] == '판단 보류')
        diagrams = [c for c in candidates if c['자동 분류'] == 'diagram']
        for order, block in enumerate(blocks, 1):
            if block['type'] != 'table':
                continue
            locations = block.get('_locations', [])
            def touches(c):
                box = pymupdf.Rect(c['PNG bbox'])
                return any(loc['page'] == c['PDF 쪽'] and not (pymupdf.Rect(loc['bbox']) & box).is_empty for loc in locations)
            if any(touches(c) for c in diagrams):
                continue
            matching = [c for c in candidates if c['자동 분류'] == 'table' and touches(c)]
            if not matching:
                continue
            try:
                plan=build_block_cell_image_plan(pdf,document_id,order,block,trace,table_kind='data')
                if plan['crops']:
                    plans.append((order,plan))
            except (ValueError,RuntimeError) as exc:
                review.append({'block':order,'reason':str(exc)})
        cell_result=apply_cell_image_plans(blocks,plans,trace)
        blocks=cell_result['blocks']
        crops=list(cell_result['crops'])
        for plan_order, plan in plans:
            for image,crop in zip(plan['image_blocks'], plan['crops']):
                # apply_cell_image_plans returns copies: identify by unique filename.
                for block in blocks:
                    if block.get('file') == image['file']:
                        block['_locations']=[{'page':crop['page'],'side':crop['side'],'bbox':crop['bbox'],'source':'cell_image'}]
        for candidate in diagrams:
            page=pdf[candidate['PDF 쪽']-1]
            side='전체' if len(trace[candidate['PDF 쪽']]['areas'])==1 else ('왼쪽' if candidate['면 순서']==0 else '오른쪽')
            try:
                result=replace_diagram_blocks(blocks,candidate,page,side)
                new=result['new_block']
                if new['type'] == 'diagram':
                    removed = [item['블록'] for item in result['removed']]
                    if len(removed) != 1 or removed[0].get('type') != 'table':
                        review.append({'candidate':candidate['후보 ID'], 'reason':'도식에 대응하는 표가 하나로 확정되지 않음'})
                        continue
                    diagram = deepcopy(removed[0])
                    diagram.update(type='diagram', content=new['content'],
                                   _pdf_diagram_markdown=new['content'],
                                   _preview_candidate=candidate['후보 ID'])
                    result['blocks'] = [diagram if block.get('_preview_candidate') == candidate['후보 ID']
                                        else block for block in result['blocks']]
                else:
                    crops.append({'filename':result['preview_filename'],'png':result['png'],
                                  'page':candidate['PDF 쪽'],'side':side,'bbox':result['bbox']})
                blocks=result['blocks']
                review.extend({'candidate':candidate['후보 ID'],'detail':x} for x in result['review'])
            except (ValueError,RuntimeError) as exc:
                review.append({'candidate':candidate['후보 ID'],'reason':str(exc)})
    blocks = join_pdf_tables(blocks, trace)
    return {'blocks':blocks,'trace':trace,'printed_pages':printed,'page_review':page_review,'crops':crops,'review':review}
