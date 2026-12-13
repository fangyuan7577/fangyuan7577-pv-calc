
# charts.py
# 图表配色与界面主题联动：浅色沿用 style.qss 蓝系；深色自动提亮、换深底浅字。
# 主色系：主蓝 #2563eb / 亮蓝 #3b82f6 / 深蓝 #1d4ed8 / 深色提亮 #60a5fa

# 浅色主题调色板（纯白底，降低饱和避免大面块刺眼）
_LIGHT = {
    "bar": "#60a5fa",     # 发电量柱：柔和蓝（原 #3b82f6 在纯白底上偏艳）
    "line": "#2563eb",    # 现金流折线：主蓝，细线用色仍可饱和
    "bg": "#ffffff",      # 图/坐标轴背景
    "grid": "#e5e7eb",    # 网格线：与 QSS 描边同色
    "spine": "#e5e7eb",   # 坐标轴脊线
    "text": "#64748b",    # 刻度文字
    "label": "#475569",   # 轴标题
    "title": "#1e293b",   # 图表标题
    "zero": "#cbd5e1",    # y=0 参考线
}

# 深色主题调色板（与 style_dark.qss 同一套中性灰色系，
# 图表底色取 L2 表面色 #252526，与区块/卡片无缝衔接）
_DARK = {
    "bar": "#60a5fa",     # 柱：提亮蓝，深底上更清晰
    "line": "#93c5fd",    # 折线：更亮的浅蓝
    "bg": "#252526",      # 图/坐标轴背景：与 QSS 表面色一致
    "grid": "#2e2e2e",    # 网格线：暗灰阶，低对比不刺眼
    "spine": "#3c3c3c",   # 脊线：与 QSS 描边同色
    "text": "#a0a0a0",    # 刻度文字：柔和灰
    "label": "#c8c8c8",   # 轴标题：略亮于刻度
    "title": "#e8e8e8",   # 标题：最亮一档
    "zero": "#4a4a4a",    # y=0 参考线：中灰
}


def chart_bg(is_dark_mode: bool = False) -> str:
    """返回图表底色，供 UI 层绘制空白占位时与图表区保持一致。"""
    return _palette(is_dark_mode)["bg"]


def _palette(is_dark_mode: bool) -> dict:
    return _DARK if is_dark_mode else _LIGHT


def _base_style(ax, is_dark_mode: bool = False):
    """统一图表的底色、网格、脊线与文字；浅色白底黑字、深色深底浅字。"""
    c = _palette(is_dark_mode)
    ax.set_facecolor(c["bg"])
    ax.figure.set_facecolor(c["bg"])
    ax.grid(axis="y", color=c["grid"], linewidth=0.8, alpha=1.0)
    ax.set_axisbelow(True)  # 网格置于图形下方，避免压住柱子/折线
    for spine in ax.spines.values():
        spine.set_color(c["spine"])
        spine.set_linewidth(1.0)
    ax.tick_params(axis="both", colors=c["text"], labelsize=9)
    ax.set_title(ax.get_title(), color=c["title"], fontsize=11, fontweight="bold")
    ax.xaxis.label.set_color(c["label"])
    ax.yaxis.label.set_color(c["label"])


def draw_placeholder(ax, is_dark_mode: bool = False, text: str = "等待计算…"):
    """无数据时的占位：隐藏默认 0.0–1.0 坐标轴，居中显示提示文字（主题自适应）。"""
    c = _palette(is_dark_mode)
    ax.set_facecolor(c["bg"])
    ax.figure.set_facecolor(c["bg"])
    # 去掉难看的默认刻度与坐标轴
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.grid(False)
    ax.text(0.5, 0.5, text,
            transform=ax.transAxes, ha="center", va="center",
            color=c["text"], fontsize=13, alpha=0.85)



def draw_generation_chart(ax, years: list[int], generations: list[float],
                          is_dark_mode: bool = False):
    """发电量柱状图。

    Y 轴不做「从 0 开始」的强制约束：逐年发电量衰减幅度通常只有 1~2%，
    若从 0 起算，柱高几乎一致，看不出衰减趋势。这里把下限定在
    数据最小值的下方留白处，让微小的逐年差异清晰可辨。
    """
    c = _palette(is_dark_mode)
    ax.bar(years, generations, color=c["bar"])
    ax.set_xlabel("年份")
    ax.set_ylabel("发电量 (kWh)")
    ax.set_title("逐年发电量")
    _base_style(ax, is_dark_mode)
    _fit_y_axis_to_data(ax, generations)


def _fit_y_axis_to_data(ax, values):
    """把 Y 轴范围收到数据实际区间附近，避免从 0 起算抹平细微变化。

    - 全为正值：下限取 min 下方 8% 余量（不强制包含 0），上限取 max 上方 8%
    - 数据跨越 0：保留上下对称余量，不做截断（避免误伤正负混合数据）
    - 数据全为 0 或空：回退到 matplotlib 默认行为
    """
    vals = [v for v in values if v is not None]
    if not vals:
        return
    vmin, vmax = min(vals), max(vals)
    if vmin == vmax:
        # 完全平坦：上下各留 10% 余量，避免 y 轴退化为一条线
        pad = abs(vmin) * 0.1 or 1.0
        ax.set_ylim(vmin - pad, vmax + pad)
        return
    span = vmax - vmin
    if vmin > 0:
        ax.set_ylim(vmin - span * 0.08, vmax + span * 0.08)
    elif vmax < 0:
        ax.set_ylim(vmin - abs(span) * 0.08, vmax + abs(span) * 0.08)
    else:
        # 跨越 0，保留 0 作为视觉基准
        ax.set_ylim(vmin - abs(span) * 0.08, vmax + abs(span) * 0.08)


def draw_cashflow_chart(ax, years, cumulative_cashflow, is_dark_mode: bool = False):
    """累计现金流折线图，画一条 y=0 的参考线"""
    c = _palette(is_dark_mode)
    ax.plot(years, cumulative_cashflow, color=c["line"],
            marker="o", markersize=3)
    ax.axhline(0, color=c["zero"], linewidth=0.8, linestyle="--")
    ax.set_xlabel("年份")
    ax.set_ylabel("累计现金流 (元)")
    ax.set_title("累计现金流")
    _base_style(ax, is_dark_mode)
    ax.grid(axis="x", color=c["grid"], linewidth=0.8, alpha=1.0)


def draw_compare_chart(ax, label_a: str, cum_a: list[float],
                       label_b: str, cum_b: list[float],
                       is_dark_mode: bool = False):
    """双方案累计现金流对比曲线。

    cum_a / cum_b 为两套方案的逐年累计现金流（元）。两条线用不同颜色与
    线型区分，并画 y=0 参考线帮助快速判断各自回本节点。
    """
    c = _palette(is_dark_mode)
    # 对比用第二色：绿色系（与蓝色的方案A区分度高，且不偏离蓝绿主色系）
    color_b = "#22c55e" if not is_dark_mode else "#4ade80"

    years_a = list(range(1, len(cum_a) + 1))
    years_b = list(range(1, len(cum_b) + 1))
    ax.plot(years_a, cum_a, color=c["line"], marker="o", markersize=3,
            linewidth=1.8, label=label_a)

    def _first_cross(years, cums):
        """返回累计现金流首次 >= 0 的年份（回本节点），无则 None。"""
        for yr, v in zip(years, cums):
            if v >= 0:
                return yr
        return None

    cross_a = _first_cross(years_a, cum_a)
    cross_b = _first_cross(years_b, cum_b)

    ax.plot(years_b, cum_b, color=color_b, marker="s", markersize=3,
            linewidth=1.8, label=label_b)
    ax.axhline(0, color=c["zero"], linewidth=0.8, linestyle="--")

    # 在各自回本年份处打一个标记，方便一眼看出「谁先穿过 0 轴」
    for cross, color in ((cross_a, c["line"]), (cross_b, color_b)):
        if cross is not None:
            ax.axvline(cross, color=color, linewidth=0.7, linestyle=":", alpha=0.55)

    ax.set_xlabel("年份")
    ax.set_ylabel("累计现金流 (元)")
    ax.set_title("方案累计现金流对比")
    _base_style(ax, is_dark_mode)
    ax.grid(axis="x", color=c["grid"], linewidth=0.8, alpha=1.0)
    legend = ax.legend(loc="best", fontsize=9, frameon=False)
    if legend is not None:
        for text in legend.get_texts():
            text.set_color(c["label"])


def draw_radar_chart(ax, labels: list[str], values: list[float],
                     is_dark_mode: bool = False):
    """项目健康度五维雷达图。

    labels / values 一一对应，values 取值 0~100。图形以极坐标绘制，
    顶点标注维度名，并在每个轴旁标出分数，便于一眼看出强项与短板。
    """
    import numpy as np

    c = _palette(is_dark_mode)
    n = len(labels)
    if n == 0:
        return

    # 极坐标：按维度数等分圆周
    angles = np.linspace(0, 2 * np.pi, n, endpoint=False).tolist()
    vals = [max(0.0, min(100.0, float(v))) for v in values]
    # 闭合图形（首尾相接）
    angles_closed = angles + angles[:1]
    vals_closed = vals + vals[:1]

    ax.clear()
    ax.set_theta_offset(np.pi / 2)      # 让第一个维度朝正上方
    ax.set_theta_direction(-1)          # 顺时针排列，阅读更自然
    ax.set_facecolor(c["bg"])
    ax.figure.set_facecolor(c["bg"])

    # 网格与刻度：0~100 分，5 档
    ax.set_ylim(0, 100)
    radii = [20, 40, 60, 80, 100]
    ax.set_yticks(radii)
    ax.set_yticklabels([str(r) for r in radii], color=c["text"], fontsize=8)
    ax.set_rlabel_position(0)

    ax.set_xticks(angles)
    ax.set_xticklabels(labels, color=c["label"], fontsize=10)

    ax.grid(color=c["grid"], linewidth=0.8)
    ax.spines["polar"].set_color(c["spine"])
    ax.tick_params(colors=c["text"])

    # 填充区域 + 描边
    fill_color = "#2563eb" if not is_dark_mode else "#60a5fa"
    ax.plot(angles_closed, vals_closed, color=fill_color,
            linewidth=2.0, marker="o", markersize=4)
    ax.fill(angles_closed, vals_closed, color=fill_color, alpha=0.22)

    # 每个顶点旁标注具体分数
    for ang, val in zip(angles, vals):
        ax.text(ang, min(100, val + 9), f"{val:.0f}",
                ha="center", va="center", color=c["title"],
                fontsize=9, fontweight="bold")

    ax.set_title("项目健康度评估", color=c["title"], fontsize=12,
                 fontweight="bold", pad=18)


def plot_sensitivity(ax, price_pcts, irr_pcts, is_dark_mode: bool = False):
    """电价敏感度分析折线图。

    price_pcts: 电价浮动百分比列表（如 -20..20）
    irr_pcts:   对应的 IRR 百分比列表，无法计算的点用 None 表示（自动跳过不连）
    """
    c = _palette(is_dark_mode)
    xs, ys = [], []
    for x, y in zip(price_pcts, irr_pcts):
        if y is not None:
            xs.append(x)
            ys.append(y)

    if xs:
        ax.plot(xs, ys, color=c["line"], marker="o", markersize=5, linewidth=1.8)
        # 在基准（0%）处画一条竖向参考线
        ax.axvline(0, color=c["zero"], linewidth=0.8, linestyle="--")

    ax.set_xlabel("电价浮动 (%)")
    ax.set_ylabel("IRR (%)")
    ax.set_title("电价敏感度分析")
    _base_style(ax, is_dark_mode)
    ax.grid(axis="x", color=c["grid"], linewidth=0.8, alpha=1.0)
    ax.set_xticks(list(price_pcts))

