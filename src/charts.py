
def draw_generation_chart(ax, years: list[int], generations: list[float]):
    """发电量柱状图"""
    ax.bar(years, generations, color="#4a90d9")
    ax.set_xlabel("年份")
    ax.set_ylabel("发电量 (kWh)")
    ax.set_title("逐年发电量")
    ax.grid(axis="y", alpha=0.3)
def draw_cashflow_chart(ax, years, cumulative_cashflow):
    """累计现金流折线图，画一条 y=0 的参考线"""
    ax.plot(years, cumulative_cashflow, color="#d9534f", marker="o", markersize=3)
    ax.axhline(0, color="gray", linewidth=0.8, linestyle="--")
    ax.set_xlabel("年份")
    ax.set_ylabel("累计现金流 (元)")
    ax.set_title("累计现金流")
    ax.grid(alpha=0.3)