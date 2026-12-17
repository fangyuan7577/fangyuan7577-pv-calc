# -*- coding: utf-8 -*-
"""test_load_curve.py —— 光储页负荷曲线输入解析（纯逻辑，离屏可测）。

覆盖：
  - 96 点（15 分钟）自动聚合为 24 小时（每 4 点求和）
  - 24 点直接采用
  - 无自定义输入时回落到模板
"""
import pytest
from PySide6.QtWidgets import QApplication

from main_window import MainWindow


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(app, tmp_path):
    win = MainWindow(db_path=tmp_path / "lc.db")
    return win.ls_panel


def test_96_points_aggregated_to_24(panel):
    panel.edit_load.setText(",".join(["1.5"] * 96))
    load, daily = panel._get_load_curve()
    assert len(load) == 24
    assert all(v == pytest.approx(6.0) for v in load)   # 4×1.5
    assert daily == pytest.approx(144.0)


def test_24_points_used_directly(panel):
    vals = [float(i) for i in range(1, 25)]
    panel.edit_load.setText(",".join(str(v) for v in vals))
    load, daily = panel._get_load_curve()
    assert len(load) == 24
    assert load == pytest.approx(vals)
    assert daily == pytest.approx(sum(vals))


def test_empty_falls_back_to_profile(panel):
    panel.edit_load.setText("")
    load, daily = panel._get_load_curve()
    assert len(load) == 24
    assert daily == pytest.approx(panel.sp_daily.value())
    assert sum(load) == pytest.approx(daily, rel=1e-6)
