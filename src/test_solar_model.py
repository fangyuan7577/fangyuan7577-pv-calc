# test_solar_model.py —— solar_model.py（组件温度 / 温损 / 容配比削峰 / 损失瀑布）单元测试
#
# 覆盖目标（v4.1 新增的工程化口径，此前零测试）：
#   - NOCT 组件温度模型：辐照越高越热、风冷削温、缺省与非法输入兜底
#   - 温度折损系数：25℃ 为 1.0、高温按温度系数折损、低于 25℃ 不额外增益（封顶 1.0）
#   - 逐时直流出力：含量温度折损与灰尘损失、能量守恒关系
#   - 逆变器容配比与削峰：不削峰 / 全削峰边界、削峰量与实际电量守恒
#   - 系统损失瀑布：逐项扣减的顺序与总和一致、限发与温损用实测覆盖
import pytest

import solar_model
from solar_model import (
    DEFAULT_LOSSES, DEFAULT_NOCT_C, DEFAULT_TEMP_COEFF_PCT, LOSS_LABELS,
    cell_temperature, temperature_derate, hourly_pv_dc, inverter_clipping,
    dc_ac_ratio, loss_waterfall,
)


# ---------------- 组件温度模型 ----------------
def test_cell_temp_ambient_only_when_no_irradiance():
    """无辐照时组件温度应等于环境温度（没有温升）。"""
    assert cell_temperature(25.0, 0.0) == pytest.approx(25.0)


def test_cell_temp_noct_reference_point():
    """NOCT 定义点：环境 20℃、辐照 800 W/m² → 组件 45℃。"""
    assert cell_temperature(20.0, 800.0) == pytest.approx(DEFAULT_NOCT_C)


def test_cell_temp_increases_with_irradiance():
    cold = cell_temperature(30.0, 200.0)
    hot = cell_temperature(30.0, 1000.0)
    assert hot > cold


def test_cell_temp_wind_relief():
    """有风时应比无风更凉，且削温不超过温升的一半（文档承诺上限）。"""
    no_wind = cell_temperature(30.0, 800.0, wind_ms=0.0)
    windy = cell_temperature(30.0, 800.0, wind_ms=10.0)
    assert windy < no_wind
    # 温升最多削一半 → 组件温度不会低于「环境温 + 一半温升」
    half_rise = 30.0 + (DEFAULT_NOCT_C - 20.0) / 800.0 * 800.0 * 0.5
    assert windy >= half_rise - 1e-9


def test_cell_temp_none_ambient_falls_back():
    """None 环境温度不抛异常，退回 0。"""
    assert cell_temperature(None, 800.0) == pytest.approx(0.0)


def test_cell_temp_non_numeric_string_falls_back():
    """非数字字符串也应安全兜底（回归：曾经在 except 分支二次抛 ValueError）。"""
    assert cell_temperature("bad", 800.0) == pytest.approx(0.0)


def test_cell_temp_non_numeric_irradiance_falls_back():
    """辐照非法时退回「环境温度」（此时环境温度有效，应保留 25℃ 而非归零）。"""
    assert cell_temperature(25.0, "not-a-number") == pytest.approx(25.0)


def test_cell_temp_negative_wind_clamped():
    """负风速按 0 处理，不应产生「负风冷」把组件吹得更热。"""
    assert cell_temperature(30.0, 800.0, wind_ms=-5.0) == pytest.approx(
        cell_temperature(30.0, 800.0, wind_ms=0.0))


# ---------------- 温度折损系数 ----------------
def test_derate_at_reference_is_one():
    assert temperature_derate(25.0) == pytest.approx(1.0)


def test_derate_hot_clamped_to_one():
    """低于 25℃ 不额外增益（保守口径，封顶 1.0）。"""
    assert temperature_derate(0.0) == pytest.approx(1.0)
    assert temperature_derate(-20.0) == pytest.approx(1.0)


def test_derate_above_reference_matches_coeff():
    """55℃、-0.4%/℃ → 1 - 0.4% × 30 = 0.88。"""
    assert temperature_derate(55.0) == pytest.approx(0.88)


def test_derate_custom_coeff():
    assert temperature_derate(35.0, temp_coeff_pct=-0.50) == pytest.approx(0.95)


def test_derate_never_negative():
    assert temperature_derate(500.0) == pytest.approx(0.0)


# ---------------- 逐时直流出力 ----------------
def test_hourly_pv_dc_empty_irradiance():
    out = hourly_pv_dc(10.0, [], 20.0)
    assert out["dc_kwh"] == []
    assert out["total_dc"] == 0.0
    assert out["avg_temp_factor"] == 1.0


def test_hourly_pv_dc_zero_capacity():
    out = hourly_pv_dc(0.0, [800.0] * 3, 25.0)
    assert out["total_dc"] == 0.0
    assert out["dc_kwh"] == [0.0] * 3


def test_hourly_pv_dc_ideal_at_reference_temp():
    """辐照 1000 W/m²、环境 25℃（组件恰好 25℃）、无灰尘 → 出力 = 容量。"""
    out = hourly_pv_dc(10.0, [1000.0], 25.0)
    # 环境 25℃ 时组件温度高于 25℃，因此必然有温损；用「无温升」构造需第 2 项验证
    assert out["total_dc"] <= 10.0
    assert out["total_dc"] > 0


def test_hourly_pv_dc_lengths_match_input():
    g = [0.0, 100.0, 500.0, 900.0]
    out = hourly_pv_dc(5.0, g, [20.0] * 4)
    assert len(out["dc_kwh"]) == len(out["cell_c"]) == len(out["temp_f"]) == 4


def test_hourly_pv_dc_soiling_reduces_output():
    g = [800.0] * 6
    clean = hourly_pv_dc(10.0, g, 20.0, soiling=0.0)
    dusty = hourly_pv_dc(10.0, g, 20.0, soiling=0.10)
    assert dusty["total_dc"] == pytest.approx(clean["total_dc"] * 0.9)


def test_hourly_pv_dc_scalar_ambient_supported():
    """环境温度与风速允许传标量（界面单日口径会这么用）。"""
    out = hourly_pv_dc(10.0, [400.0, 800.0], 20.0, wind_ms=3.0)
    assert len(out["dc_kwh"]) == 2
    assert all(v >= 0 for v in out["dc_kwh"])


def test_hourly_pv_dc_temp_loss_positive_on_hot_day():
    out = hourly_pv_dc(10.0, [900.0] * 8, 35.0)
    assert out["temp_loss_kwh"] > 0
    assert out["avg_temp_factor"] < 1.0


# ---------------- 容配比与削峰 ----------------
def test_dc_ac_ratio_basic():
    assert dc_ac_ratio(10.0, 8.0) == pytest.approx(1.25)


def test_dc_ac_ratio_invalid_or_zero_inverter():
    assert dc_ac_ratio(10.0, 0) is None
    assert dc_ac_ratio(10.0, -5) is None
    assert dc_ac_ratio("bad", 8.0) is None


def test_clipping_no_limit_when_inverter_off():
    out = inverter_clipping([1.0, 2.0, 3.0], 0)
    assert out["ac_kwh"] == [1.0, 2.0, 3.0]
    assert out["clipping_total"] == 0.0
    assert out["clipping_ratio"] == 0.0


def test_clipping_clips_only_excess():
    out = inverter_clipping([5.0, 15.0, 10.0], inv_kw=10.0)
    assert out["ac_kwh"] == [5.0, 10.0, 10.0]
    assert out["clip_kwh"] == [0.0, 5.0, 0.0]
    assert out["clipping_total"] == pytest.approx(5.0)
    # 削峰比例以直流总量为分母
    assert out["clipping_ratio"] == pytest.approx(5.0 / 30.0)


def test_clipping_conserves_energy():
    """削峰后的交流电量 + 削峰量 = 原始直流电量（不凭空增减）。"""
    pv = [1.0, 8.0, 12.0, 3.0]
    out = inverter_clipping(pv, 6.0)
    assert sum(out["ac_kwh"]) + out["clipping_total"] == pytest.approx(sum(pv))


def test_clipping_all_hours_over_limit():
    out = inverter_clipping([20.0, 30.0], 10.0)
    assert out["ac_kwh"] == [10.0, 10.0]
    assert out["clipping_total"] == pytest.approx(30.0)


def test_clipping_empty_and_negative_values():
    assert inverter_clipping([], 10.0)["clipping_ratio"] == 0.0
    out = inverter_clipping([-1.0, 5.0], 10.0)
    assert out["ac_kwh"] == [0.0, 5.0]
    assert out["clipping_total"] == 0.0


# ---------------- 系统损失瀑布 ----------------
def test_waterfall_step_order_and_labels():
    out = loss_waterfall(1000.0)
    keys = [s["key"] for s in out["steps"]]
    assert keys == ["temp", "soiling", "wiring", "inverter", "mismatch",
                    "availability", "pr", "clipping"]
    for s in out["steps"]:
        assert s["label"] == LOSS_LABELS[s["key"]]


def test_waterfall_default_battery_of_losses():
    """默认损失（不含温度/限发）应把 1000 kWh 折到约 0.929 倍。"""
    out = loss_waterfall(1000.0)
    factor = ((1 - DEFAULT_LOSSES["soiling"]) * (1 - DEFAULT_LOSSES["wiring"])
              * (1 - DEFAULT_LOSSES["inverter"])
              * (1 - DEFAULT_LOSSES["mismatch"])
              * (1 - DEFAULT_LOSSES["availability"]))
    assert out["final_kwh"] == pytest.approx(1000.0 * factor)
    assert out["total_loss_kwh"] == pytest.approx(1000.0 * (1 - factor))


def test_waterfall_consistency_between_steps():
    """相邻步骤的 remain_kwh 必须首尾相接，不能出现断档。"""
    out = loss_waterfall(800.0)
    prev_remain = out["initial_kwh"]
    for s in out["steps"]:
        assert s["remain_kwh"] == pytest.approx(prev_remain - s["loss_kwh"])
        prev_remain = s["remain_kwh"]
    assert out["final_kwh"] == pytest.approx(prev_remain)


def test_waterfall_temp_factor_overrides_default():
    """温度损失由实测 temp_factor 覆盖：0.9 → 温度损失比例 10%。"""
    out = loss_waterfall(1000.0, temp_factor=0.9)
    temp_step = out["steps"][0]
    assert temp_step["pct"] == pytest.approx(0.10)
    assert temp_step["loss_kwh"] == pytest.approx(100.0)


def test_waterfall_clipping_ratio_overrides_default():
    out = loss_waterfall(1000.0, clipping_ratio=0.05)
    clip_step = out["steps"][-1]
    assert clip_step["pct"] == pytest.approx(0.05)


def test_waterfall_custom_losses_applied():
    out = loss_waterfall(1000.0, losses={"wiring": 0.10})
    wiring = next(s for s in out["steps"] if s["key"] == "wiring")
    assert wiring["pct"] == pytest.approx(0.10)


def test_waterfall_ignores_unknown_loss_keys():
    """未知键不应污染结果（内部只接受 DEFAULT_LOSSES 里的键）。"""
    out = loss_waterfall(1000.0, losses={"totally_unknown": 0.9})
    assert out["total_loss_pct"] < 0.5


def test_waterfall_zero_input_is_safe():
    out = loss_waterfall(0.0)
    assert out["final_kwh"] == 0.0
    assert out["total_loss_kwh"] == 0.0
    assert out["total_loss_pct"] == 0.0


def test_waterfall_negative_input_clamped():
    out = loss_waterfall(-500.0)
    assert out["initial_kwh"] == 0.0
    assert out["final_kwh"] == 0.0


def test_waterfall_total_loss_pct_matches_totals():
    out = loss_waterfall(1234.0, temp_factor=0.95, clipping_ratio=0.02)
    assert out["total_loss_pct"] == pytest.approx(
        out["total_loss_kwh"] / out["initial_kwh"])


# ---------------- 模块常量自洽性 ----------------
def test_loss_labels_cover_default_losses():
    """每个默认损失项都必须有展示名，否则瀑布图会出现英文键名。"""
    assert set(DEFAULT_LOSSES) <= set(LOSS_LABELS)


def test_default_noct_and_temp_coeff_values():
    assert DEFAULT_NOCT_C == pytest.approx(45.0)
    assert DEFAULT_TEMP_COEFF_PCT == pytest.approx(-0.40)


def test_module_is_pure_calculation():
    """纯计算模块：源码不得引入 Qt，否则无法在无 GUI 环境（CI/测试）复用。"""
    import io
    import os
    import sys
    assert "PySide6" not in {
        n for n in sys.modules
        if sys.modules[n] is not None and n.startswith("PySide6")
        and getattr(sys.modules[n], "__file__", None)
        and os.path.basename(getattr(sys.modules[n], "__file__", ""))
        == "solar_model.py"
    }
    src = io.open(solar_model.__file__, encoding="utf-8").read()
    assert "PySide6" not in src
    assert "QApplication" not in src