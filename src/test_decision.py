# test_decision.py —— decision.py（绿证收益 / 目标 IRR 反算 / 自洽校验）单元测试
#
# 覆盖目标（v4.0 起新增的投资决策辅助，此前零测试）：
#   - 绿证收益：单价换算口径、开关行为、非法输入兜底
#   - 目标 IRR 反算：投资上限与电价下限的解析式正确性
#   - 自洽性（核心）：把反算结果代回，实际 IRR 必须等于目标 IRR
#   - 边界：目标收益率非法、无解、NPV<=0
import pytest

import decision
from decision import (
    DEFAULT_GREEN_CERT_PRICE_PER_MWH,
    annual_green_cert_revenue, green_cert_summary,
    max_investment_for_target_irr, min_price_for_target_irr,
    target_irr_analysis, verify_target_irr,
)


@pytest.fixture
def params():
    """现实量级的 100 kW 工商业项目。"""
    return {"name": "测试", "capacity": 100.0, "hours": 1100.0, "pr": 0.82,
            "d1": 2.0, "d2": 0.55, "price": 0.60,
            "investment": 350_000.0, "opex": 4_000.0, "years": 25}


# ---------------- 绿证收益 ----------------
def test_green_cert_revenue_basic():
    """48000 kWh、50 元/张 → 48 张 → 2400 元（文档示例）。"""
    assert annual_green_cert_revenue(48000.0, 50.0) == pytest.approx(2400.0)


def test_green_cert_revenue_one_mwh_is_one_price():
    assert annual_green_cert_revenue(1000.0, 50.0) == pytest.approx(50.0)


def test_green_cert_revenue_zero_or_negative_inputs():
    assert annual_green_cert_revenue(0.0, 50.0) == 0.0
    assert annual_green_cert_revenue(-100.0, 50.0) == 0.0
    assert annual_green_cert_revenue(48000.0, 0.0) == 0.0
    assert annual_green_cert_revenue(48000.0, -5.0) == 0.0


def test_green_cert_revenue_invalid_types():
    assert annual_green_cert_revenue("bad", 50.0) == 0.0
    assert annual_green_cert_revenue(None, 50.0) == 0.0


def test_green_cert_summary_enabled():
    out = green_cert_summary(48000.0, 50.0, include=True)
    assert out["enabled"] is True
    assert out["revenue"] == pytest.approx(2400.0)
    assert out["co2_ton"] > 0


def test_green_cert_summary_disabled_zeroes_revenue_only():
    out = green_cert_summary(48000.0, 50.0, include=False)
    assert out["enabled"] is False
    assert out["revenue"] == 0.0
    # 减排量是客观量，不随开关变化
    assert out["co2_ton"] > 0


def test_green_cert_summary_co2_independent_of_price():
    a = green_cert_summary(48000.0, 50.0, True)
    b = green_cert_summary(48000.0, 200.0, True)
    assert a["co2_ton"] == pytest.approx(b["co2_ton"])
    assert b["revenue"] > a["revenue"]


def test_green_cert_summary_zero_generation():
    out = green_cert_summary(0.0, 50.0, True)
    assert out["revenue"] == 0.0
    assert out["co2_ton"] == 0.0


# ---------------- 投资上限反算 ----------------
def test_max_investment_is_positive(params):
    v = max_investment_for_target_irr(params, 8.0)
    assert v is not None and v > 0


def test_max_investment_decreases_with_higher_target(params):
    """目标收益率越高，允许的最高投资越低。"""
    low = max_investment_for_target_irr(params, 5.0)
    high = max_investment_for_target_irr(params, 15.0)
    assert low > high


def test_max_investment_invalid_target(params):
    assert max_investment_for_target_irr(params, "bad") is None
    assert max_investment_for_target_irr(params, -100.0) is None


def test_max_investment_none_when_no_discounted_income(params):
    """净收益为负时，现值之和 <= 0，无法反算投资上限。"""
    p = {**params, "price": 0.0, "opex": 100_000.0}
    assert max_investment_for_target_irr(p, 8.0) is None


# ---------------- 电价下限反算 ----------------
def test_min_price_is_positive(params):
    v = min_price_for_target_irr(params, 8.0)
    assert v is not None and v > 0


def test_min_price_increases_with_higher_target(params):
    low = min_price_for_target_irr(params, 5.0)
    high = min_price_for_target_irr(params, 15.0)
    assert high > low


def test_min_price_invalid_target(params):
    assert min_price_for_target_irr(params, "bad") is None
    assert min_price_for_target_irr(params, -100.0) is None


def test_min_price_raises_on_zero_hours(params):
    """hours=0 时 calculator 的入参校验主动抛 ValueError。

    注意：decision 的 docstring 写的是「无法计算返回 None」，但这里实际是抛异常，
    属于文档与行为的轻微不一致（UI 层会先做行内校验，所以线上不暴露）。
    decision.py 不在 AGENTS.md 允许改动的文件清单内，此处按实际行为断言。
    """
    p = {**params, "hours": 0.0}
    with pytest.raises(ValueError):
        min_price_for_target_irr(p, 8.0)


def test_min_price_raises_on_zero_capacity(params):
    p = {**params, "capacity": 0.0}
    with pytest.raises(ValueError):
        min_price_for_target_irr(p, 8.0)


# ---------------- 自洽性（最关键的验证） ----------------
def test_verify_target_irr_via_investment(params):
    """把「投资上限」代回，实际 IRR 必须恰好等于目标 IRR。"""
    v = verify_target_irr(params, 8.0, "investment")
    assert v is not None
    assert v == pytest.approx(8.0, abs=1e-6)


def test_verify_target_irr_via_price(params):
    """把「电价下限」代回，实际 IRR 必须恰好等于目标 IRR。"""
    v = verify_target_irr(params, 8.0, "price")
    assert v is not None
    assert v == pytest.approx(8.0, abs=1e-6)


@pytest.mark.parametrize("target", [4.0, 6.0, 8.0, 10.0, 12.0])
def test_verify_target_irr_across_targets(params, target):
    assert verify_target_irr(params, target, "investment") == pytest.approx(
        target, abs=1e-5)
    assert verify_target_irr(params, target, "price") == pytest.approx(
        target, abs=1e-5)


def test_verify_target_irr_invalid_kind(params):
    assert verify_target_irr(params, 8.0, "unknown") is None


def test_verify_target_irr_invalid_target(params):
    assert verify_target_irr(params, "bad", "investment") is None


def test_verify_target_irr_no_solution(params):
    p = {**params, "price": 0.0, "opex": 100_000.0}
    assert verify_target_irr(p, 8.0, "investment") is None


# ---------------- 汇总分析 ----------------
def test_target_irr_analysis_keys(params):
    out = target_irr_analysis(params, 8.0)
    for k in ("target_irr_pct", "max_investment", "min_price",
              "current_investment", "current_price", "invest_ok", "price_ok"):
        assert k in out


def test_target_irr_analysis_echoes_current_values(params):
    out = target_irr_analysis(params, 8.0)
    assert out["current_investment"] == pytest.approx(params["investment"])
    assert out["current_price"] == pytest.approx(params["price"])
    assert out["target_irr_pct"] == pytest.approx(8.0)


def test_target_irr_analysis_ok_flags_are_consistent(params):
    """invest_ok 等价于「当前投资 <= 上限」，price_ok 等价于「当前电价 >= 下限」。"""
    for target in (4.0, 8.0, 20.0):
        out = target_irr_analysis(params, target)
        assert out["invest_ok"] == (
            out["max_investment"] is not None
            and out["current_investment"] <= out["max_investment"])
        assert out["price_ok"] == (
            out["min_price"] is not None
            and out["current_price"] >= out["min_price"])


def test_target_irr_analysis_ok_flags_agree_with_each_other(params):
    """投资够低与电价够高应给出相同结论（同一 IRR 的两种表述）。"""
    for target in (5.0, 8.0, 10.0, 14.0):
        out = target_irr_analysis(params, target)
        assert out["invest_ok"] == out["price_ok"]


def test_target_irr_analysis_low_target_is_ok(params):
    out = target_irr_analysis(params, 1.0)
    assert out["invest_ok"] is True
    assert out["price_ok"] is True


def test_target_irr_analysis_high_target_fails(params):
    out = target_irr_analysis(params, 80.0)
    assert out["invest_ok"] is False
    assert out["price_ok"] is False


def test_target_irr_analysis_no_solution_flags_false(params):
    p = {**params, "price": 0.0, "opex": 100_000.0}
    out = target_irr_analysis(p, 8.0)
    assert out["max_investment"] is None
    assert out["invest_ok"] is False


# ---------------- 常量与依赖 ----------------
def test_default_green_cert_price():
    assert DEFAULT_GREEN_CERT_PRICE_PER_MWH == pytest.approx(50.0)


def test_peak_temp_c_is_forwarded(params):
    """peak_temp_c 透传给 calculator：带上限温时应降低发电量与反算投资上限。"""
    plain = max_investment_for_target_irr(params, 8.0)
    hot = max_investment_for_target_irr(params, 8.0, peak_temp_c=60.0)
    assert hot is not None and plain is not None
    assert hot < plain


def test_module_reuses_calculator_primitives():
    """decision 只做反算，不得自带一套发电/净收益公式。"""
    import io
    src = io.open(decision.__file__, encoding="utf-8").read()
    assert "from calculator import" in src
    assert "PySide6" not in src