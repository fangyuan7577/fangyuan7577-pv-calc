
# charts.py
# 图表配色与界面主题联动：浅色沿用 style.qss 蓝系；深色自动提亮、换深底浅字。
# 主色系：主蓝 #2563eb / 亮蓝 #3b82f6 / 深蓝 #1d4ed8 / 深色提亮 #60a5fa

# 浅色主题调色板（保持原有白底黑字观感）
_LIGHT = {
    "bar": "#3b82f6",     # 发电量柱：亮蓝
    "line": "#1d4ed8",    # 现金流折线：深蓝
    "bg": "#ffffff",      # 图/坐标轴背景
    "grid": "#e2e8f0",    # 网格线
    "spine": "#e2e8f0",   # 坐标轴脊线
    "text": "#64748b",    # 刻度文字
    "label": "#475569",   # 轴标题
    "title": "#1e293b",   # 图表标题
    "zero": "#cbd5e1",    # y=0 参考线
}

# 深色主题调色板（深底 + 柔和浅灰字 + 提亮的主色，护眼低对比）
_DARK = {
    "bar": "#60a5fa",     # 柱：提亮蓝，深底上更清晰
    "line": "#93c5fd",    # 折线：更亮的浅蓝
    "bg": "#2d2d2d",      # 图/坐标轴背景：深灰
    "grid": "#3a3a3a",    # 网格线：暗灰（低对比，不刺眼）
    "spine": "#4a4a4a",   # 脊线：中暗灰
    "text": "#d4d4d4",    # 刻度文字：柔和浅灰（避免纯白光晕）
    "label": "#d4d4d4",   # 轴标题：柔和浅灰
    "title": "#d4d4d4",   # 标题：柔和浅灰
    "zero": "#555555",    # y=0 参考线：中灰
}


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
    """发电量柱状图"""
    c = _palette(is_dark_mode)
    ax.bar(years, generations, color=c["bar"])
    ax.set_xlabel("年份")
    ax.set_ylabel("发电量 (kWh)")
    ax.set_title("逐年发电量")
    _base_style(ax, is_dark_mode)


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

