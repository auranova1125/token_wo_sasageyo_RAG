"""이미지 블록의 검색용 캡션(attributes["generated_image_caption"])을 LLM으로 만든다.

사용:
    doc = json.loads(Path("data/parsed/F050.json").read_text(encoding="utf-8"))
    log = []
    apply_captions(doc, log=log)      # doc을 고쳐서 돌려준다. 파일로 저장하는 것은 부르는 쪽이 한다.

캡션 값의 뜻:
  글자가 있음 → 검색에 쓸 캡션
  빈 문자열   → 점·빈 여백·로고라서 일부러 비운 그림 (data_pipeline은 이 그림을 건너뛴다)
  항목이 없음 → LLM에 보낼 수 없는 형식(wmf)

조각난 그림은 합친 뒤에 부른다. 답은 data/processed/llm_sections/image_captions/{block_id}.json에 저장하고,
모델·지시문·그림 파일이 같으면 다시 부르지 않는다.
실험 기록: notebooks/ai_caption.ipynb (지시문은 그 노트북의 v5와 같다)
"""

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from pydantic import BaseModel

from .model_requests import MODEL, PROJECT_ROOT, request_structured_response

TASK = "image_captions"  # 저장 폴더 이름. 바꾸면 이미 받은 답을 못 찾아 전체를 다시 부른다.
SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp"}
WORKERS = 8  # 한꺼번에 보내는 그림 수

INSTRUCTIONS = """
너는 공공 제안요청서(RFP)에 들어 있는 그림을 보고 검색용 캡션을 쓴다.
사용자가 질문했을 때 이 캡션이 검색되어 알맞은 그림을 찾게 하는 것이 목적이다.

[캡션을 쓰지 않는 그림]
아래 중 하나에 해당하면 빈 문자열("")만 답한다.
- 전체가 흰색, 회색, 검은색 같은 한 가지 색이다.
- 빈 바탕에 점이나 짧은 선만 있다.
- 기관이나 회사의 로고만 있다.
글자, 사진, 지도, 표, 도형이 더 있으면 그림이 작거나 흐려도 캡션을 쓴다.

[쓰는 순서]
1. 첫 문장: 무엇을 나타낸 어떤 종류의 그림인지 쓴다. (예: 구성도, 흐름도, 화면 캡처, 지도, 사진, 서식)
2. 다음 문장: 그림의 핵심 내용을 쓴다. 구성 요소의 이름과, 그것들이 서로 어떻게 이어지는지를 쓴다.

[할 것]
- 한국어 문장으로 3~4문장을 쓴다. 단순한 사진처럼 내용이 적은 그림은 1문장만 쓴다.
- 이미지가 1000픽셀보다 작다면 1~2문장만 쓴다.
- 시스템, 장비, 기관, 기능의 이름은 그림에 적힌 그대로 쓴다.

[하지 말 것]
- 그림에 없는 내용을 짐작해서 쓰지 않는다. 읽을 수 없는 글자는 쓰지 않는다.
- 그림이 작거나 희미하다면 제목만 적는다. 읽을 수 없는 작은 글자는 쓰지 않는다.
- 색, 위치, 글꼴 같은 겉모양은 설명하지 않는다.
- 그림 속 글자를 전부 나열하지 않는다.
- 사람 이름과 서명은 쓰지 않는다.
"""


class Caption(BaseModel):
    """LLM 답: 캡션 (쓰지 않을 그림이면 빈 문자열)."""

    generated_image_caption: str


def image_png(path):
    """그림 파일을 LLM에 보낼 PNG로 바꾼다. 크기는 그대로 두고, 투명한 곳은 흰색으로 채운다. 원본은 고치지 않는다.
    출력: PNG bytes"""
    with Image.open(path) as im:
        if im.has_transparency_data:
            im = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def caption_image(path, block_id, force=False, model=MODEL):
    """그림 파일 하나의 캡션을 만든다.
    입력: path 그림 파일, block_id 저장 파일 이름, force True면 저장한 답을 무시하고 다시 부름
    출력: str (점·빈 여백·로고면 빈 문자열)"""
    path = Path(path)
    if path.suffix.lower() not in SUFFIXES:
        raise ValueError(f"LLM에 보낼 수 없는 그림 형식: {path.name}")
    # 같은 block_id라도 그림이 바뀌면(조각 합치기 등) 다시 부르도록 파일 내용을 열쇠에 넣는다
    mark = "[그림]" + hashlib.sha256(path.read_bytes()).hexdigest()
    saved = request_structured_response(
        TASK,
        block_id,
        INSTRUCTIONS,
        "",
        Caption,
        force,
        model=model,
        image=lambda: image_png(path),
        key_text=mark,
    )
    return saved["answer"]["generated_image_caption"].strip()


def apply_captions(doc, root=PROJECT_ROOT, force=False, model=MODEL, log=None):
    """규격 문서(document_format의 문서)의 모든 image 블록에 캡션을 넣는다 (doc을 고쳐서 돌려준다).
    root: position.image_path의 기준 폴더 (프로젝트 루트).
    log: 그림마다 {"block_id", "result"}를 받을 list (선택). result: "caption" / "empty" / "unsupported"
    호출이 실패하면 예외를 올리고 doc은 바꾸지 않는다. 이미 받은 답은 저장되어 있어 다시 실행하면 이어서 한다."""
    images = [b for b in doc["blocks"] if b["type"] == "image"]
    paths = {b["block_id"]: Path(root) / b["position"]["image_path"] for b in images}
    ready = [i for i, p in paths.items() if p.suffix.lower() in SUFFIXES]
    with ThreadPoolExecutor(WORKERS) as pool:
        captions = dict(
            zip(
                ready,
                pool.map(lambda i: caption_image(paths[i], i, force, model), ready),
            )
        )
    for b in images:
        text = captions.get(b["block_id"])
        attributes = b.setdefault("attributes", {})
        if text is None:
            attributes.pop("generated_image_caption", None)
        else:
            attributes["generated_image_caption"] = text
        if log is not None:
            log.append(
                {
                    "block_id": b["block_id"],
                    "result": "unsupported"
                    if text is None
                    else "caption"
                    if text
                    else "empty",
                }
            )
    return doc
