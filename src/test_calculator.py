
import pytest
from calculator import (
    first_year_generation, yearly_generation,
    yearly_net_income, static_payback, calculate_irr,
)
def test_first_year_generation():
    assert first_year_generation(50, 1200, 0.8) == pytest.approx(48000)
def test_year1_no_decay():
    gens = yearly_generation(50, 1200, 0.8, 2, 0.55, 3)
    assert gens[0] == pytest.approx(48000)
def test_year2_decay():
    gens = yearly_generation(50, 1200, 0.8, 2, 0.55, 3)
    assert gens[1] == pytest.approx(48000 * 0.98)
def test_year3_decay():
    gens = yearly_generation(50, 1200, 0.8, 2, 0.55, 3)
    assert gens[2] == pytest.approx(48000 * 0.98 * 0.9945)
def test_zero_decay_constant():
    gens = yearly_generation(50, 1200, 0.8, 0, 0, 25)
    assert len(gens) == 25
    assert all(g == pytest.approx(48000) for g in gens)
def test_negative_income_payback_none():
    assert static_payback(1000, [-100] * 25) is None
def test_payback_interpolation():
    # 投资100，年净收益[60,60,60]：第2年累计120≥100
    # 回收期 = 1 + (100-60)/60
    assert static_payback(100, [60, 60, 60]) == pytest.approx(1 + 40 / 60)
def test_irr_zero_investment():
    assert calculate_irr(0, [10] * 25) is None
def test_irr_known_value():
    # -100，一年后+110，IRR=10%
    assert calculate_irr(100, [110]) == pytest.approx(0.10, rel=1e-3)
def test_capacity_lower_bound():
    assert first_year_generation(0.5, 800, 0.6) == pytest.approx(240)
def test_capacity_upper_bound():
    assert first_year_generation(50000, 800, 0.6) == pytest.approx(24_000_000)
def test_invalid_inputs_raise():
    with pytest.raises(ValueError):
        first_year_generation(-1, 1200, 0.8)
    with pytest.raises(ValueError):
        first_year_generation(50, 1200, 1.5)
def test_cumulative_cashflow_start_negative():
    from calculator import cumulative_cashflow
    nets = [22000, 21500, 21000]
    cum = cumulative_cashflow(100000, nets)
    assert len(cum) == 3
    assert cum[0] == pytest.approx(-78000)   # 22000 - 100000
    assert cum[1] == pytest.approx(-56500)   # -78000 + 21500


# ---------------- 温度折损 ----------------
from calculator import temperature_loss_factor


def test_temperature_loss_factor_below_threshold_is_one():
    assert temperature_loss_factor(25.0) == pytest.approx(1.0)
    assert temperature_loss_factor(20.0) == pytest.approx(1.0)


def test_temperature_loss_factor_above_threshold():
    # 30℃：1 - 5*0.4% = 0.98
    assert temperature_loss_factor(30.0) == pytest.approx(0.98)


def test_temperature_loss_factor_invalid_is_one():
    assert temperature_loss_factor("bad") == pytest.approx(1.0)
    assert temperature_loss_factor(None) == pytest.approx(1.0)


def test_yearly_generation_with_temp():
    no_t = yearly_generation(50, 1200, 0.8, 2, 0.55, 25)
    hot = yearly_generation(50, 1200, 0.8, 2, 0.55, 25, peak_temp_c=35.0)
    # 35℃：系数 = 1 - 10*0.4% = 0.96
    assert hot[0] == pytest.approx(no_t[0] * 0.96)


# ---------------- 统一入口 compute_project ----------------
from calculator import compute_project


def _p(**over):
    base = dict(name="t", capacity=50, hours=1200, pr=0.80, d1=2.0, d2=0.55,
                price=0.5, opex=2000, investment=100000, years=25)
    base.update(over)
    return base


def test_compute_project_basic_fields():
    r = compute_project(_p())
    assert r["first_gen"] == pytest.approx(48000.0)
    assert r["first_net"] == pytest.approx(48000 * 0.5 - 2000)
    assert len(r["gens"]) == 25
    assert r["total_gen"] == pytest.approx(sum(r["gens"]))
    assert r["final_cum"] == pytest.approx(-100000 + r["total_net"])


def test_compute_project_irr_and_payback_consistent():
    r = compute_project(_p())
    # 25 年、年净收益约 2.2 万、投资 10 万 -> 应能回本且 IRR 为正
    assert r["payback"] is not None and r["payback"] > 0
    assert r["irr_pct"] is not None and r["irr_pct"] > 0


# ---------------- 敏感度 ----------------
from calculator import sensitivity_irr


def test_sensitivity_irr_monotonic_and_length():
    vals = sensitivity_irr(50, 1200, 0.8, 2, 0.55, 25, 0.5, 2000, 100000)
    assert len(vals) == len([-20, -15, -10, -5, 0, 5, 10, 15, 20])
    # 电价越高 IRR 越高（无解跳过，这里取两端均存在的部分）
    pairs = [(p, i) for p, i in zip([-20, -15, -10, -5, 0, 5, 10, 15, 20], vals)
             if i is not None]
    assert pairs[-1][1] > pairs[0][1]


# ---------------- 健康度评分 ----------------
from calculator import project_health_scores, HEALTH_DIMENSIONS


def test_health_scores_range_and_keys():
    s = project_health_scores(50, 1200, 0.8, 2, 0.55, 25, 0.5, 2000,
                              100000, 12.0, 6.0)
    assert set(s) == set(HEALTH_DIMENSIONS)
    assert all(0.0 <= v <= 100.0 for v in s.values())


def test_health_scores_unknown_irr_scores_zero_return():
    s = project_health_scores(50, 1200, 0.8, 2, 0.55, 25, 0.5, 2000,
                              100000, None, None)
    assert s["收益率"] == 0.0
    assert s["回本速度"] == 0.0


# ---------------- NPV / 动态回收期 / LCOE ----------------
from calculator import npv, dynamic_payback, lcoe, DEFAULT_DISCOUNT_RATE


def test_npv_zero_at_irr():
    """以 IRR 为折现率时 NPV 应约等于 0（IRR 即 NPV=0 的折现率）。"""
    r = compute_project(_p())
    assert npv(100000, r["nets"], r["irr"]) == pytest.approx(0.0, abs=1e-6)


def test_npv_positive_when_return_exceeds_discount():
    # 高回报项目在 6% 折现下 NPV 为正
    r = compute_project(_p())
    assert npv(100000, r["nets"], DEFAULT_DISCOUNT_RATE) > 0


def test_npv_negative_when_investment_huge():
    r = compute_project(_p())
    assert npv(10_000_000, r["nets"], DEFAULT_DISCOUNT_RATE) < 0


def test_dynamic_payback_later_than_static():
    """动态回收期（折现后）应不短于静态回收期。"""
    r = compute_project(_p())
    assert r["dynamic_payback"] >= r["payback"] - 1e-9


def test_lcoe_between_zero_and_price_and_decreasing_with_generation():
    r = compute_project(_p())
    lc = lcoe(100000, 2000, r["gens"], DEFAULT_DISCOUNT_RATE)
    assert 0 < lc < 2.0
    # 发电量翻倍，LCOE 应下降
    lc2 = lcoe(100000, 2000, [g * 2 for g in r["gens"]], DEFAULT_DISCOUNT_RATE)
    assert lc2 < lc


def test_compute_project_exposes_new_metrics_and_rate():
    r = compute_project(_p(discount_rate=0.08))
    assert r["discount_rate"] == pytest.approx(0.08)
    assert r["npv"] is not None
    assert r["dynamic_payback"] is not None
    assert r["lcoe"] is not None
    # 默认折现率
    assert compute_project(_p())["discount_rate"] == pytest.approx(DEFAULT_DISCOUNT_RATE)
