"""montecarlo.py —— 蒙特卡洛收益风控沙盘的随机抽样与统计。

设计原则：
- 只复用 calculator 的既有原语（compute_project），绝不另写财务公式；
- 每个样本随机扰动电价/等效小时/总投资/运维成本，越界或非法参数直接跳过并计数；
- 结果给出去重后的 IRR 列表 + 分位数/达标概率/亏损概率/不达标概率统计。

随机分布：默认三角分布（triangular），以「基准值为峰值、±幅度为上下限」，
也可选择均匀分布（uniform）。两者都用固定随机种子可复现。
"""
from __future__ import annotations

import random
from typing import Optional

from calculator import compute_project

# 分布选项：内部键 -> 中文名
DISTRIBUTIONS = {
    "triangular": "三角分布",
    "uniform": "均匀分布",
}


def _percentile(sorted_vals: list, pct: float) -> Optional[float]:
    """线性插值分位数（P0~P100）。空列表返回 None。"""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = k - lo
    return float(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac)


def _sample(rng: random.Random, base: float, pct: float, dist: str,
            lo_clamp: float | None = None) -> float:
    """按幅度百分比对基准值抽样。

    - pct <= 0 或无波动：直接返回基准值；
    - triangular：峰值=base，下限=base*(1-pct/100)，上限=base*(1+pct/100)；
    - uniform：在上下限之间均匀取值。
    """
    if pct <= 0 or base <= 0:
        v = base
    else:
        frac = pct / 100.0
        low = base * (1.0 - frac)
        high = base * (1.0 + frac)
        if dist == "uniform":
            v = rng.uniform(low, high)
        else:  # triangular
            v = rng.triangular(low, high, base)
    if lo_clamp is not None and v < lo_clamp:
        v = lo_clamp
    return v


def run_simulation(params: dict, price_pct: float, hours_pct: float,
                   invest_pct: float, opex_pct: float, n: int,
                   threshold_irr_pct: float, dist: str = "triangular",
                   seed: int | None = None,
                   progress_cb=None) -> dict:
    """执行 n 次蒙特卡洛模拟，返回统计结果字典。

    params: 主界面当前参数字典（含 capacity/hours/pr/d1/d2/price/investment/opex/years）。
    progress_cb: 可选回调 (done, total)，用于界面进度显示。

    返回：
        irr_pcts      : 有效样本 IRR(%) 列表
        n_requested   : 请求次数
        n_valid       : 有效样本数
        n_skipped     : 跳过（无解/异常/非法）数
        p10/p50/p90   : 分位 IRR(%)
        prob_reach    : 达标概率（IRR >= 阈值）
        prob_loss     : 亏损概率（IRR < 0）
        prob_fail     : 不达标概率（IRR < 阈值）
        mean          : 平均 IRR
        threshold     : 阈值
        dist          : 分布键
    """
    if dist not in DISTRIBUTIONS:
        dist = "triangular"
    rng = random.Random(seed)
    n = int(max(1, n))

    irr_list: list[float] = []
    skipped = 0
    for i in range(n):
        try:
            price = _sample(rng, float(params["price"]), price_pct, dist,
                            lo_clamp=0.0001)
            hours = _sample(rng, float(params["hours"]), hours_pct, dist,
                            lo_clamp=1.0)
            investment = _sample(rng, float(params["investment"]), invest_pct,
                                 dist, lo_clamp=1.0)
            opex = _sample(rng, float(params["opex"]), opex_pct, dist,
                           lo_clamp=0.0)
            p = dict(params)
            p["price"] = price
            p["hours"] = hours
            p["investment"] = investment
            p["opex"] = opex
            r = compute_project(p)
            irr_pct = r.get("irr_pct")
            if irr_pct is None:
                skipped += 1
                continue
            irr_list.append(float(irr_pct))
        except Exception:
            # 任何计算异常都算跳过，绝不中断整体模拟
            skipped += 1
        if progress_cb is not None and (i % 25 == 0 or i == n - 1):
            try:
                progress_cb(i + 1, n)
            except Exception:
                pass

    irr_sorted = sorted(irr_list)
    n_valid = len(irr_sorted)
    thr = float(threshold_irr_pct)
    if n_valid:
        prob_reach = sum(1 for v in irr_sorted if v >= thr) / n_valid
        prob_loss = sum(1 for v in irr_sorted if v < 0) / n_valid
        prob_fail = sum(1 for v in irr_sorted if v < thr) / n_valid
        mean = sum(irr_sorted) / n_valid
    else:
        prob_reach = prob_loss = prob_fail = 0.0
        mean = None

    return {
        "irr_pcts": irr_list,
        "n_requested": n,
        "n_valid": n_valid,
        "n_skipped": skipped,
        "p10": _percentile(irr_sorted, 10),
        "p50": _percentile(irr_sorted, 50),
        "p90": _percentile(irr_sorted, 90),
        "prob_reach": prob_reach,
        "prob_loss": prob_loss,
        "prob_fail": prob_fail,
        "mean": mean,
        "threshold": thr,
        "dist": dist,
    }
