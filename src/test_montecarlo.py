# test_montecarlo.py —— montecarlo.py（随机抽样 / 分位统计 / 概率 / 敏感性排序）单元测试
#
# 覆盖目标（v4.0 起新增的风控沙盘，此前零测试）：
#   - _percentile 线性插值分位数：单值、边界 P0/P100、空列表
#   - _sample 抽样：区间约束、三角/均匀分布差异、保正下限
#   - run_simulation：可复现性（同种子同结果）、样本计数自洽、概率统计口径、
#     进度/取消回调、非法样本跳过、负相关抽样
#   - sensitivity_ranking：确定性（与种子无关）、swing 降序、基准 IRR
import random

import pytest

import montecarlo
from montecarlo import (
    DEFAULT_SEED, DISTRIBUTIONS, FACTORS, _LO_CLAMP, _percentile, _sample,
    run_simulation, sensitivity_ranking,
)


@pytest.fixture
def params():
    """现实量级的 100 kW 工商业项目：3.5 元/W 装机、IRR ≈ 13%。

    注意：investment 若给成 3,000,000（30 元/W），IRR 会变成 -11%，
    分位数与达概率断言全部失真，测不到真实统计口径。
    """
    return {"name": "测试", "capacity": 100.0, "hours": 1100.0, "pr": 0.82,
            "d1": 2.0, "d2": 0.55, "price": 0.60,
            "investment": 350_000.0, "opex": 4_000.0, "years": 25}


# ---------------- 分位数 ----------------
def test_percentile_empty_returns_none():
    assert _percentile([], 50) is None


def test_percentile_single_value():
    assert _percentile([7.5], 0) == pytest.approx(7.5)
    assert _percentile([7.5], 100) == pytest.approx(7.5)


def test_percentile_p0_and_p100_are_extremes():
    vals = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert _percentile(vals, 0) == pytest.approx(1.0)
    assert _percentile(vals, 100) == pytest.approx(5.0)


def test_percentile_median_linear_interpolation():
    # 4 个值的中位数落在第 1、2 个之间（线性插值）
    assert _percentile([1.0, 2.0, 3.0, 4.0], 50) == pytest.approx(2.5)


def test_percentile_known_position():
    vals = list(range(11))          # 0..10
    assert _percentile(vals, 10) == pytest.approx(1.0)
    assert _percentile(vals, 90) == pytest.approx(9.0)


# ---------------- 抽样 ----------------
def test_sample_zero_pct_returns_base():
    rng = random.Random(1)
    assert _sample(rng, 5.0, 0.0, "triangular") == pytest.approx(5.0)


def test_sample_zero_base_returns_base():
    rng = random.Random(1)
    assert _sample(rng, 0.0, 10.0, "uniform") == pytest.approx(0.0)


def test_sample_uniform_within_bounds():
    rng = random.Random(7)
    for _ in range(200):
        v = _sample(rng, 100.0, 10.0, "uniform")
        assert 90.0 - 1e-9 <= v <= 110.0 + 1e-9


def test_sample_triangular_within_bounds():
    rng = random.Random(7)
    for _ in range(200):
        v = _sample(rng, 100.0, 10.0, "triangular")
        assert 90.0 - 1e-9 <= v <= 110.0 + 1e-9


def test_sample_triangular_peaks_at_base():
    """三角分布以基准值为峰值：靠近基准的样本应明显多于靠近边界的。"""
    rng = random.Random(11)
    vals = [_sample(rng, 100.0, 10.0, "triangular") for _ in range(4000)]
    near_center = sum(1 for v in vals if 97.0 <= v <= 103.0)
    near_edge = sum(1 for v in vals if v <= 92.0 or v >= 108.0)
    assert near_center > near_edge


def test_sample_lo_clamp_applied():
    rng = random.Random(3)
    for _ in range(100):
        v = _sample(rng, 1.0, 95.0, "uniform", lo_clamp=0.5)
        assert v >= 0.5 - 1e-12


def test_sample_lo_clamp_ignored_when_not_needed():
    rng = random.Random(3)
    assert _sample(rng, 100.0, 1.0, "uniform", lo_clamp=0.5) > 0.5


# ---------------- 模拟：结构与计数 ----------------
def test_run_simulation_structure(params):
    res = run_simulation(params, 10, 10, 10, 10, n=50, threshold_irr_pct=8.0)
    for k in ("irr_pcts", "n_requested", "n_valid", "n_skipped", "p10",
              "p50", "p90", "prob_reach", "prob_loss", "prob_fail", "mean",
              "threshold", "dist", "seed", "cancelled", "n_done",
              "sensitivity", "corr_irradiance_temp"):
        assert k in res


def test_run_simulation_counts_add_up(params):
    res = run_simulation(params, 10, 10, 10, 10, n=60, threshold_irr_pct=8.0)
    assert res["n_requested"] == 60
    assert res["n_valid"] + res["n_skipped"] == res["n_done"]
    assert len(res["irr_pcts"]) == res["n_valid"]


def test_run_simulation_zero_pct_matches_deterministic(params):
    """所有幅度为 0 时，每次抽样都等于基准，结果应完全一致。"""
    from calculator import compute_project
    base = compute_project(params)["irr_pct"]
    res = run_simulation(params, 0, 0, 0, 0, n=10, threshold_irr_pct=8.0)
    assert res["n_valid"] == 10
    assert res["n_skipped"] == 0
    assert all(v == pytest.approx(base) for v in res["irr_pcts"])


# ---------------- 可复现性 ----------------
def test_run_simulation_same_seed_is_reproducible(params):
    a = run_simulation(params, 10, 10, 10, 10, n=80, threshold_irr_pct=8.0,
                       seed=123)
    b = run_simulation(params, 10, 10, 10, 10, n=80, threshold_irr_pct=8.0,
                       seed=123)
    assert a["irr_pcts"] == b["irr_pcts"]
    assert a["p50"] == b["p50"]
    assert a["prob_reach"] == b["prob_reach"]


def test_run_simulation_different_seed_differs(params):
    a = run_simulation(params, 10, 10, 10, 10, n=80, threshold_irr_pct=8.0,
                       seed=1)
    b = run_simulation(params, 10, 10, 10, 10, n=80, threshold_irr_pct=8.0,
                       seed=2)
    assert a["irr_pcts"] != b["irr_pcts"]


def test_run_simulation_seed_reported(params):
    res = run_simulation(params, 10, 10, 10, 10, n=5, threshold_irr_pct=8.0,
                         seed=999)
    assert res["seed"] == 999


def test_run_simulation_default_seed(params):
    a = run_simulation(params, 5, 5, 5, 5, n=20, threshold_irr_pct=8.0)
    b = run_simulation(params, 5, 5, 5, 5, n=20, threshold_irr_pct=8.0)
    assert a["seed"] == DEFAULT_SEED
    assert a["irr_pcts"] == b["irr_pcts"]


# ---------------- 统计口径 ----------------
def test_probabilities_sum_to_one(params):
    res = run_simulation(params, 10, 10, 10, 10, n=200, threshold_irr_pct=8.0)
    assert res["prob_reach"] + res["prob_fail"] == pytest.approx(1.0)
    assert res["prob_loss"] <= res["prob_fail"] + 1e-12


def test_percentiles_ordered(params):
    res = run_simulation(params, 10, 10, 10, 10, n=200, threshold_irr_pct=8.0)
    assert res["p10"] <= res["p50"] <= res["p90"]


def test_mean_matches_samples(params):
    res = run_simulation(params, 10, 10, 10, 10, n=100, threshold_irr_pct=8.0)
    assert res["mean"] == pytest.approx(sum(res["irr_pcts"]) / len(res["irr_pcts"]))


def test_high_threshold_reduces_reach_probability(params):
    """阈值越高，达标概率越低（用能真正区分的中高阈值区间）。"""
    mid = run_simulation(params, 10, 10, 10, 10, n=150, threshold_irr_pct=12.0)
    high = run_simulation(params, 10, 10, 10, 10, n=150, threshold_irr_pct=30.0)
    assert mid["prob_reach"] > high["prob_reach"]
    assert high["prob_reach"] == pytest.approx(0.0)


def test_threshold_echoed(params):
    res = run_simulation(params, 5, 5, 5, 5, n=10, threshold_irr_pct=7.5)
    assert res["threshold"] == pytest.approx(7.5)


# ---------------- 无效样本跳过 ----------------
def test_zero_investment_samples_are_skipped_not_inflated(params):
    """零投资时不应被 lo_clamp 抬高成 1 元算出天文数字 IRR（回归）。"""
    p = {**params, "investment": 0.0}
    res = run_simulation(p, 0, 0, 0, 0, n=5, threshold_irr_pct=8.0)
    assert res["n_valid"] == 0
    assert res["n_skipped"] == 5


def test_run_simulation_skip_count_when_irr_missing(params):
    """IRR 无解时计入 skipped，且概率统计不除以零。"""
    p = {**params, "investment": 0.0}
    res = run_simulation(p, 0, 0, 0, 0, n=5, threshold_irr_pct=8.0)
    assert res["n_valid"] + res["n_skipped"] == res["n_done"]
    if res["n_valid"] == 0:
        assert res["prob_reach"] == 0.0
        assert res["mean"] is None
        assert res["p50"] is None


def test_run_simulation_invalid_dist_falls_back(params):
    res = run_simulation(params, 5, 5, 5, 5, n=10, threshold_irr_pct=8.0,
                         dist="nonexistent")
    assert res["dist"] == "triangular"
    assert res["dist"] in DISTRIBUTIONS


def test_run_simulation_uniform_dist_accepted(params):
    res = run_simulation(params, 5, 5, 5, 5, n=10, threshold_irr_pct=8.0,
                         dist="uniform")
    assert res["dist"] == "uniform"


def test_run_simulation_n_clamped_to_min_one(params):
    res = run_simulation(params, 0, 0, 0, 0, n=0, threshold_irr_pct=8.0)
    assert res["n_requested"] == 1


# ---------------- 回调 ----------------
def test_progress_callback_called(params):
    calls = []
    run_simulation(params, 5, 5, 5, 5, n=50, threshold_irr_pct=8.0,
                   progress_cb=lambda done, total: calls.append((done, total)))
    assert calls
    assert calls[-1][0] <= 50
    assert all(total == 50 for _, total in calls)


def test_cancel_callback_stops_early(params):
    res = run_simulation(params, 5, 5, 5, 5, n=200, threshold_irr_pct=8.0,
                         cancel_cb=lambda: True)
    assert res["cancelled"] is True
    assert res["n_valid"] == 0


def test_cancel_callback_exception_is_ignored(params):
    """回调自身抛异常不能打断整体模拟。"""
    def boom():
        raise RuntimeError("cancel cb broken")

    res = run_simulation(params, 5, 5, 5, 5, n=10, threshold_irr_pct=8.0,
                         cancel_cb=boom)
    assert res["cancelled"] is False
    assert res["n_valid"] + res["n_skipped"] > 0


# ---------------- 辐照-温度负相关 ----------------
def test_corr_zero_means_independent(params):
    res = run_simulation(params, 5, 5, 5, 5, n=20, threshold_irr_pct=8.0,
                         corr_irradiance_temp=0.0)
    assert res["corr_irradiance_temp"] == pytest.approx(0.0)


def test_corr_clamped_to_unit_range(params):
    high = run_simulation(params, 5, 5, 5, 5, n=10, threshold_irr_pct=8.0,
                          corr_irradiance_temp=9.0)
    low = run_simulation(params, 5, 5, 5, 5, n=10, threshold_irr_pct=8.0,
                         corr_irradiance_temp=-3.0)
    assert high["corr_irradiance_temp"] == pytest.approx(1.0)
    assert low["corr_irradiance_temp"] == pytest.approx(0.0)


def test_corr_lowers_mean_irr(params):
    """负相关修正会扣减高辐照年的增益，平均 IRR 应不高于独立抽样。"""
    base = run_simulation(params, 20, 20, 5, 5, n=300, threshold_irr_pct=8.0,
                          seed=5, corr_irradiance_temp=0.0)
    corr = run_simulation(params, 20, 20, 5, 5, n=300, threshold_irr_pct=8.0,
                          seed=5, corr_irradiance_temp=1.0)
    assert corr["mean"] <= base["mean"] + 1e-9


# ---------------- 敏感性排序 ----------------
def test_sensitivity_has_all_factors(params):
    out = sensitivity_ranking(params, 10, 10, 10, 10)
    assert len(out["rows"]) == len(FACTORS)
    assert {r["factor"] for r in out["rows"]} == {k for k, _ in FACTORS}


def test_sensitivity_sorted_by_swing_desc(params):
    out = sensitivity_ranking(params, 10, 10, 10, 10)
    swings = [r["swing"] for r in out["rows"]]
    assert swings == sorted(swings, reverse=True)


def test_sensitivity_base_irr_matches_direct(params):
    from calculator import compute_project
    base = compute_project(params)["irr_pct"]
    out = sensitivity_ranking(params, 10, 10, 10, 10)
    assert out["base_irr"] == pytest.approx(base)


def test_sensitivity_rows_contain_low_base_high(params):
    out = sensitivity_ranking(params, 10, 10, 10, 10)
    for r in out["rows"]:
        assert r["base"] == pytest.approx(out["base_irr"])
        assert r["swing"] == pytest.approx(abs(r["high"] - r["low"]))


def test_sensitivity_is_deterministic(params):
    """敏感度排序是确定性的，与随机种子无关。"""
    a = sensitivity_ranking(params, 10, 10, 10, 10)
    b = sensitivity_ranking(params, 10, 10, 10, 10)
    assert [(r["factor"], r["swing"]) for r in a["rows"]] == \
           [(r["factor"], r["swing"]) for r in b["rows"]]


def test_sensitivity_zero_pct_all_equal(params):
    out = sensitivity_ranking(params, 0, 0, 0, 0)
    assert all(r["swing"] == pytest.approx(0.0) for r in out["rows"])


def test_sensitivity_none_when_base_uncomputable(params):
    p = {**params, "investment": 0.0}
    out = sensitivity_ranking(p, 10, 10, 10, 10)
    if out["base_irr"] is None:
        assert out["rows"] == []


def test_sensitivity_price_matters_most(params):
    """对典型项目，电价与等效小时的 IRR 影响应大于运维成本。"""
    out = sensitivity_ranking(params, 10, 10, 50, 10)
    by_factor = {r["factor"]: r["swing"] for r in out["rows"]}
    assert by_factor["price"] > by_factor["opex"]
    assert by_factor["hours"] > by_factor["opex"]


def test_sensitivity_negative_value_uses_base(params):
    """某因素基准值 <= 0 时区间退化为基准，避免除零/无意义波动。"""
    p = {**params, "opex": 0.0}
    out = sensitivity_ranking(p, 10, 10, 10, 10)
    opex_row = next(r for r in out["rows"] if r["factor"] == "opex")
    assert opex_row["swing"] == pytest.approx(0.0)


# ---------------- 常量自洽性 ----------------
def test_distributions_keys():
    assert set(DISTRIBUTIONS) == {"triangular", "uniform"}


def test_lo_clamp_covers_all_factors():
    assert {k for k, _ in FACTORS} <= set(_LO_CLAMP)


def test_module_is_pure_calculation():
    import io
    src = io.open(montecarlo.__file__, encoding="utf-8").read()
    assert "PySide6" not in src and "QThread" not in src