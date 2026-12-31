"""rag-v2_1-section-embedding.ipynb의 그림을 그린다. 계산은 하지 않고 받은 표를 그대로 그린다."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

plt.rcParams.update({"font.family": "Malgun Gothic", "axes.unicode_minus": False})
INK, SUB, LINE, TRACK = "#191919", "#666666", "#c2c2c2", "#efefef"
BLUE, LIGHT_BLUE, ORANGE, GRAY = "#257de0", "#b6d5f8", "#f47230", "#9c9c9c"
CONDITIONS = ["A", "B", "C", "D", "E"]
LABELS = {
    "A": "A  기존 방식",
    "B": "B  내용·섹션 점수 따로",
    "C": "C  B + 타입 가산점",
    "D": "D  B + 평균 제거",
    "E": "E  B + 둘 다",
    "이전 검색어 A": "참고  A에 이전 검색어",
}
VISUAL_GROUP = "표·일정표·도식"


def _figure(width, height, title, subtitle):
    """제목에 결과를, 부제에 보는 방법을 적은 빈 그림을 만든다. 높이는 인치다."""
    figure = plt.figure(figsize=(width, height), facecolor="white")
    figure.text(0.025, 1 - 0.38 / height, title, fontsize=17, fontweight="bold", color=INK, va="center")
    figure.text(0.025, 1 - 0.78 / height, subtitle, fontsize=11, color=SUB, va="center")
    return figure


def _blank(figure, box):
    axes = figure.add_axes(box)
    axes.axis("off")
    return axes


def _save(figure, path):
    figure.savefig(path, dpi=120, facecolor="white")
    plt.close(figure)


def scores(summary, rank_summary, evidence_count, path):
    names = [*CONDITIONS, "이전 검색어 A"]
    figure = _figure(12, 5.2, "A~E 중 기존 방식 A가 정답 근거를 가장 많이 찾았다", f"막대: 최종 10개로 전달된 정답 근거 (전체 {evidence_count}개). A~E는 검색어가 같고 계산 방법만 다르다.")
    axes = _blank(figure, [0.025, 0.04, 0.95, 0.76])
    axes.set(xlim=(0, 100), ylim=(6.5, -1.0))
    columns = [(62, "recall"), (70.5, "precision"), (79, "Hit@30"), (87, "MRR@30"), (95.5, "A와 비교")]
    axes.text(23, -0.62, "찾은 정답 근거", fontsize=11, color=SUB, va="center")
    for x, label in columns:
        axes.text(x, -0.62, label, fontsize=11, color=SUB, ha="center", va="center")
    scale = 32 / evidence_count
    for row, name in enumerate(names):
        y = row + (0.35 if name == "이전 검색어 A" else 0)
        strong = name == "A"
        found = summary.loc[name, "찾은 근거"]
        axes.text(0, y, LABELS[name], fontsize=12.5, fontweight="bold" if strong else "normal", color=INK if name in CONDITIONS else SUB, va="center")
        axes.add_patch(Rectangle((23, y - 0.27), 32, 0.54, color=TRACK, lw=0))
        axes.add_patch(Rectangle((23, y - 0.27), found * scale, 0.54, color=BLUE if strong else LIGHT_BLUE if name in CONDITIONS else "#d4d4d4", lw=0))
        axes.text(23 + found * scale - 0.7, y, f"{found}개", fontsize=12, fontweight="bold", color="white" if strong else INK, ha="right", va="center")
        gained, lost = summary.loc[name, "새로 찾음"], summary.loc[name, "잃음"]
        values = [f"{summary.loc[name, 'recall']:.1%}", f"{summary.loc[name, 'precision']:.1%}", f"{rank_summary.loc[name, 'Hit@30']:.1%}", f"{rank_summary.loc[name, 'MRR@30']:.3f}", "기준" if strong else f"+{gained} / -{lost}"]
        for (x, _), value in zip(columns, values):
            axes.text(x, y, value, fontsize=12, fontweight="bold" if strong else "normal", color=INK if name in CONDITIONS else SUB, ha="center", va="center")
    axes.plot([0, 100], [4.68, 4.68], color=LINE, lw=0.8)
    axes.text(100, 6.2, "A와 비교: +새로 찾은 근거 / -잃은 근거", fontsize=10, color=SUB, ha="right", va="center")
    _save(figure, path)


def found_by_type(by_type, path):
    types = ["표", "도식", "일정표", "본문", "이미지", "문서 정보"]
    figure = _figure(12, 5.6, "조건에 따라 찾은 개수가 달라진 것은 표와 도식뿐이다", "칸의 숫자: 찾은 근거 / 전체 근거. 색이 진할수록 많이 찾은 것이다. 주황 글씨는 A보다 줄어든 개수다.")
    axes = _blank(figure, [0.025, 0.03, 0.95, 0.79])
    axes.set(xlim=(0, 100), ylim=(6.05, -0.62))
    shades = ["#f5f7fa", "#cce3fd", "#9dc8f7", "#6aabf1", "#257de0"]
    for column, name in enumerate(CONDITIONS):
        axes.text(24 + column * 15.4, -0.3, LABELS[name].replace("  ", "\n", 1), fontsize=10.5, color=INK, ha="center", va="center", linespacing=1.3)
    for row, kind in enumerate(types):
        total = by_type.loc[kind, "전체"]
        axes.text(0, row + 0.5, kind, fontsize=13, fontweight="bold", color=INK, va="center")
        for column, name in enumerate(CONDITIONS):
            found, base = by_type.loc[kind, name], by_type.loc[kind, "A"]
            shade = 0 if found == 0 else min(4, 1 + int(found / total * 3.999))
            x = 24 + column * 15.4
            axes.add_patch(Rectangle((x - 7.5, row + 0.05), 15, 0.9, color=shades[shade], lw=0))
            axes.text(x - (1.6 if found < base else 0), row + 0.5, f"{found} / {total}", fontsize=13, color="white" if shade == 4 else INK, ha="center", va="center")
            if found < base:
                axes.text(x + 4.4, row + 0.5, f"-{base - found}", fontsize=12, fontweight="bold", color="#b8400a", ha="center", va="center")
    _save(figure, path)


def rank_by_group(hits, reciprocal, totals, path):
    """hits, reciprocal: 줄은 묶음, 열은 조건인 표. totals: 묶음별 근거 수."""
    figure = _figure(12, 5.0, "30위까지 넓혀도 B~E는 표·일정표·도식을 A보다 덜 찾았다", "왼쪽: 30위 안에 든 정답 근거의 비율. 오른쪽: 정답이 얼마나 위에 있는지 (모두 1위면 1, 30위 안에 없으면 0). 근거마다 계산했다.")
    groups = [("본문", GRAY), (VISUAL_GROUP, BLUE)]
    for left, title, table, limit in ((0.20, "Hit@30", hits, 1.0), (0.64, "MRR@30", reciprocal, 0.30)):
        axes = figure.add_axes([left, 0.05, 0.31, 0.64])
        axes.set(xlim=(0, limit), ylim=(4.55, -0.55))
        axes.axis("off")
        axes.text(0, -0.78, title, fontsize=13, fontweight="bold", color=INK, va="center")
        for row, name in enumerate(CONDITIONS):
            if title == "Hit@30":
                axes.text(-0.04, row, LABELS[name], fontsize=12, fontweight="bold" if name == "A" else "normal", color=INK, ha="right", va="center")
            for offset, (group, color) in zip((-0.19, 0.19), groups):
                value = table.loc[group, name]
                share = value / totals[group] if title == "Hit@30" else value
                axes.barh(row + offset, share, height=0.34, color=color)
                label = f"{share:.0%}  ({value}/{totals[group]}개)" if title == "Hit@30" else f"{value:.3f}"
                axes.text(share + limit * 0.015, row + offset, label, fontsize=10.5, color=INK, va="center")
        axes.plot([0, 0], [-0.5, 4.5], color=LINE, lw=1)
    legend = _blank(figure, [0.20, 0.765, 0.6, 0.05])
    legend.set(xlim=(0, 100), ylim=(0, 1))
    for x, (group, color) in zip((0, 24), groups):
        legend.add_patch(Rectangle((x, 0.2), 2, 0.6, color=color, lw=0))
        legend.text(x + 3, 0.5, f"{group} (근거 {totals[group]}개)", fontsize=11, color=INK, va="center")
    _save(figure, path)


def method_effects(effects, path):
    figure = _figure(12, 5.4, "새 방법을 넣어 recall이 오른 비교는 6개 중 1개다", "막대: 방법을 넣기 전과 비교한 recall 변화. 질문 1개가 바뀌면 약 3.4%p 움직인다. Q07-2는 Q07의 두 번째 정답 근거다.")
    axes = _blank(figure, [0.025, 0.03, 0.95, 0.79])
    axes.set(xlim=(0, 100), ylim=(6.0, -1.0))
    axes.text(0, -0.72, "비교", fontsize=11, color=SUB, va="center")
    axes.text(9, -0.72, "넣은 방법", fontsize=11, color=SUB, va="center")
    axes.text(69, -0.72, "달라진 정답 근거", fontsize=11, color=SUB, va="center")
    zero, scale = 57, 1.55
    for row, (name, item) in enumerate(effects.iterrows()):
        y, value = row + (0.3 if name == "E−A" else 0), item["recall (%p)"]
        axes.text(0, y, name.replace("−", " - "), fontsize=13, fontweight="bold", color=INK, va="center")
        axes.text(9, y, item["바꾼 것"].replace(" (", "\n("), fontsize=11, color=INK, va="center", linespacing=1.3)
        start = zero if value >= 0 else zero + value * scale
        axes.add_patch(Rectangle((start, y - 0.24), abs(value) * scale, 0.48, color=BLUE if value >= 0 else ORANGE, lw=0))
        axes.text(zero + value * scale + (0.8 if value >= 0 else -0.8), y, f"{value:+.1f}%p", fontsize=12, fontweight="bold", color=INK, ha="left" if value >= 0 else "right", va="center")
        notes = [f"{label} {item[column]}" for label, column in (("찾음:", "새로 찾은 근거"), ("잃음:", "잃은 근거")) if item[column] != "-"]
        text = "\n".join(notes)
        if len(notes) == 1 and text.count(",") > 2:
            parts = text.split(", ")
            text = ", ".join(parts[:3]) + ",\n" + ", ".join(parts[3:])
        axes.text(69, y, text, fontsize=10.5, color=INK, va="center", linespacing=1.35)
    axes.plot([zero, zero], [-0.35, 5.7], color=LINE, lw=1)
    axes.plot([0, 100], [4.65, 4.65], color=LINE, lw=0.8)
    _save(figure, path)


def survival(counts, path):
    """counts[(묶음, 조건)] = (전체, 10위 안, 최종)"""
    figure = _figure(12, 6.4, "가산점을 주면(C, E) 표·일정표·도식이 10위 안에 더 들었지만, 합칠 때 다시 빠졌다", "정답 근거가 단계마다 몇 개 남는지 센 것이다. 10위 안: 검색어 4개 중 하나라도 10위 안에 든 근거. 최종: 목록 4개를 합친 10개에 든 근거.")
    steps = [("전체", TRACK), ("10위 안", LIGHT_BLUE), ("최종", BLUE)]
    for band, (group, bottom) in enumerate(((VISUAL_GROUP, 0.47), ("본문", 0.05))):
        figure.text(0.025, bottom + 0.16, f"{group}\n(근거 {counts[group, 'A'][0]}개)", fontsize=12.5, fontweight="bold", color=INK, va="center", linespacing=1.5)
        for column, name in enumerate(CONDITIONS):
            axes = figure.add_axes([0.17 + column * 0.166, bottom, 0.145, 0.31])
            axes.axis("off")
            axes.set(xlim=(-0.5, 2.5), ylim=(-2.4, 18))
            if band == 0:
                axes.text(1, 20.6, LABELS[name].replace("  ", "\n", 1), fontsize=11, fontweight="bold", color=INK, ha="center", va="center", linespacing=1.3)
            for step, ((label, color), value) in enumerate(zip(steps, counts[group, name])):
                axes.bar(step, value, width=0.86, color=color)
                axes.text(step, value + 0.35, str(value), fontsize=13, fontweight="bold", color=INK, ha="center", va="bottom")
                axes.text(step, -0.5, label, fontsize=9.5, color=SUB, ha="center", va="top")
            dropped = counts[group, name][1] - counts[group, name][2]
            if dropped:
                axes.text(1.97, counts[group, name][1] + 2.9, f"합칠 때 -{dropped}", fontsize=10.5, fontweight="bold", color="#b8400a", ha="center", va="bottom")
    _save(figure, path)


def boost_ranks(boost, path):
    """정답 순위가 B에서 C로 어떻게 바뀌었는지 그린다. 가로축은 로그 눈금이다."""
    figure = _figure(12, 5.7, "정답 타입을 고른 검색어가 있으면 순위가 오르고, 없으면 내려갔다", "일정표·도식 정답의 순위 (검색어 4개 중 가장 높은 것). 빈 동그라미가 가산점을 주기 전(B), 색칠한 동그라미가 준 뒤(C)다. 왼쪽일수록 높은 순위다.")
    axes = figure.add_axes([0.25, 0.11, 0.71, 0.70])
    rows = boost.sort_values(["정답 타입을 고른 검색어", "C 순위"], key=lambda column: column if column.name == "C 순위" else -(column > 0).astype(int))
    axes.set_xscale("log")
    axes.set(xlim=(0.9, 200), ylim=(len(rows) + 0.15, -0.6))
    axes.axvspan(0.9, 10.5, color="#f0f6fe", lw=0)
    axes.text(1.0, -0.38, "10위 안", fontsize=11, fontweight="bold", color="#1757ac", ha="left", va="center")
    for number, (name, item) in enumerate(rows.iterrows()):
        chosen = item["정답 타입을 고른 검색어"] > 0
        y = number + (0.0 if chosen else 0.35)
        color = BLUE if chosen else ORANGE
        axes.annotate("", xy=(item["C 순위"], y), xytext=(item["B 순위"], y), arrowprops={"arrowstyle": "-", "color": color, "lw": 2.4})
        axes.scatter(item["B 순위"], y, s=95, facecolor="white", edgecolor=color, linewidth=2, zorder=3)
        axes.scatter(item["C 순위"], y, s=95, color=color, zorder=3)
        up = item["C 순위"] < item["B 순위"]
        axes.text(item["B 순위"] * (1.13 if up else 0.885), y, f"{item['B 순위']}위", fontsize=11, color=SUB, ha="left" if up else "right", va="center")
        axes.text(item["C 순위"] * (0.885 if up else 1.13), y, f"{item['C 순위']}위", fontsize=12, fontweight="bold", color=INK, ha="right" if up else "left", va="center")
        axes.text(0.82, y, f"{name}  {item['타입']}", fontsize=12, color=INK, ha="right", va="center")
    split = (rows["정답 타입을 고른 검색어"] > 0).sum()
    axes.axhline(split - 0.33, color=LINE, lw=0.8)
    figure.text(0.025, 0.11 + 0.70 * (1 - (split / 2 + 0.1) / (len(rows) + 0.75)), "정답 타입을\n고른 검색어\n있음", fontsize=11, fontweight="bold", color="#1757ac", va="center", linespacing=1.4)
    figure.text(0.025, 0.11 + 0.70 * (1 - (split + 1.45) / (len(rows) + 0.75)), "없음", fontsize=11, fontweight="bold", color="#b8400a", va="center")
    axes.set_xticks([1, 3, 10, 30, 100], ["1위", "3위", "10위", "30위", "100위"], fontsize=10.5, color=SUB)
    axes.minorticks_off()
    axes.set_yticks([])
    axes.tick_params(length=0)
    for side in ("top", "right", "left", "bottom"):
        axes.spines[side].set_visible(False)
    _save(figure, path)


def merge_example(lists, final, answer, query_names, path):
    """lists: 검색어마다 [(청크, 타입)] 10개. final: [(순위, 청크, 타입, 점수)]. answer: 정답 청크."""
    places = {chunk: sum(chunk in [c for c, _ in found] for found in lists) for _, chunk, _, _ in final}
    tenth = final[9][1]
    answer_rank = next(rank for rank, chunk, _, _ in final if chunk == answer)
    list_rank = min([c for c, _ in found].index(answer) + 1 for found in lists if answer in [c for c, _ in found])
    figure = _figure(12, 7.5, f"Q17의 정답 도식은 한 목록에서 {list_rank}위였지만, 합친 뒤 {answer_rank}위로 밀려 빠졌다", "검색어 4개의 상위 10개 목록을 합쳐 최종 10개를 고르는 과정이다 (조건 C). 목록에 나올 때마다 1 ÷ (60 + 순위)점을 더한다.")
    axes = _blank(figure, [0.025, 0.02, 0.95, 0.85])
    axes.set(xlim=(0, 100), ylim=(13.0, -1.75))

    def colors(chunk):
        if chunk == answer:
            return BLUE, "white", "bold"
        if chunk == tenth:
            return ORANGE, INK, "bold"
        return TRACK, SUB, "normal"

    axes.text(29.5, -1.4, "① 검색어마다 뽑은 상위 10개", fontsize=12.5, fontweight="bold", color=INK, ha="center", va="center")
    axes.text(81, -1.4, "② 합친 순위", fontsize=12.5, fontweight="bold", color=INK, ha="center", va="center")
    for column, (name, found) in enumerate(zip(query_names, lists)):
        x = 5.5 + column * 12.2
        axes.text(x + 5.7, -0.52, name, fontsize=10.5, color=INK, ha="center", va="center", linespacing=1.2)
        for row, (chunk, kind) in enumerate(found):
            fill, ink, weight = colors(chunk)
            axes.add_patch(Rectangle((x, row + 0.06), 11.4, 0.88, color=fill, lw=0))
            axes.text(x + 5.7, row + 0.5, f"정답 {kind}" if chunk == answer else kind, fontsize=11, color=ink, fontweight=weight, ha="center", va="center")
    for row in range(10):
        axes.text(4.2, row + 0.5, f"{row + 1}위", fontsize=10.5, color=SUB, ha="right", va="center")
    axes.text(58.5, 5, "→", fontsize=26, color=GRAY, ha="center", va="center")
    for x, label in ((71.5, "타입"), (83, "나온 목록"), (94, "더한 점수")):
        axes.text(x, -0.52, label, fontsize=10.5, color=SUB, ha="center", va="center")
    for rank, chunk, kind, points in final:
        if rank > 10 and chunk != answer:
            continue
        y = rank - 0.5 if rank <= 10 else 11.6
        fill, ink, weight = colors(chunk)
        axes.add_patch(Rectangle((66, y - 0.44), 11.4, 0.88, color=fill, lw=0))
        axes.text(71.7, y, f"정답 {kind}" if chunk == answer else kind, fontsize=11, color=ink, fontweight=weight, ha="center", va="center")
        axes.text(65, y, f"{rank}위", fontsize=10.5, color=INK if weight == "bold" else SUB, fontweight=weight, ha="right", va="center")
        axes.text(83, y, f"{places[chunk]}개", fontsize=11, color=INK, fontweight=weight, ha="center", va="center")
        axes.text(94, y, f"{points:.4f}", fontsize=11, color=INK, fontweight=weight, ha="center", va="center")
    axes.plot([61, 99], [10.55, 10.55], color=INK, lw=1.2, linestyle=(0, (4, 3)))
    axes.text(61, 12.55, "점선 위의 10개만 LLM에 전달된다.", fontsize=10.5, color=SUB, va="center")
    axes.add_patch(Rectangle((5.5, 11.2), 2.2, 0.6, color=BLUE, lw=0))
    axes.text(8.6, 11.5, "정답 도식: 목록 1개에만 나옴", fontsize=11, color=INK, va="center")
    axes.add_patch(Rectangle((5.5, 12.2), 2.2, 0.6, color=ORANGE, lw=0))
    axes.text(8.6, 12.5, f"최종 10위로 들어간 청크: 순위는 더 낮지만 목록 {places[tenth]}개에 나옴", fontsize=11, color=INK, va="center")
    _save(figure, path)


def beta_scores(table, baseline, evidence_count, path):
    """table: 줄은 (평균 제거, β), 열은 찾은 근거와 recall. baseline: 조건 A의 같은 값."""
    figure = _figure(12, 5.4, "가산점 β를 0.2로 키우자 찾은 근거가 A와 같은 27개가 됐고, 그 위로는 늘지 않았다", f"가로축은 β 값이다 (간격은 일정하지 않다). 점선은 기존 방식 A다. 정답 근거는 전체 {evidence_count}개다.")
    series = [("안 함", BLUE, "평균 제거 안 함 (B, C 계열)"), ("함", ORANGE, "평균 제거 함 (D, E 계열)")]
    betas = table.loc["안 함"].index.tolist()
    for left, column, title, limits, form in ((0.05, "찾은 근거", "찾은 정답 근거 (개)", (20.4, 28.4), "{:.0f}"), (0.545, "recall", "recall (%)", (47.5, 68.5), "{:.1f}")):
        axes = figure.add_axes([left, 0.10, 0.42, 0.56])
        scale = 100 if column == "recall" else 1
        axes.set(xlim=(-0.4, len(betas) - 0.5), ylim=limits)
        figure.text(left, 0.70, title, fontsize=13, fontweight="bold", color=INK, va="center")
        axes.axhline(baseline[column] * scale, color=INK, lw=1.2, linestyle=(0, (4, 3)))
        axes.text(-0.35, baseline[column] * scale + (limits[1] - limits[0]) * 0.035, "A  " + form.format(baseline[column] * scale), fontsize=11, fontweight="bold", color=INK, va="center")
        for (group, color, _), side in zip(series, (1, -1)):
            values = [table.loc[(group, beta), column] * scale for beta in betas]
            axes.plot(range(len(betas)), values, color=color, lw=2, marker="o", markersize=8, zorder=3)
            for x, value in enumerate(values):
                axes.text(x, value + side * (limits[1] - limits[0]) * 0.062, form.format(value), fontsize=10.5, color=INK, ha="center", va="center", zorder=4, bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
        axes.set_xticks(range(len(betas)), [f"{beta:g}" for beta in betas], fontsize=11, color=SUB)
        axes.set_yticks([])
        axes.tick_params(length=0)
        for side in ("top", "right", "left"):
            axes.spines[side].set_visible(False)
        axes.spines["bottom"].set_color(LINE)
    legend = _blank(figure, [0.05, 0.765, 0.9, 0.05])
    legend.set(xlim=(0, 100), ylim=(0, 1))
    for x, (_, color, label) in zip((0, 27), series):
        legend.plot([x, x + 2.4], [0.5, 0.5], color=color, lw=2.4)
        legend.scatter([x + 1.2], [0.5], s=45, color=color)
        legend.text(x + 3.4, 0.5, label, fontsize=11, color=INK, va="center")
    _save(figure, path)


def beta_ranks(ranks, found, kinds, path):
    """ranks, found: 줄은 근거, 열은 A와 β 값. kinds: 근거마다의 타입."""
    height = 2.0 + 0.47 * len(ranks)
    figure = _figure(12, height, "β를 키우자 일정표 2개와 도식 1개를 새로 찾았고, 1위까지 올라가고도 빠진 근거가 있다", "숫자: 검색어 4개 중 가장 높은 정답 순위 (평균 제거 안 함). 표·일정표·도식 근거 중 결과가 바뀌었거나 10위 안에서 빠진 것만 모았다.")
    axes = _blank(figure, [0.025, 0.02, 0.95, 1 - 1.4 / height])
    axes.set(xlim=(0, 100), ylim=(len(ranks) + 0.05, -0.75))
    styles = {"전달됨": (BLUE, "white"), "10위 안이지만 합칠 때 빠짐": ("#fbd0b9", INK), "10위 밖": (TRACK, SUB)}
    for column, name in enumerate(ranks.columns):
        x = 21 + column * 8.8
        axes.text(x, -0.35, "A" if name == "A" else f"β {name:g}", fontsize=11.5, fontweight="bold", color=INK, ha="center", va="center")
        for row, key in enumerate(ranks.index):
            state = "전달됨" if found.loc[key, name] else "10위 안이지만 합칠 때 빠짐" if ranks.loc[key, name] <= 10 else "10위 밖"
            fill, ink = styles[state]
            axes.add_patch(Rectangle((x - 4.25, row + 0.05), 8.5, 0.9, color=fill, lw=0))
            axes.text(x, row + 0.5, f"{ranks.loc[key, name]}위", fontsize=11.5, color=ink, ha="center", va="center")
    for row, key in enumerate(ranks.index):
        axes.text(0, row + 0.5, f"{key}  {kinds[key]}", fontsize=12, color=INK, va="center")
    legend = _blank(figure, [0.025, 1 - 1.22 / height, 0.95, 0.24 / height])
    legend.set(xlim=(0, 100), ylim=(0, 1))
    for x, (label, (fill, _)) in zip((0, 13, 41), styles.items()):
        legend.add_patch(Rectangle((x, 0.05), 2, 0.9, color=fill, lw=0))
        legend.text(x + 2.8, 0.5, label, fontsize=11, color=INK, va="center")
    _save(figure, path)


def missing_ranks(before, after, kinds, path):
    """before, after: 줄은 근거, 열은 검색어 4개의 순위인 표. 조건 A와 β 0.2를 나란히 놓는다."""
    height = 2.2 + 0.56 * len(before)
    figure = _figure(12, height, "30위 밖으로 빠진 정답 5개는 모두 검색어 하나에서는 30위 안에 있었다", "숫자: 정답의 검색어별 순위. A의 30개 안에는 있고 β 0.2(처음 식)의 30개에는 없는 근거다. 색칠한 칸이 30위 안이다.")
    axes = _blank(figure, [0.025, 0.02, 0.95, 1 - 1.15 / height])
    axes.set(xlim=(0, 100), ylim=(len(before) + 0.05, -1.35))
    for start, title, table in ((19, "A  기존 방식", before), (62, "β 0.2  (처음 식)", after)):
        axes.text(start + 18, -1.0, title, fontsize=12.5, fontweight="bold", color=INK, ha="center", va="center")
        for column, name in enumerate(table.columns):
            x = start + column * 9.2
            axes.text(x + 4.4, -0.35, name, fontsize=10.5, color=SUB, ha="center", va="center")
            for row, key in enumerate(table.index):
                rank = table.loc[key, name]
                axes.add_patch(Rectangle((x, row + 0.06), 8.8, 0.88, color=BLUE if rank <= 30 else TRACK, lw=0))
                axes.text(x + 4.4, row + 0.5, f"{rank}위", fontsize=11.5, color="white" if rank <= 30 else SUB, ha="center", va="center")
    for row, key in enumerate(before.index):
        axes.text(0, row + 0.5, f"{key}  {kinds[key]}", fontsize=12, color=INK, va="center")
    _save(figure, path)


def formula_scores(old, new, baseline, path):
    """old, new: 줄은 β, 열은 recall@10과 Hit@30인 표. baseline: 조건 A의 같은 값."""
    figure = _figure(12, 5.4, "길이를 다시 맞추자 모든 β에서 두 점수가 올랐다. Hit@30은 β를 키우면 여전히 내려간다", "가로축은 β 값이다 (간격은 일정하지 않다). 점선은 기존 방식 A다. 평균 제거는 하지 않았다.")
    betas = old.index.tolist()
    for left, column, limits in ((0.05, "recall@10", (54, 72)), (0.545, "Hit@30", (64, 91))):
        axes = figure.add_axes([left, 0.10, 0.42, 0.56])
        axes.set(xlim=(-0.4, len(betas) - 0.5), ylim=limits)
        figure.text(left, 0.70, f"{column} (%)", fontsize=13, fontweight="bold", color=INK, va="center")
        span = limits[1] - limits[0]
        axes.axhline(baseline[column] * 100, color=INK, lw=1.2, linestyle=(0, (4, 3)))
        axes.text(len(betas) - 0.55, baseline[column] * 100 + span * 0.035, f"A  {baseline[column] * 100:.1f}", fontsize=11, fontweight="bold", color=INK, ha="right", va="center", bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
        for table, color, side in ((new, BLUE, 1), (old, GRAY, -1)):
            values = [table.loc[beta, column] * 100 for beta in betas]
            axes.plot(range(len(betas)), values, color=color, lw=2, marker="o", markersize=8, zorder=3)
            for x, value in enumerate(values):
                below = side < 0 or abs(value - baseline[column] * 100) < span * 0.02
                axes.text(x, value + (-1 if below else 1) * span * 0.065, f"{value:.1f}", fontsize=10.5, color=INK, ha="center", va="center", zorder=4, bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
        axes.set_xticks(range(len(betas)), [f"{beta:g}" for beta in betas], fontsize=11, color=SUB)
        axes.set_yticks([])
        axes.tick_params(length=0)
        for side in ("top", "right", "left"):
            axes.spines[side].set_visible(False)
        axes.spines["bottom"].set_color(LINE)
    legend = _blank(figure, [0.05, 0.765, 0.9, 0.05])
    legend.set(xlim=(0, 100), ylim=(0, 1))
    for x, color, label in ((0, BLUE, "고친 식 (길이를 1로 맞춤)"), (27, GRAY, "처음 식 (B, C 계열)")):
        legend.plot([x, x + 2.4], [0.5, 0.5], color=color, lw=2.4)
        legend.scatter([x + 1.2], [0.5], s=45, color=color)
        legend.text(x + 3.4, 0.5, label, fontsize=11, color=INK, va="center")
    _save(figure, path)


def selection_scores(rows, targets, path):
    """rows: [(방법, 실행마다의 {타입 정확도, recall@10, Hit@30} 목록)]. targets: 미리 정한 목표."""
    height = 2.3 + 0.52 * len(rows)
    figure = _figure(12, height, "문서 목차를 보여 주면 타입을 더 맞혔지만, 두 목표를 함께 넘은 방법은 없다", "점 하나가 실행 한 번이다. 점선은 미리 정한 목표다. 검색어 문장은 모두 같고 타입을 고르는 프롬프트만 다르다 (고친 식, β 0.1).")
    columns = [("타입 정확도", (0.38, 0.72), None), ("recall@10", (0.58, 0.73), targets["recall@10"]), ("Hit@30", (0.72, 0.88), targets["Hit@30"])]
    bottom, top = 0.05, 1 - 1.55 / height
    for position, (column, limits, target) in enumerate(columns):
        left = 0.25 + position * 0.25
        axes = figure.add_axes([left, bottom, 0.215, top - bottom])
        axes.set(xlim=limits, ylim=(len(rows) - 0.4, -0.6))
        axes.axis("off")
        title = column if target is None else f"{column}  (목표 {target:.1%})"
        figure.text(left, top + 0.27 / height, title, fontsize=12, fontweight="bold", color=INK, va="center")
        if target is not None:
            axes.axvline(target, color=INK, lw=1.2, linestyle=(0, (4, 3)))
        for row, (name, runs) in enumerate(rows):
            axes.plot(limits, [row, row], color=TRACK, lw=1, zorder=1)
            values = sorted(run[column] for run in runs if run[column] is not None)
            if not values:
                axes.text(limits[0], row, "타입을 쓰지 않음", fontsize=10.5, color=SUB, va="center", bbox={"facecolor": "white", "edgecolor": "none", "pad": 2})
                continue
            passed = target is not None and values[0] >= target - 1e-9
            axes.plot([values[0], values[-1]], [row, row], color=BLUE if passed else GRAY, lw=2.4, zorder=2)
            axes.scatter(values, [row] * len(values), s=75, color=BLUE if passed else GRAY, edgecolor="white", linewidth=1.2, zorder=3)
            label = f"{values[0] * 100:.1f}" if values[-1] - values[0] < 1e-9 else f"{values[0] * 100:.1f}~{values[-1] * 100:.1f}"
            axes.text(values[-1] + (limits[1] - limits[0]) * 0.035, row, label, fontsize=10.5, color=INK, va="center", zorder=4, bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
    axes = _blank(figure, [0.025, bottom, 0.22, top - bottom])
    axes.set(xlim=(0, 1), ylim=(len(rows) - 0.4, -0.6))
    for row, (name, runs) in enumerate(rows):
        axes.text(0, row, name + (f"  ({len(runs)}번)" if len(runs) > 1 else ""), fontsize=11.5, color=INK, va="center")
    legend = _blank(figure, [0.25, top + 0.42 / height, 0.7, 0.24 / height])
    legend.set(xlim=(0, 100), ylim=(0, 1))
    for x, color, label in ((0, BLUE, "실행한 만큼 모두 목표 이상"), (32, GRAY, "그 밖")):
        legend.scatter([x + 1], [0.5], s=65, color=color)
        legend.text(x + 3, 0.5, label, fontsize=11, color=INK, va="center")
    _save(figure, path)


def final_steps(steps, final, baseline, path):
    """final, baseline: 단계마다 한 줄인 표. 검색 방안을 하나씩 더했을 때의 점수를 그린다."""
    first, last = final["recall@10"].iloc[0], final["recall@10"].iloc[-1]
    figure = _figure(12, 5.0, f"검색 방안 세 가지를 더하자 C 개선안의 recall@10이 {first:.1%}에서 {last:.1%}로 올랐다", "왼쪽에서 오른쪽으로 방안을 하나씩 더했다. 검색어 문장의 바탕과 질문 30개는 모두 같다. 단위는 %다.")
    for position, column in enumerate(("recall@10", "recall@30", "Hit@30")):
        axes = figure.add_axes([0.035 + position * 0.325, 0.16, 0.29, 0.53])
        axes.set(xlim=(-0.4, len(steps) - 0.6), ylim=(58, 100))
        axes.set_title(column, fontsize=13, fontweight="bold", color=INK, loc="left", pad=8)
        for table, other, color in ((baseline, final, GRAY), (final, baseline, BLUE)):
            values = [value * 100 for value in table[column]]
            axes.plot(range(len(steps)), values, color=color, lw=2, marker="o", markersize=8, zorder=3)
            for x, (value, rival) in enumerate(zip(values, other[column] * 100)):
                if color == GRAY and abs(value - rival) < 1e-9:
                    continue  # 두 점이 겹치면 숫자를 한 번만 적는다.
                above = value > rival or abs(value - rival) < 1e-9
                axes.text(x, value + (2.6 if above else -2.6), f"{value:.1f}", fontsize=10.5, fontweight="bold" if color == BLUE else "normal", color=INK, ha="center", va="center", zorder=4)
        axes.set_xticks(range(len(steps)), steps, fontsize=9.5, color=SUB)
        axes.set_yticks([])
        axes.tick_params(length=0)
        for side in ("top", "right", "left"):
            axes.spines[side].set_visible(False)
        axes.spines["bottom"].set_color(LINE)
    legend = _blank(figure, [0.035, 0.765, 0.9, 0.05])
    legend.set(xlim=(0, 100), ylim=(0, 1))
    for x, color, label in ((0, BLUE, "C 개선안 (길이 맞춤, β 0.1, λ 0)"), (34, GRAY, "A (기존 0.5:1)")):
        legend.plot([x, x + 2.4], [0.5, 0.5], color=color, lw=2.4)
        legend.scatter([x + 1.2], [0.5], s=45, color=color)
        legend.text(x + 3.4, 0.5, label, fontsize=11, color=INK, va="center")
    _save(figure, path)


def final_formulas(rows, evidence_count, path):
    """rows: [(이름, 방안 적용 전 점수, 적용 후 점수, C 개선안인지)]"""
    best = max(rows, key=lambda row: row[2]["recall@10"])[2]["recall@10"]
    height = 2.0 + 0.55 * len(rows)
    figure = _figure(12, height, f"검색 방안을 모두 더하면 C 개선안의 recall@10이 {best:.1%}로 가장 높다", "흰 점은 v3 검색어 그대로, 색 점은 검색 방안 세 가지를 모두 더한 점수다. 오른쪽 숫자는 모두 더한 뒤의 값이다.")
    axes = _blank(figure, [0.025, 0.03, 0.95, 1 - 1.2 / height])
    axes.set(xlim=(0, 100), ylim=(len(rows) - 0.4, -1.0))
    left, right, low, high = 27, 66, 0.48, 0.92
    place = lambda value: left + (value - low) / (high - low) * (right - left)
    axes.text(left, -0.7, "recall@10", fontsize=11, color=SUB, va="center")
    columns = [(75, "recall@30"), (84, "Hit@30"), (95, f"찾은 근거 ({evidence_count}개 중)")]
    for x, label in columns:
        axes.text(x, -0.7, label, fontsize=11, color=SUB, ha="center", va="center")
    for row, (name, before, after, chosen) in enumerate(rows):
        color, weight = (BLUE, "bold") if chosen else (GRAY, "normal")
        start, end = place(before["recall@10"]), place(after["recall@10"])
        axes.text(0, row, name, fontsize=12, fontweight=weight, color=INK, va="center")
        axes.plot([left, right], [row, row], color=TRACK, lw=1, zorder=1)
        axes.plot([start, end], [row, row], color=color, lw=2.4, zorder=2)
        axes.scatter([start], [row], s=70, facecolor="white", edgecolor=color, linewidth=2, zorder=3)
        axes.scatter([end], [row], s=80, color=color, zorder=3)
        axes.text(start - 1.4, row, f"{before['recall@10'] * 100:.1f}", fontsize=10.5, color=SUB, ha="right", va="center", bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
        axes.text(end + 1.4, row, f"{after['recall@10'] * 100:.1f}", fontsize=11, fontweight=weight, color=INK, va="center", zorder=4, bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
        for (x, _), text in zip(columns, (f"{after['recall@30']:.1%}", f"{after['Hit@30']:.1%}", f"{after['근거@10']:.0f}개")):
            axes.text(x, row, text, fontsize=11.5, fontweight=weight, color=INK, ha="center", va="center")
    _save(figure, path)
