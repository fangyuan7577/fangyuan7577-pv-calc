# test_load_storage.py —— load_storage.py（负荷曲线 / 24h 光储能量流 / 年化 / 储能经济性）单元测试
#
# 覆盖目标（v4.1 三策略对比与季节口径的底座，此前零测试）：
#   - 负荷曲线：正弦摊平、归一化、整体缩放、单小时微调
#   - 分时电价：峰/平/谷覆盖顺序（谷覆盖峰，与实现一致）
#   - 24h 能量流守恒：自用 + 上网 + 充电 - 放电 与 PV/负荷的平衡关系
#   - 谷充峰放策略：谷时只充、峰时只放；余电优先策略不拿网电套利
#   - SOC 边界：不越上限、不放空到下限以下
#   - 年化与季节口径：×365 与按当月天数加权的一致性
#   - 储能经济性：循环次数、可用年限、静态回本
import math

import pytest

import load_storage
from load_storage import (
    DEFAULT_BATT_CYCLES, DEFAULT_BATT_COST_PER_KWH, DEFAULT_TOU,
    LOAD_PROFILES, STRATEGY_LABELS,
    annualize, battery_economics, blend_profile, compare_pv_vs_storage,
    compare_strategies, hourly_price_curve, normalize_load_profile,
    scale_profile, simulate_day, simulate_months, solar_daily_curve,
)

EPS = 1e-9


def _flat(v=0.0, n=24):
    return [v] * n


@pytest.fixture
def tou():
    return {
        "peak_price": 1.20, "flat_price": 0.70, "valley_price": 0.35,
        "feedin_price": 0.30,
        "peak_hours": [8, 9, 10, 11, 17, 18, 19, 20],
        "valley_hours": [0, 1, 2, 3, 4, 5, 23],
    }


@pytest.fixture
def params():
    return {"capacity": 100.0, "hours": 1100.0, "pr": 0.82,
            "d1": 2.0, "d2": 0.55, "price": 0.60,
            "investment": 3_000_000.0, "opex": 30_000.0, "years": 25}


# ---------------- 太阳能日曲线 ----------------
def test_solar_curve_daily_total_matches_formula():
    """日发电量 = 容量 × 等效小时 × PR / 365。"""
    out = solar_daily_curve(10.0, 1200.0, 0.8)
    assert sum(out) == pytest.approx(10.0 * 1200.0 * 0.8 / 365.0)


def test_solar_curve_zero_at_night():
    out = solar_daily_curve(10.0, 1200.0, 0.8)
    for h in (0, 1, 2, 3, 4, 5, 19, 20, 23):
        assert out[h] == pytest.approx(0.0)


def test_solar_curve_peak_at_noon():
    out = solar_daily_curve(10.0, 1200.0, 0.8)
    assert max(out) == pytest.approx(out[12])


def test_solar_curve_zero_inputs():
    assert solar_daily_curve(0.0, 1200.0, 0.8) == _flat()
    assert solar_daily_curve(10.0, 0.0, 0.8) == _flat()
    assert solar_daily_curve(-5.0, 1200.0, 0.8) == _flat()


# ---------------- 分时电价 ----------------
def test_price_curve_flat_is_default():
    price = hourly_price_curve(DEFAULT_TOU)
    assert price[6] == pytest.approx(DEFAULT_TOU["flat_price"])   # 6 点平段


def test_price_curve_peak_and_valley():
    price = hourly_price_curve(DEFAULT_TOU)
    assert price[9] == pytest.approx(DEFAULT_TOU["peak_price"])
    assert price[3] == pytest.approx(DEFAULT_TOU["valley_price"])


def test_price_curve_valley_overrides_peak():
    """实现里谷时段后写入，同一小时同时属于峰谷时以谷价为准（文档化该顺序）。"""
    tou = {"peak_price": 2.0, "flat_price": 1.0, "valley_price": 0.1,
           "peak_hours": [5], "valley_hours": [5]}
    assert hourly_price_curve(tou)[5] == pytest.approx(0.1)


def test_price_curve_ignores_out_of_range_hours():
    tou = {"peak_price": 2.0, "flat_price": 1.0, "valley_price": 0.1,
           "peak_hours": [-1, 24, 99], "valley_hours": []}
    price = hourly_price_curve(tou)
    assert len(price) == 24
    assert all(p == pytest.approx(1.0) for p in price)


# ---------------- 负荷归一化 / 缩放 / 微调 ----------------
def test_normalize_profile_sums_to_daily_kwh():
    out = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    assert sum(out) == pytest.approx(240.0)


def test_normalize_profile_zero_inputs():
    assert normalize_load_profile(_flat(0.0), 240.0) == _flat()
    assert normalize_load_profile([1.0] * 24, 0.0) == _flat()


def test_scale_profile_keeps_relative_shape():
    base = list(LOAD_PROFILES["户用晚高峰"])
    scaled = scale_profile(base, 1.5)
    for a, b in zip(base, scaled):
        assert b == pytest.approx(a * 1.5)


def test_scale_profile_negative_factor_clamps_to_zero():
    assert scale_profile([1.0, 2.0], -1.0) == [0.0, 0.0]


def test_blend_profile_changes_single_hour_only():
    base = list(LOAD_PROFILES["平准负荷"])
    out = blend_profile(base, 18, 1.5)
    assert out[18] == pytest.approx(base[18] * 1.5)
    for h in range(24):
        if h != 18:
            assert out[h] == pytest.approx(base[h])


def test_blend_profile_out_of_range_returns_copy():
    base = [1.0] * 24
    assert blend_profile(base, 99, 2.0) == base
    assert blend_profile(base, -1, 2.0) == base


def test_load_profiles_are_24_hours():
    for name, prof in LOAD_PROFILES.items():
        assert len(prof) == 24, name
        assert all(v >= 0 for v in prof), name


# ---------------- 24h 能量流：无储能基线 ----------------
def test_day_without_battery_energy_balance(tou):
    load = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    pv = solar_daily_curve(20.0, 1100.0, 0.8)
    day = simulate_day(load, pv, hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90,
                       False, tou)
    # 无储能：自用 + 上网 = 光伏总量；自用 + 购电 = 负荷总量
    assert day["self_use"] + day["export"] == pytest.approx(sum(pv))
    assert day["self_use"] + day["grid_import"] == pytest.approx(sum(load))


def test_day_without_battery_has_no_charge(tou):
    load = normalize_load_profile(list(LOAD_PROFILES["平准负荷"]), 100.0)
    pv = solar_daily_curve(10.0, 1100.0, 0.8)
    day = simulate_day(load, pv, hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90,
                       False, tou)
    assert day["charge"] == 0.0
    assert day["discharge"] == 0.0
    assert day["loss"] == 0.0


def test_day_cost_saving_and_arbitrage_relation(tou):
    load = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    pv = solar_daily_curve(20.0, 1100.0, 0.8)
    price = hourly_price_curve(tou)
    day = simulate_day(load, pv, price, 100.0, 50.0, 0.95, 0.95,
                       0.10, 0.90, True, tou)
    feedin = tou["feedin_price"]
    assert day["feedin_income"] == pytest.approx(day["export"] * feedin)
    assert day["saving"] == pytest.approx(day["cost_no_batt"] - day["cost_with"])
    assert day["arbitrage"] == pytest.approx(day["saving"] + day["feedin_income"])


def test_day_cost_no_batt_is_all_grid_purchase(tou):
    load = normalize_load_profile(list(LOAD_PROFILES["户用晚高峰"]), 120.0)
    pv = solar_daily_curve(5.0, 1100.0, 0.8)
    price = hourly_price_curve(tou)
    day = simulate_day(load, pv, price, 50.0, 25.0, 0.95, 0.95,
                       0.10, 0.90, True, tou)
    assert day["cost_no_batt"] == pytest.approx(
        sum(load[h] * price[h] for h in range(24)))


# ---------------- 谷充峰放策略 ----------------
def test_tou_strategy_charges_in_valley(tou):
    """谷时段且负荷低时应当用网电充电（charge > 0）。"""
    load = normalize_load_profile(list(LOAD_PROFILES["平准负荷"]), 60.0)
    price = hourly_price_curve(tou)
    day = simulate_day(load, _flat(), price, 100.0, 25.0, 0.95, 0.95,
                       0.10, 0.90, True, tou)
    assert day["charge"] > 0
    # 夜间谷时无光伏，充电必然来自电网
    assert sum(day["traj"]["batt_charge"][h] for h in tou["valley_hours"]) > 0


def test_tou_strategy_discharges_in_peak(tou):
    """峰时段有负荷缺口时应当放电。"""
    load = _flat(5.0)
    price = hourly_price_curve(tou)
    day = simulate_day(load, _flat(), price, 100.0, 25.0, 0.95, 0.95,
                       0.10, 0.90, True, tou)
    peak_discharge = sum(day["traj"]["batt_discharge"][h]
                         for h in tou["peak_hours"])
    assert peak_discharge > 0


def test_surplus_strategy_never_charges_from_grid(tou):
    """「余电优先」策略：无光伏时谷时段也不从电网充电（不套利）。"""
    load = normalize_load_profile(list(LOAD_PROFILES["平准负荷"]), 60.0)
    price = hourly_price_curve(tou)
    day = simulate_day(load, _flat(), price, 100.0, 25.0, 0.95, 0.95,
                       0.10, 0.90, True, tou, strategy="surplus")
    assert day["charge"] == pytest.approx(0.0)


def test_surplus_strategy_charges_from_pv_surplus(tou):
    load = _flat(1.0)
    pv = solar_daily_curve(50.0, 1600.0, 0.9)     # 大量余电
    price = hourly_price_curve(tou)
    # 从 SOC 下限起步，否则默认满电开局，没有充电空间
    day = simulate_day(load, pv, price, 100.0, 25.0, 0.95, 0.95,
                       0.10, 0.90, True, tou, strategy="surplus",
                       soc_init=0.10)
    assert day["charge"] > 0


# ---------------- SOC 边界 ----------------
def test_soc_never_exceeds_max(tou):
    load = normalize_load_profile(list(LOAD_PROFILES["平准负荷"]), 10.0)
    pv = solar_daily_curve(80.0, 1800.0, 0.9)
    day = simulate_day(load, pv, hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou)
    assert max(day["soc_curve"]) <= 0.90 + 1e-6


def test_soc_lower_bound_is_respected(tou):
    """SOC 下限不可被击穿（回归：曾按 usable_dc 直接放电，未扣放电损耗）。"""
    load = _flat(50.0)
    day = simulate_day(load, _flat(), hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou)
    assert min(day["soc_curve"]) >= 0.10 - 1e-6


@pytest.mark.parametrize("eff_d", [0.50, 0.80, 0.95, 1.00])
def test_soc_lower_bound_holds_across_efficiencies(tou, eff_d):
    """任意放电效率下 SOC 都不越过下限（效率越低越容易透支）。"""
    day = simulate_day(_flat(50.0), _flat(), hourly_price_curve(tou),
                       100.0, 50.0, 0.95, eff_d, 0.10, 0.90, True, tou)
    assert min(day["soc_curve"]) >= 0.10 - 1e-6


def test_discharge_energy_conserved_in_storage(tou):
    """放电消耗的存储能量 = 放出电量 / 放电效率，且不超出可用能量。"""
    eff_d = 0.90
    day = simulate_day(_flat(50.0), _flat(), hourly_price_curve(tou),
                       100.0, 50.0, 0.95, eff_d, 0.10, 0.90, True, tou)
    start_energy = 0.90 * 100.0
    end_energy = day["soc_curve"][-1] * 100.0
    charged_energy = day["charge"] * 0.95
    drawn = day["discharge"] / eff_d
    assert start_energy + charged_energy - drawn == pytest.approx(
        end_energy, abs=1e-6)


def test_soc_init_clamped_into_range(tou):
    load = _flat(1.0)
    day = simulate_day(load, _flat(), hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou,
                       soc_init=5.0)
    assert day["soc_curve"][0] <= 1.0
    assert day["soc_curve"][0] >= 0.10 - 1e-6


def test_disabled_battery_soc_all_zero(tou):
    load = _flat(1.0)
    day = simulate_day(load, _flat(), hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90, False, tou)
    assert all(s == 0.0 for s in day["soc_curve"])


def test_battery_off_when_capacity_or_power_zero(tou):
    load = _flat(1.0)
    for cap, pw in ((0.0, 50.0), (100.0, 0.0)):
        day = simulate_day(load, _flat(), hourly_price_curve(tou),
                           cap, pw, 0.95, 0.95, 0.10, 0.90, True, tou)
        assert day["charge"] == 0.0
        assert day["discharge"] == 0.0


def test_charge_respects_power_limit(tou):
    load = _flat(1.0)
    pv = solar_daily_curve(100.0, 1800.0, 0.9)
    day = simulate_day(load, pv, hourly_price_curve(tou),
                       200.0, 10.0, 1.0, 1.0, 0.0, 1.0, True, tou)
    assert max(day["traj"]["batt_charge"]) <= 10.0 + 1e-6


# ---------------- 能量守恒（含储能） ----------------
def test_day_energy_balance_with_battery(tou):
    """能量平衡：光伏 + 购电 + 放电 = 负荷 + 充电 + 上网。

    （注：不能写成「自用 + 上网 + 充电 = 光伏」——上网只计「未充入电池」的余电，
    而 charge 里还含谷时从电网充的电，两者口径不同，那样写会重复计。）
    """
    load = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    pv = solar_daily_curve(30.0, 1200.0, 0.85)
    day = simulate_day(load, pv, hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou)
    lhs = sum(pv) + day["grid_import"] + day["discharge"]
    rhs = sum(load) + day["charge"] + day["export"]
    assert lhs == pytest.approx(rhs, abs=1e-6)
    assert day["loss"] >= 0.0


def test_day_pv_split_between_self_use_and_export(tou):
    """无储能时：自用 + 上网 恰为光伏总量（充放电为 0 的干净口径）。"""
    load = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    pv = solar_daily_curve(30.0, 1200.0, 0.85)
    day = simulate_day(load, pv, hourly_price_curve(tou),
                       100.0, 50.0, 0.95, 0.95, 0.10, 0.90, False, tou)
    assert day["self_use"] + day["export"] == pytest.approx(sum(pv))


def test_traj_lengths_are_24(tou):
    load = _flat(1.0)
    day = simulate_day(load, solar_daily_curve(5.0, 1100.0, 0.8),
                       hourly_price_curve(tou), 50.0, 25.0, 0.95, 0.95,
                       0.10, 0.90, True, tou)
    for key in ("pv_self_use", "batt_charge", "batt_discharge",
                "grid_import", "export", "soc"):
        assert len(day["traj"][key]) == 24, key


# ---------------- 年化 ----------------
def test_annualize_multiplies_by_365(tou):
    load = _flat(1.0)
    day = simulate_day(load, solar_daily_curve(5.0, 1100.0, 0.8),
                       hourly_price_curve(tou), 50.0, 25.0, 0.95, 0.95,
                       0.10, 0.90, True, tou)
    yr = annualize(day)
    for k in ("self_use", "export", "grid_import", "charge", "discharge",
              "loss", "cost_no_batt", "cost_with", "feedin_income",
              "saving", "arbitrage"):
        assert yr[k] == pytest.approx(day[k] * 365.0), k


def test_annualize_keeps_curve_and_traj(tou):
    load = _flat(1.0)
    day = simulate_day(load, _flat(), hourly_price_curve(tou),
                       0.0, 0.0, 0.95, 0.95, 0.10, 0.90, False, tou)
    yr = annualize(day)
    assert len(yr["soc_curve"]) == 24
    assert set(yr["traj"]) >= {"pv", "load", "soc"}


# ---------------- 季节口径（simulate_months） ----------------
def _months(irradiance=800.0, temp=25.0, wind=0.0, n=12):
    return [{"month": m, "label": f"{m}月",
             "irradiance": [irradiance] * 24,
             "temp": [temp] * 24,
             "wind": [wind] * 24} for m in range(1, n + 1)]


def test_simulate_months_year_days(tou):
    out = simulate_months(_months(), 240.0,
                          list(LOAD_PROFILES["工商业双峰"]),
                          100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou,
                          100.0)
    assert out["year_days"] == pytest.approx(365.0)
    assert out["source"] == "months"


def test_simulate_months_detail_per_month(tou):
    out = simulate_months(_months(), 240.0,
                          list(LOAD_PROFILES["工商业双峰"]),
                          100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou,
                          100.0)
    assert len(out["months_detail"]) == 12
    days = [d["days"] for d in out["months_detail"]]
    assert sum(days) == 365
    assert days[0] == 31 and days[1] == 28


def test_simulate_months_clipping_loss_with_small_inverter(tou):
    """逆变器功率远小于组件容量时必须产生限发损失。"""
    out = simulate_months(_months(), 240.0,
                          list(LOAD_PROFILES["工商业双峰"]),
                          100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou,
                          100.0, inv_kw=1.0)
    assert out["clip_kwh"] > 0
    assert out["clipping_ratio"] > 0


def test_simulate_months_no_clipping_without_inverter(tou):
    out = simulate_months(_months(), 240.0,
                          list(LOAD_PROFILES["工商业双峰"]),
                          100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou,
                          100.0, inv_kw=0)
    assert out["clipping_ratio"] == pytest.approx(0.0)


def test_simulate_months_theoretical_exceeds_pv(tou):
    """理论发电量（温度前）应当大于等于实际直流发电量。"""
    out = simulate_months(_months(temp=40.0), 240.0,
                          list(LOAD_PROFILES["工商业双峰"]),
                          100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou,
                          100.0)
    assert out["theoretical_kwh"] >= out["pv_year_kwh"]


def test_simulate_months_empty_months(tou):
    out = simulate_months([], 240.0, list(LOAD_PROFILES["工商业双峰"]),
                          100.0, 50.0, 0.95, 0.95, 0.10, 0.90, True, tou,
                          100.0)
    assert out["year_days"] == 0
    assert out["export"] == 0.0
    assert out["months_detail"] == []


# ---------------- 储能经济性 ----------------
def test_battery_economics_basic():
    out = battery_economics(100.0, 36500.0, 10000.0)
    assert out["investment"] == pytest.approx(100.0 * DEFAULT_BATT_COST_PER_KWH)
    assert out["annual_cycles"] == pytest.approx(365.0)
    assert out["life_years"] == pytest.approx(DEFAULT_BATT_CYCLES / 365.0)
    assert out["payback_years"] == pytest.approx(out["investment"] / 10000.0)


def test_battery_economics_zero_capacity():
    out = battery_economics(0.0, 1000.0, 500.0)
    assert out["investment"] == 0.0
    assert out["annual_cycles"] == 0.0
    assert out["life_years"] is None
    assert out["payback_years"] is None


def test_battery_economics_no_income_means_no_payback():
    out = battery_economics(100.0, 1000.0, 0.0)
    assert out["payback_years"] is None


def test_battery_economics_custom_cost_and_cycles():
    out = battery_economics(50.0, 10000.0, 1000.0,
                            batt_cost_per_kwh=800.0, cycles=3000)
    assert out["investment"] == pytest.approx(40000.0)
    assert out["annual_cycles"] == pytest.approx(200.0)
    assert out["life_years"] == pytest.approx(15.0)


# ---------------- 纯光伏 vs 加储能 ----------------
def test_compare_pv_vs_storage_keys(params, tou):
    load = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    pv = solar_daily_curve(50.0, 1100.0, 0.82)
    out = compare_pv_vs_storage(params, load, pv, hourly_price_curve(tou), tou,
                                100.0, 50.0, 0.95, 0.95, 0.10, 0.90)
    for k in ("pv_income", "batt_income", "income_gain", "pv_irr_pct",
              "batt_irr_pct", "irr_gain_pt", "extra_investment",
              "extra_payback_years", "pv_export", "batt_export",
              "pv_self_use", "batt_self_use"):
        assert k in out


def test_compare_pv_vs_storage_extra_investment(params, tou):
    load = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    pv = solar_daily_curve(50.0, 1100.0, 0.82)
    out = compare_pv_vs_storage(params, load, pv, hourly_price_curve(tou), tou,
                                100.0, 50.0, 0.95, 0.95, 0.10, 0.90)
    assert out["extra_investment"] == pytest.approx(
        100.0 * DEFAULT_BATT_COST_PER_KWH)


def test_compare_pv_self_use_includes_discharge(params, tou):
    """带储能的自用口径要含「放电再自用」，否则两条路径看起来一样。"""
    load = normalize_load_profile(list(LOAD_PROFILES["工商业双峰"]), 240.0)
    pv = solar_daily_curve(50.0, 1100.0, 0.82)
    out = compare_pv_vs_storage(params, load, pv, hourly_price_curve(tou), tou,
                                100.0, 50.0, 0.95, 0.95, 0.10, 0.90)
    assert out["batt_self_use"] >= out["pv_self_use"]


# ---------------- 三策略对比 ----------------
def test_compare_strategies_returns_three_rows(params, tou):
    out = compare_strategies(params, _months(), 240.0,
                             list(LOAD_PROFILES["工商业双峰"]), tou,
                             100.0, 50.0, 0.95, 0.95, 0.10, 0.90,
                             capacity_kw=100.0)
    assert [r["key"] for r in out] == ["pv_only", "tou", "surplus"]
    for r in out:
        assert r["label"] == STRATEGY_LABELS[r["key"]]


def test_compare_strategies_investment_differs(params, tou):
    out = compare_strategies(params, _months(), 240.0,
                             list(LOAD_PROFILES["工商业双峰"]), tou,
                             100.0, 50.0, 0.95, 0.95, 0.10, 0.90,
                             capacity_kw=100.0)
    pv_only, tou_row, sur_row = out
    assert pv_only["invest"] == pytest.approx(params["investment"])
    assert tou_row["invest"] == pytest.approx(
        params["investment"] + 100.0 * DEFAULT_BATT_COST_PER_KWH)
    assert sur_row["invest"] == pytest.approx(tou_row["invest"])


def test_compare_strategies_pv_only_has_no_battery_cycles(params, tou):
    out = compare_strategies(params, _months(), 240.0,
                             list(LOAD_PROFILES["工商业双峰"]), tou,
                             100.0, 50.0, 0.95, 0.95, 0.10, 0.90,
                             capacity_kw=100.0)
    assert out[0]["charge"] == 0.0
    assert out[0]["cycles"] == 0.0


def test_compare_strategies_irr_none_without_generation(params, tou):
    """首年发电量为 0 时 IRR 无法计算，应返回 None 而不是抛异常。"""
    p = {**params, "hours": 0.0}
    out = compare_strategies(p, _months(), 240.0,
                             list(LOAD_PROFILES["平准负荷"]), tou,
                             100.0, 50.0, 0.95, 0.95, 0.10, 0.90,
                             capacity_kw=100.0)
    assert all(r["irr_pct"] is None for r in out)


# ---------------- 模块常量自洽性 ----------------
def test_default_tou_has_required_keys():
    for k in ("peak_price", "flat_price", "valley_price",
              "peak_hours", "valley_hours", "feedin_price"):
        assert k in DEFAULT_TOU


def test_strategy_labels_cover_three_keys():
    assert set(STRATEGY_LABELS) == {"pv_only", "tou", "surplus"}


def test_module_is_pure_calculation():
    """纯计算模块：源码不得引入 Qt。"""
    import io
    src = io.open(load_storage.__file__, encoding="utf-8").read()
    assert "PySide6" not in src


def test_solar_curve_uses_math_module():
    """曲线形状依赖正弦，确保 math 可用（防止重构删掉 import）。"""
    out = solar_daily_curve(1.0, 1000.0, 1.0)
    assert math.isclose(sum(out[:6]), 0.0, abs_tol=1e-12)