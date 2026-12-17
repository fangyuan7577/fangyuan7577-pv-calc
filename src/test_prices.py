# -*- coding: utf-8 -*-
"""test_prices.py —— 电价数据层（pricing_data.json v2 结构）测试。

覆盖：
  - 31 省级行政区全覆盖、城市继承省级价
  - 河北冀北/冀南、内蒙蒙东/蒙西 按城市拆价
  - 西藏留空、陕西待核 标记
  - 结构化字段（coal_benchmark/user_price/renewable_mech）存在
"""
import pytest

import prices


def test_all_31_provinces_present():
    names = prices.province_names()
    assert len(names) == 31
    for p in ("北京市", "广东省", "西藏自治区", "新疆维吾尔自治区"):
        assert p in names


def test_structured_fields_present():
    data = prices._load()
    for prov, e in data.items():
        for key in ("coal_benchmark", "user_price", "renewable_mech",
                    "source", "needs_review", "note", "cities"):
            assert key in e, f"{prov} 缺少字段 {key}"
        assert isinstance(e["cities"], list) and e["cities"], prov


def test_guangdong_price_and_cities():
    assert prices.get_price("广东省") == pytest.approx(0.4530)
    assert "广州市" in prices.city_names("广东省")
    # 城市继承省级价
    assert prices.get_price("广东省", "广州市") == pytest.approx(0.4530)


def test_hebei_split_jibei_jinan():
    # 冀北：唐山/秦皇岛/承德/张家口 = 0.372；其余 = 0.3644
    assert prices.get_price("河北省", "唐山市") == pytest.approx(0.372)
    assert prices.get_price("河北省", "张家口市") == pytest.approx(0.372)
    assert prices.get_price("河北省", "石家庄市") == pytest.approx(0.3644)
    # 省级无单一价
    assert prices.province_price("河北省") is None


def test_neimeng_split_mengdong_mengxi():
    assert prices.get_price("内蒙古自治区", "赤峰市") == pytest.approx(0.3035)
    assert prices.get_price("内蒙古自治区", "通辽市") == pytest.approx(0.3035)
    assert prices.get_price("内蒙古自治区", "呼和浩特市") == pytest.approx(0.2829)


def test_tibet_blank():
    assert prices.get_price("西藏自治区") is None
    assert prices.province_meta("西藏自治区")["needs_review"] is True


def test_shaanxi_marked_review():
    assert prices.get_price("陕西省") == pytest.approx(0.3545)
    meta = prices.province_meta("陕西省")
    assert meta["needs_review"] is True
    assert "待核" in meta["note"]


def test_unknown_province_returns_none():
    assert prices.get_price("火星省") is None
    assert prices.city_names("火星省") == []
    assert prices.province_meta("火星省") is None


def test_all_prices_in_reasonable_range():
    """所有非空省级基准价应落在合理区间（0.2–0.5 元/kWh）。"""
    for prov in prices.province_names():
        v = prices.province_price(prov)
        if v is not None:
            assert 0.2 <= v <= 0.5, f"{prov}={v}"
