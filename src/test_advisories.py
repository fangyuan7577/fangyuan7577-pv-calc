# -*- coding: utf-8 -*-
"""test_advisories.py —— 光储页「口径提示」与预设矩阵的回归测试（离屏）。

覆盖：
  - _collect_advisories：峰谷价差过小 / 电池容量偏大 / 等效小时越界 / 容配比极端
  - preset_store.DEFAULT_PRESETS 的「地区×行业」矩阵基本结构
"""
import pytest
from PySide6.QtWidgets import QApplication

import preset_store
from main_window import MainWindow


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path):
    return MainWindow(db_path=tmp_path / "adv.db")


# ---------------- 预设矩阵 ----------------
def test_default_presets_matrix_structure():
    """默认预设应为多地区/多行业矩阵，且每项字段完整。"""
    assert len(preset_store.DEFAULT_PRESETS) >= 4
    names = [d["name"] for d in preset_store.DEFAULT_PRESETS]
    assert len(names) == len(set(names)), "预设名应唯一"
    # 至少覆盖户用与工商业两类
    assert any("户用" in n for n in names)
    assert any("工商业" in n for n in names)
    for d in preset_store.DEFAULT_PRESETS:
        assert set(d["params"]) == set(preset_store.PRESET_KEYS), d["name"]


def test_resource_zones_ordered_and_sane():
    zones = preset_store.RESOURCE_ZONES
    assert len(zones) >= 4
    for z in zones:
        assert z["hours_lo"] < z["hours_hi"]
    # 一类(hours 最高) 应 >= 四类
    assert zones[0]["hours_lo"] >= zones[-1]["hours_lo"]


# ---------------- 地区联动 ----------------
def test_province_profile_known():
    info = preset_store.province_profile("江苏省")
    assert info is not None
    assert 1100 <= info["hours"] <= 1300
    assert info["price"] == pytest.approx(0.3910)  # 江苏省燃煤基准价（2026-12）
    assert "资源区" in info["zone_name"]


def test_province_profile_unknown_returns_none():
    assert preset_store.province_profile("火星省") is None
    assert preset_store.province_profile("") is None


def test_every_profile_hours_within_zone_bounds():
    """每个省的推荐小时应落在其资源区区间内（数据自洽）。"""
    for prov in preset_store.PROVINCE_PROFILE:
        info = preset_store.province_profile(prov)
        zi = preset_store.PROVINCE_PROFILE[prov][0]
        z = preset_store.RESOURCE_ZONES[zi]
        assert z["hours_lo"] <= info["hours"] <= z["hours_hi"], prov


def test_on_apply_region_fills_hours_and_price(win):
    win.region_combo.setCurrentText("江苏省")
    win.on_apply_region()
    assert win.hours.value() == pytest.approx(1200)
    assert win.price.value() == pytest.approx(0.3910)   # 江苏省燃煤基准价


def test_on_apply_region_unknown_does_not_crash(win):
    win.region_combo.setCurrentText("（选择省份）")
    win.on_apply_region()   # 不应抛异常



# ---------------- 口径提示 ----------------
def test_advisory_peak_valley_too_small(win):
    p = win.ls_panel
    p.chk_batt.setChecked(True)
    p.sp_batt_cap.setValue(100)
    p.sp_daily.setValue(5000)
    p.sp_peak.setValue(0.70)
    p.sp_valley.setValue(0.60)   # 价差 0.10 < 0.2
    adv = p._collect_advisories()
    assert any("峰谷价差" in a for a in adv)


def test_advisory_battery_oversized(win):
    p = win.ls_panel
    p.chk_batt.setChecked(True)
    p.sp_daily.setValue(1000)
    p.sp_batt_cap.setValue(4000)  # > 3×daily
    adv = p._collect_advisories()
    assert any("偏大" in a for a in adv)


def test_advisory_hours_out_of_range(win):
    win.hours.setValue(2600)   # 超出 900–1800
    adv = win.ls_panel._collect_advisories()
    assert any("等效满发小时" in a for a in adv)


def test_advisory_dcac_extreme(win):
    p = win.ls_panel
    win.capacity.setValue(1000)
    p.sp_inv_kw.setValue(200)   # ratio = 5.0 > 2.0
    adv = p._collect_advisories()
    assert any("容配比" in a for a in adv)


def test_advisory_none_for_reasonable_inputs(win):
    p = win.ls_panel
    p.chk_batt.setChecked(False)
    win.capacity.setValue(100)
    win.hours.setValue(1200)
    p.sp_inv_kw.setValue(0)
    assert p._collect_advisories() == []
