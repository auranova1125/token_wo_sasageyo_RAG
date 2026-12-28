"""추출된 표의 셀·테두리를 모델 입력용 PNG로 그린다."""

import io

KOREAN_FONTS = [
    "Malgun Gothic",
    "AppleGothic",
    "NanumGothic",
    "Noto Sans CJK KR",
    "Noto Sans KR",
]

SYMBOL_FONTS = ["Segoe UI Symbol", "DejaVu Sans"]


def _text_w(s, fs=8):
    """글자 폭 어림 (인치). 한글·전각은 1.15em, 나머지(영문·숫자·기호)는 0.6em."""
    return sum(1.15 if ord(ch) > 0x2E7F else 0.6 for ch in s) * fs / 72


def _wrap(t, maxw, fs=8):
    """글을 폭 maxw(인치)에 맞춰 줄바꿈. 띄어쓰기에서 먼저 끊고, 한 단어가 너무 길면 글자 단위로 자른다."""
    lines, cur = [], ""
    for word in t.split():
        cand = f"{cur} {word}" if cur else word
        if _text_w(cand, fs) <= maxw:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        while _text_w(word, fs) > maxw and len(word) > 1:
            k = 1
            while k < len(word) - 1 and _text_w(word[: k + 1], fs) <= maxw:
                k += 1
            lines.append(word[:k])
            word = word[k:]
        cur = word
    return lines + ([cur] if cur else [])


def fit_grid(cells, fs=8, pad=0.2, maxw=1.8, least=0.3):
    """칸 크기를 글자 양에 맞춘 격자. 열 폭은 그 열 글자 중 가장 긴 것(최대 maxw인치)에, 행 높이는 줄 수에 맞춘다.
    (모든 칸을 같은 크기로 그리면 긴 글자가 상자 밖으로 넘쳐 선과 겹쳤다: 실험 23개 중 16개 표)
    출력: (열 폭 list W, 행 높이 list H (인치), 칸별 줄바꿈 글 {id(칸): [줄]})"""
    rows = max(c["row"] + c["rowspan"] for c in cells)
    cols = max(c["col"] + c["colspan"] for c in cells)
    W, H = [least] * cols, [least] * rows
    texts = [
        (c, " ".join(c["text"].split())) for c in cells if (c.get("text") or "").strip()
    ]
    for c, t in sorted(texts, key=lambda x: x[0]["colspan"]):  # 폭: 좁은 칸부터
        span = range(c["col"], c["col"] + c["colspan"])
        need = min(_text_w(t, fs), maxw) + pad
        have = sum(W[j] for j in span)
        if have < need:
            for j in span:
                W[j] += (need - have) / c["colspan"]
    wrapped = {}
    for c, t in sorted(texts, key=lambda x: x[0]["rowspan"]):  # 높이: 줄 수에 맞춰
        width = sum(W[j] for j in range(c["col"], c["col"] + c["colspan"])) - pad
        wrapped[id(c)] = _wrap(t, width, fs)
        span = range(c["row"], c["row"] + c["rowspan"])
        need = len(wrapped[id(c)]) * fs * 1.3 / 72 + pad
        have = sum(H[i] for i in span)
        if have < need:
            for i in span:
                H[i] += (need - have) / c["rowspan"]
    return W, H, wrapped


def _fonts():
    from matplotlib import font_manager

    have = {f.name for f in font_manager.fontManager.ttflist}
    korean = [f for f in KOREAN_FONTS if f in have]
    if not korean:
        raise RuntimeError(
            f"칸 그림에 쓸 한글 글꼴이 없습니다. 다음 중 하나를 설치하세요: {KOREAN_FONTS}"
        )
    return korean[:1] + [f for f in SYMBOL_FONTS if f in have]


def cells_png(cells, fs=8, pad=0.2, maxw=1.8, least=0.3):
    """cells를 칸 그림(PNG)으로: 테두리가 true인 변만 검은 선, 글자는 칸 가운데, 칸 크기는 글자 양에 맞춘다.
    borders가 None인 칸(PDF 표 등 테두리 정보 없음)은 네 변을 모두 그린다. 화면 없이 그린다(pyplot 안 씀).
    출력: PNG bytes"""
    from matplotlib.figure import Figure

    rows = max(c["row"] + c["rowspan"] for c in cells)
    cols = max(c["col"] + c["colspan"] for c in cells)
    W, H, wrapped = fit_grid(cells, fs, pad, maxw, least)
    X = [sum(W[:j]) for j in range(cols + 1)]
    total = sum(H)
    Y = [total - sum(H[:i]) for i in range(rows + 1)]  # 위에서부터
    fonts = _fonts()
    fig = Figure(figsize=(X[-1] + 0.4, total + 0.4))
    ax = fig.subplots()
    for c in cells:
        x0, x1 = X[c["col"]], X[c["col"] + c["colspan"]]
        y1, y0 = Y[c["row"]], Y[c["row"] + c["rowspan"]]
        l, r, t, b = c["borders"] or [True] * 4
        for on, xy in [
            (l, ([x0, x0], [y0, y1])),
            (r, ([x1, x1], [y0, y1])),
            (t, ([x0, x1], [y1, y1])),
            (b, ([x0, x1], [y0, y0])),
        ]:
            if on:
                ax.plot(*xy, color="black", lw=1.5, solid_capstyle="butt")
        if id(c) in wrapped:
            ax.text(
                (x0 + x1) / 2,
                (y0 + y1) / 2,
                "\n".join(wrapped[id(c)]),
                ha="center",
                va="center",
                fontsize=fs,
                linespacing=1.15,
                fontfamily=fonts,
            )
    ax.set_xlim(-0.2, X[-1] + 0.2)
    ax.set_ylim(-0.2, total + 0.2)
    ax.set_aspect("equal")
    ax.axis("off")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    return buf.getvalue()
