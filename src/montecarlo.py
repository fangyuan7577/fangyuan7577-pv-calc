"""montecarlo.py —— 蒙特卡洛收益风控沙盘的随机抽样与统计。

设计原则：
- 只复用 calculator 的既有原语（compute_project），绝不另写财务公式；
- 每个样本随机扰动电价/等效小时/总投资/运维成本，越界或非法参数直接跳过并计数；
- 结果给出去重后的 IRR 列表 + 分位数/达标概率/亏损概率/不达标概率统计。

随机分布与可复现性：
- 默认三角分布（triangular），以「基准值为峰值、±幅度为上下限」；
  也可选均匀分布（uniform）。两者采样值都限定在 [base×(1-幅度), base×(1+幅度)]
  区间内，不做额外统计截断（仅对电价/小时/投资/运维做保正下限保护）。
- 随机种子由调用方传入；界面默认给固定种子，保证同样参数多次运行结果一致（可复现）。
  传 None 时才用系统熵（不可复现）。

归因（敏感性排序）：
- 除分布统计外，额外做「单因素扫描」：对每个因素分别取 ±幅度端点、其余保持基准，
  计算 IRR 变化范围，按影响大小排序，供龙卷风图展示谁对 IRR 波动影响最大。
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

# 参与扰动的因素：参数字典键 -> 展示名
FACTORS = [
    ("price", "电价"),
    ("hours", "等效小时"),
    ("investment", "总投资"),
    ("opex", "运维成本"),
]

# 保正下限（避免抽到 0 或负数导致非法参数）
_LO_CLAMP = {"price": 0.0001, "hours": 1.0, "investment": 1.0, "opex": 0.0}

# 界面默认随机种子（固定即可复现；用户可在界面改）
DEFAULT_SEED = 42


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
    采样值天然被限制在区间内，不做额外统计截断，仅用 lo_clamp 做保正下限。

    特例：base 本身 <= 0（如总投资填 0）时直接返回 base，不走 lo_clamp。
    否则 0 会被抬高到 lo_clamp（如 1.0 元），算出天文数字 IRR 而不是按「无解」跳过。
    """
    if base <= 0:
        return base
    if pct <= 0:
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


def _irr_pct_for(params: dict, override: dict | None = None) -> Optional[float]:
    """在 params 基础上覆盖若干字段后计算 IRR(%)；无解返回 None。"""
    p = dict(params)
    if override:
        p.update(override)
    try:
        r = compute_project(p)
        v = r.get("irr_pct")
        return None if v is None else float(v)
    except Exception:
        return None


def sensitivity_ranking(params: dict, price_pct: float, hours_pct: float,
                        invest_pct: float, opex_pct: float) -> dict:
    """单因素敏感度排序（龙卷风图数据，确定性、与随机种子无关）。

    做法：对每个因素取「基准×(1-幅度)」与「基准×(1+幅度)」两个端点（其余保持基准），
    分别算 IRR，得到该因素单独变化时的 IRR 区间；按 |高-低| 幅度降序排序。

    返回：
        base_irr : 基准 IRR(%)
        rows     : [{factor, label, low, base, high, swing}]，按 swing 降序
    """
    base_irr = _irr_pct_for(params)
    if base_irr is None:
        return {"base_irr": None, "rows": []}
    pcts = {"price": price_pct, "hours": hours_pct,
            "investment": invest_pct, "opex": opex_pct}
    rows = []
    for key, label in FACTORS:
        base_val = float(params.get(key, 0.0) or 0.0)
        pct = float(pcts.get(key, 0.0) or 0.0)
        if base_val <= 0 or pct <= 0:
            # 无波动或该因素无意义：区间退化为基准
            v_low = v_high = base_irr
        else:
            frac = pct / 100.0
            lo_val = max(_LO_CLAMP.get(key, 0.0), base_val * (1.0 - frac))
            hi_val = base_val * (1.0 + frac)
            v_low = _irr_pct_for(params, {key: lo_val})
            v_high = _irr_pct_for(params, {key: hi_val})
            v_low = base_irr if v_low is None else v_low
            v_high = base_irr if v_high is None else v_high
        rows.append({
            "factor": key,
            "label": label,
            "low": v_low,
            "base": base_irr,
            "high": v_high,
            "swing": abs(v_high - v_low),
        })
    rows.sort(key=lambda r: r["swing"], reverse=True)
    return {"base_irr": base_irr, "rows": rows}


def run_simulation(params: dict, price_pct: float, hours_pct: float,
                   invest_pct: float, opex_pct: float, n: int,
                   threshold_irr_pct: float, dist: str = "triangular",
                   seed: int | None = DEFAULT_SEED,
                   progress_cb=None, cancel_cb=None,
                   corr_irradiance_temp: float = 0.0) -> dict:
    """执行 n 次蒙特卡洛模拟，返回统计结果字典。

    params: 主界面当前参数字典（含 capacity/hours/pr/d1/d2/price/investment/opex/years）。
    seed: 随机种子；默认固定值，可复现。None 表示用系统熵（不可复现）。
    progress_cb: 可选回调 (done, total)，用于界面进度显示。
    cancel_cb: 可选回调 () -> bool，返回 True 时提前结束并标记 cancelled。
    corr_irradiance_temp: 辐照与温度负相关强度 0~1（0=独立抽样）。
        高辐照年按比例扣减等效小时，体现“越晒越热、温度损失吃掉部分增益”。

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
        seed          : 实际使用的随机种子
        cancelled     : 是否被中途取消
        sensitivity   : 单因素敏感度排序（龙卷风数据）
    """
    if dist not in DISTRIBUTIONS:
        dist = "triangular"
    rng = random.Random(seed)
    n = int(max(1, n))

    # 辐照-温度负相关强度：抽到高辐照年时，等效小时按比例扣减（越晒越热，
    # 温度损失吃掉一部分发电增益）。0 表示完全独立抽样。
    corr = max(0.0, min(1.0, float(corr_irradiance_temp)))

    irr_list: list[float] = []
    skipped = 0
    cancelled = False
    for i in range(n):
        if cancel_cb is not None:
            try:
                if cancel_cb():
                    cancelled = True
                    break
            except Exception:
                pass
        try:
            price = _sample(rng, float(params["price"]), price_pct, dist,
                            lo_clamp=_LO_CLAMP["price"])
            hours = _sample(rng, float(params["hours"]), hours_pct, dist,
                            lo_clamp=_LO_CLAMP["hours"])
            investment = _sample(rng, float(params["investment"]), invest_pct,
                                 dist, lo_clamp=_LO_CLAMP["investment"])
            opex = _sample(rng, float(params["opex"]), opex_pct, dist,
                           lo_clamp=_LO_CLAMP["opex"])
            # 负相关修正：辐照偏离基准越多，温度损失越重
            if corr > 0 and hours_pct > 0:
                base_hours = float(params["hours"]) or 0.0
                if base_hours > 0:
                    dev = (hours - base_hours) / base_hours      # -幅度..+幅度
                    if dev > 0:
                        # 高辐照年按 corr × 0.4 的比例抵消其增益（经验系数）
                        hours *= (1.0 - corr * 0.4 * dev)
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

    # 归因：单因素敏感度排序（确定性，不受随机种子影响）
    sensitivity = sensitivity_ranking(params, price_pct, hours_pct,
                                      invest_pct, opex_pct)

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
        "seed": seed,
        "cancelled": cancelled,
        "n_done": len(irr_list) + skipped,
        "sensitivity": sensitivity,
        "corr_irradiance_temp": corr,
    }
