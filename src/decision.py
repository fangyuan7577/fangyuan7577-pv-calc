"""decision.py —— 投资决策辅助计算：绿证/碳收益、目标 IRR 反算。

设计原则（与 calculator.py 的关系）：
- 只复用 calculator 的既有原语（yearly_generation / yearly_net_income /
  compute_project / environmental_benefit），绝不重复实现核心财务公式；
- 所有反算都收敛在本模块，UI 层（main_window.py）只负责展示，不写财务公式，
  既满足「UI 层不出现计算片段」的纪律测试，也避免公式散落多处产生不一致。

本模块不修改 calculator.py 的任何既有逻辑。
"""
from __future__ import annotations

from typing import Optional

from calculator import (
    yearly_generation, yearly_net_income, compute_project,
    environmental_benefit,
)

# 绿证参考单价：元/张，1 张 = 1 MWh = 1000 kWh（用户可在界面调整）
DEFAULT_GREEN_CERT_PRICE_PER_MWH = 50.0


# ---------------- 绿证 / 碳收益 ----------------
def annual_green_cert_revenue(generation_kwh: float,
                              price_per_mwh: float) -> float:
    """单年绿证收益(元) = 发电量(kWh) / 1000 × 绿证单价(元/MWh)。

    例：首年发电 48,000 kWh、单价 50 元/张 → 48 张 → 2400 元。
    """
    try:
        g = float(generation_kwh)
        p = float(price_per_mwh)
    except (TypeError, ValueError):
        return 0.0
    if g <= 0 or p <= 0:
        return 0.0
    return g / 1000.0 * p


def green_cert_summary(first_year_gen: float, price_per_mwh: float,
                       include: bool) -> dict:
    """绿证/碳收益展示用的汇总：{revenue, co2_ton, enabled}。

    - revenue : 首年绿证收益(元)，include=False 时返回 0
    - co2_ton : 首年等效减排 CO₂(吨)，始终给出（减排量是客观量，不随开关变化）
    - enabled : 是否计入绿证收益
    """
    env = environmental_benefit(first_year_gen)
    revenue = (annual_green_cert_revenue(first_year_gen, price_per_mwh)
               if include else 0.0)
    return {
        "revenue": revenue,
        "co2_ton": env["co2_ton"],
        "enabled": bool(include),
    }


# ---------------- 目标 IRR 反算 ----------------
def _discounted_nets(p: dict, rate: float, peak_temp_c=None) -> list[float]:
    """各年净收益按目标折现率折现到现值（t 从 1 开始）。"""
    gens = yearly_generation(
        p["capacity"], p["hours"], p["pr"], p["d1"], p["d2"], p["years"],
        peak_temp_c=peak_temp_c)
    nets = yearly_net_income(gens, p["price"], p["opex"])
    return [net / (1.0 + rate) ** t for t, net in enumerate(nets, start=1)]


def max_investment_for_target_irr(p: dict, target_irr_pct: float,
                                  peak_temp_c=None) -> Optional[float]:
    """在目标 IRR 下，总投资的上限(元)。

    由 IRR 定义 NPV=0：-I + Σ net_t/(1+r)^t = 0
    ⇒ I_max = Σ net_t/(1+r)^t（净收益按目标收益率折现的现值）。
    即「投资不超过此值，IRR 才不低于目标」。无法计算返回 None。
    """
    try:
        r = float(target_irr_pct) / 100.0
    except (TypeError, ValueError):
        return None
    if r <= -1.0:          # 折现率无意义
        return None
    pv = sum(_discounted_nets(p, r, peak_temp_c))
    if pv <= 0:
        return None
    return pv


def min_price_for_target_irr(p: dict, target_irr_pct: float,
                             peak_temp_c=None) -> Optional[float]:
    """在目标 IRR 下，上网电价的下限(元/kWh)。

    net_t = gen_t·price − opex，代入 NPV=0 得：
        price_min = (I + opex·Σ 1/(1+r)^t) / (Σ gen_t/(1+r)^t)
    即「电价不低于此值，IRR 才不低于目标」。无法计算返回 None。
    """
    try:
        r = float(target_irr_pct) / 100.0
    except (TypeError, ValueError):
        return None
    if r <= -1.0:
        return None

    gens = yearly_generation(
        p["capacity"], p["hours"], p["pr"], p["d1"], p["d2"], p["years"],
        peak_temp_c=peak_temp_c)
    pv_gen = sum(g / (1.0 + r) ** t for t, g in enumerate(gens, start=1))
    if pv_gen <= 0:
        return None
    pv_annuity = sum(1.0 / (1.0 + r) ** t for t in range(1, len(gens) + 1))
    investment = float(p.get("investment", 0.0) or 0.0)
    opex = float(p.get("opex", 0.0) or 0.0)
    price_min = (investment + opex * pv_annuity) / pv_gen
    if price_min <= 0:
        return None
    return price_min


def target_irr_analysis(p: dict, target_irr_pct: float,
                        peak_temp_c=None) -> dict:
    """一次性给出目标 IRR 反算结果，供 UI 直接展示。

    返回：{max_investment, min_price, target_irr_pct,
           current_investment, current_price,
           invest_ok, price_ok}
    invest_ok : 当前投资 <= 上限（即当前 IRR 是否已达目标，从投资角度）
    price_ok  : 当前电价 >= 下限
    """
    max_inv = max_investment_for_target_irr(p, target_irr_pct, peak_temp_c)
    min_pr = min_price_for_target_irr(p, target_irr_pct, peak_temp_c)
    cur_inv = float(p.get("investment", 0.0) or 0.0)
    cur_pr = float(p.get("price", 0.0) or 0.0)
    return {
        "target_irr_pct": float(target_irr_pct),
        "max_investment": max_inv,
        "min_price": min_pr,
        "current_investment": cur_inv,
        "current_price": cur_pr,
        "invest_ok": (max_inv is not None and cur_inv <= max_inv),
        "price_ok": (min_pr is not None and cur_pr >= min_pr),
    }


def verify_target_irr(p: dict, target_irr_pct: float,
                      kind: str, peak_temp_c=None) -> Optional[float]:
    """校验用：把反算出的投资上限/电价下限代回，返回实际 IRR(%)。

    kind='investment' 时用上限替换总投资；kind='price' 时用下限替换电价。
    便于自测与「反算结果自洽」的单元验证。无法计算返回 None。
    """
    from calculator import calculate_irr
    try:
        r = float(target_irr_pct) / 100.0
    except (TypeError, ValueError):
        return None
    p2 = dict(p)
    if kind == "investment":
        v = max_investment_for_target_irr(p, target_irr_pct, peak_temp_c)
        if v is None:
            return None
        p2["investment"] = v
    elif kind == "price":
        v = min_price_for_target_irr(p, target_irr_pct, peak_temp_c)
        if v is None:
            return None
        p2["price"] = v
    else:
        return None
    gens = yearly_generation(
        p2["capacity"], p2["hours"], p2["pr"], p2["d1"], p2["d2"],
        p2["years"], peak_temp_c=peak_temp_c)
    nets = yearly_net_income(gens, p2["price"], p2["opex"])
    irr = calculate_irr(p2["investment"], nets)
    return None if irr is None else irr * 100.0
