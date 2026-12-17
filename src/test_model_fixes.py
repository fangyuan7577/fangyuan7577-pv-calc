# -*- coding: utf-8 -*-
"""test_model_fixes.py —— 计算模型严谨性修复的回归测试。

锁定以下已修复行为，防止回归：
  1) compute_project 从 params 读取 peak_temp_c（多入口温度口径一致）
  2) annualize_days 做 SOC 跨日结转（不虚高储能收益）
  3) simulate_months 施加 PR（且削峰前施加）
  4) 限发比例分母为削峰前电量（能量守恒）
  5) loss_waterfall 与实算对账（末值 == 实算年电量），PR 独立成项、不重复扣
  6) hourly_pv_dc 的温度损失不再被灰尘污染
"""
import pytest

import calculator
import load_storage
import solar_model


def _months(irradiance=800.0, temp=25.0, wind=0.0, n=12):
    return [{"month": m, "label": f"{m}月",
             "irradiance": [irradiance] * 24,
             "temp": [temp] * 24,
             "wind": [wind] * 24} for m in range(1, n + 1)]


def _base_params(**over):
    p = {"name": "t", "capacity": 50, "hours": 1200, "pr": 0.80,
         "d1": 2.0, "d2": 0.55, "price": 0.5, "opex": 2000,
         "investment": 100000, "years": 25}
    p.update(over)
    return p


@pytest.fixture
def tou():
    return dict(load_storage.DEFAULT_TOU)


# ---------------- 1) compute_project 读取 peak_temp_c ----------------
def test_compute_project_reads_peak_temp_from_params():
    base = calculator.compute_project(_base_params())
    hot = calculator.compute_project(_base_params(peak_temp_c=33.0))
    # 33℃ 触发温度折损，首年发电量应下降
    assert hot["first_gen"] < base["first_gen"]
    # 等价于显式传参
    explicit = calculator.compute_project(_base_params(), peak_temp_c=33.0)
    assert hot["first_gen"] == pytest.approx(explicit["first_gen"])
    assert hot["irr_pct"] == pytest.approx(explicit["irr_pct"])


def test_compute_project_no_temp_key_matches_legacy():
    # 无 peak_temp_c 时不应做温度折损（首年=50*1200*0.8=48000）
    r = calculator.compute_project(_base_params())
    assert r["first_gen"] == pytest.approx(48000.0)


def test_compute_project_explicit_arg_overrides_params():
    # params 里是 25℃（不折损），显式传 33℃ 应生效
    p = _base_params(peak_temp_c=25.0)
    r = calculator.compute_project(p, peak_temp_c=33.0)
    assert r["first_gen"] < 48000.0


# ---------------- 2) annualize_days SOC 跨日结转 ----------------
def test_annualize_days_year_days(tou):
    load = load_storage.normalize_load_profile(
        load_storage.LOAD_PROFILES["工商业双峰"], 2000.0)
    pv = load_storage.solar_daily_curve(50.0, 1460.0, 0.80)
    price = load_storage.hourly_price_curve(tou)
    out = load_storage.annualize_days(
        load, pv, price, 200.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou)
    assert out["year_days"] == pytest.approx(365.0)
    assert set(load_storage._ANNUAL_SUM_KEYS) <= set(out)


def test_annualize_days_not_higher_than_naive_daily(tou):
    """SOC 跨日结转的年套利收益不应高于「每天满电重来 ×365」的旧口径。"""
    load = load_storage.normalize_load_profile(
        load_storage.LOAD_PROFILES["工商业双峰"], 2000.0)
    pv = load_storage.solar_daily_curve(50.0, 1460.0, 0.80)
    price = load_storage.hourly_price_curve(tou)
    day = load_storage.simulate_day(
        load, pv, price, 200.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou)
    naive = load_storage.annualize(day)
    cont = load_storage.annualize_days(
        load, pv, price, 200.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou)
    assert cont["arbitrage"] <= naive["arbitrage"] + 1e-6


# ---------------- 3) simulate_months 施加 PR ----------------
def test_simulate_months_pr_scales_linearly(tou):
    common = dict(load_daily_kwh=1000.0,
                  load_profile=list(load_storage.LOAD_PROFILES["平准负荷"]),
                  batt_capacity_kwh=0.0, batt_power_kw=0.0,
                  eff_charge=0.95, eff_discharge=0.95,
                  soc_min=0.1, soc_max=0.9, enabled=False,
                  tou=tou, capacity_kw=5.0)
    no_pr = load_storage.simulate_months(_months(), pr=1.0, **common)
    pr80 = load_storage.simulate_months(_months(), pr=0.80, **common)
    assert pr80["pv_year_kwh"] < no_pr["pv_year_kwh"]
    assert pr80["pv_year_kwh"] == pytest.approx(no_pr["pv_year_kwh"] * 0.80)


# ---------------- 4) 限发比例分母为削峰前电量 ----------------
def test_clipping_ratio_uses_preclip_denominator(tou):
    day_irr = [0] * 6 + [200, 600, 900, 1000, 1000, 900, 600, 200] + [0] * 10
    months = [{"month": m, "label": f"{m}月", "irradiance": list(day_irr),
               "temp": [20.0] * 24, "wind": [0.0] * 24} for m in range(1, 13)]
    out = load_storage.simulate_months(
        months, 1000.0, list(load_storage.LOAD_PROFILES["平准负荷"]),
        0.0, 0.0, 0.95, 0.95, 0.1, 0.9, False, tou, 5.0, inv_kw=2.0)
    # 能量守恒：削峰前 = 削峰后 + 限发量
    assert out["pv_preclip_kwh"] == pytest.approx(
        out["pv_year_kwh"] + out["clip_kwh"], rel=1e-9)
    # 限发比例 = 限发量 / 削峰前
    assert out["clipping_ratio"] == pytest.approx(
        out["clip_kwh"] / out["pv_preclip_kwh"], rel=1e-9)


# ---------------- 5) loss_waterfall 对账与 PR 项 ----------------
def test_loss_waterfall_has_pr_step_and_zeroes_system_losses():
    out = solar_model.loss_waterfall(1000.0, losses={"pr": 0.2}, system_loss=True)
    keys = [s["key"] for s in out["steps"]]
    assert "pr" in keys
    pr_step = next(s for s in out["steps"] if s["key"] == "pr")
    assert pr_step["pct"] == pytest.approx(0.20)
    # system_loss=True 时线损/逆变器/失配/可用率被清零（避免与 PR 重复扣）
    for k in ("wiring", "inverter", "mismatch", "availability"):
        assert next(s for s in out["steps"] if s["key"] == k)["pct"] == 0.0


def test_loss_waterfall_reconciles_with_simulate_months(tou):
    """模拟主界面口径：瀑布图末值应精确等于光储实算年发电量。"""
    day_irr = [0] * 6 + [200, 600, 900, 1000, 1000, 900, 600, 200] + [0] * 10
    months = [{"month": m, "label": f"{m}月", "irradiance": list(day_irr),
               "temp": [28.0] * 24, "wind": [2.0] * 24} for m in range(1, 13)]
    pr, soiling = 0.80, 0.05
    yr = load_storage.simulate_months(
        months, 1000.0, list(load_storage.LOAD_PROFILES["平准负荷"]),
        0.0, 0.0, 0.95, 0.95, 0.1, 0.9, False, tou, 5.0, pr=pr,
        soiling=soiling, inv_kw=3.0)
    theory = yr["theoretical_kwh"]
    tf = max(0.0, 1.0 - yr["temp_loss_kwh"] / theory) if theory > 0 else 1.0
    wf = solar_model.loss_waterfall(
        theory, temp_factor=tf, clipping_ratio=yr["clipping_ratio"],
        losses={"pr": 1 - pr, "soiling": soiling}, system_loss=True)
    assert wf["final_kwh"] == pytest.approx(yr["pv_year_kwh"], rel=1e-6)


# ---------------- 6) 温度损失不被灰尘污染 ----------------
def test_temp_loss_independent_of_soiling():
    irr = [0, 0, 600, 800, 600, 0]
    clean = solar_model.hourly_pv_dc(5.0, irr, 30.0, soiling=0.0)
    dusty = solar_model.hourly_pv_dc(5.0, irr, 30.0, soiling=0.10)
    assert clean["temp_loss_kwh"] == pytest.approx(dusty["temp_loss_kwh"])
