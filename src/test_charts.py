import matplotlib
import matplotlib.pyplot as plt
import pytest

from charts import draw_generation_chart, draw_cashflow_chart
from calculator import yearly_generation, yearly_net_income, cumulative_cashflow
from font_setup import setup_chinese_font


def _data():
    gens = yearly_generation(50, 1200, 0.8, 2, 0.55, 25)
    nets = yearly_net_income(gens, 0.5, 2000)
    cum = cumulative_cashflow(100000, nets)
    return list(range(1, 26)), gens, cum


def test_generation_chart_bars():
    fig, ax = plt.subplots()
    years, gens, _ = _data()
    draw_generation_chart(ax, years, gens)
    assert len(ax.patches) == 25
    heights = [p.get_height() for p in ax.patches]
    assert heights[0] == pytest.approx(48000)
    plt.close(fig)


def test_cashflow_chart_line():
    fig, ax = plt.subplots()
    years, _, cum = _data()
    draw_cashflow_chart(ax, years, cum)
    assert len(ax.lines) >= 2
    ydata = ax.lines[0].get_ydata()
    assert len(ydata) == 25
    assert ydata[-1] == pytest.approx(cum[-1])
    plt.close(fig)


def test_chinese_font_available():
    name = setup_chinese_font()
    if name is None:
        pytest.fail(
            "未找到中文字体。Linux 执行：apt-get install -y fonts-noto-cjk "
            "然后 rm -rf ~/.cache/matplotlib 再跑 pytest。"
        )
    assert name in matplotlib.rcParams["font.sans-serif"]


def test_font_negative_sign_config():
    setup_chinese_font()
    assert matplotlib.rcParams["axes.unicode_minus"] is False