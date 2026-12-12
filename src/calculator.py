
from typing import Optional
import numpy_financial as npf


def first_year_generation(capacity_kw: float, eq_hours: float, pr: float) -> float:
    """首年发电量(kWh) = 容量(kW) × 等效满发小时(h) × PR(0~1)"""
    if capacity_kw <= 0:
        raise ValueError("装机容量必须 > 0")
    if eq_hours <= 0:
        raise ValueError("等效满发小时必须 > 0")
    if not (0 < pr <= 1):
        raise ValueError("PR 必须在 (0, 1] 区间，传 0.8 不是 80")
    return capacity_kw * eq_hours * pr


def yearly_generation(capacity_kw, eq_hours, pr,
                      first_year_loss_pct, later_loss_pct, years,
                      peak_temp_c=None) -> list[float]:
    """
    逐年发电量。
    第1年 = 首年发电量
    第N年 = 首年 × (1-δ1) × (1-δ2)^(N-2)，N>=2
    衰减率单位：百分数，2 表示 2%

    温度折损（可选）：peak_temp_c 为当地日均最高温(℃)。
    - 当 peak_temp_c > 25℃ 时，每升高 1℃，发电效率按 0.4% 折损（35℃ -> 折损 4%）。
    - peak_temp_c 为 None 时不折损（保持旧行为，向后兼容原有单元测试）。
    折损系数统一作用在“首年发电量”基线上，等效于整体发电量按比例下调。
    """
    if years < 1:
        raise ValueError("测算年限必须 >= 1")
    first = first_year_generation(capacity_kw, eq_hours, pr)
    # 温度折损系数：>25℃ 每升 1℃ 折损 0.4%
    if peak_temp_c is not None:
        try:
            t = float(peak_temp_c)
        except (TypeError, ValueError):
            t = None
        if t is not None and t > 25.0:
            loss = (t - 25.0) * 0.004   # 0.4% per ℃
            first *= max(0.5, 1.0 - loss)  # 下限 0.5，避免极端高温折没
    d1 = first_year_loss_pct / 100.0
    d2 = later_loss_pct / 100.0
    gens = [first]
    for n in range(2, years + 1):
        gens.append(first * (1 - d1) * (1 - d2) ** (n - 2))
    return gens


def yearly_net_income(generations, price, opex) -> list[float]:
    """逐年净收益(元) = 发电量 × 电价 - 年运维成本"""
    return [g * price - opex for g in generations]


def static_payback(investment, net_incomes) -> Optional[float]:
    """
    静态回收期(年)：累计净收益首次 >= 投资，线性插值。
    无法回收返回 None。
    """
    if investment <= 0:
        return None
    cumulative = 0.0
    for i, ni in enumerate(net_incomes):
        prev = cumulative
        cumulative += ni
        if cumulative >= investment:
            if ni <= 0:
                return None
            return i + (investment - prev) / ni
    return None


def calculate_irr(investment, net_incomes) -> Optional[float]:
    """IRR，无法求解返回 None"""
    if investment <= 0 or not net_incomes:
        return None
    cashflows = [-investment] + list(net_incomes)
    try:
        r = npf.irr(cashflows)
    except Exception:
        return None
    if r is None or r != r:  # NaN
        return None
    return float(r)
# calculator.py 追加
def cumulative_cashflow(investment, net_incomes):
    """累计现金流：第 n 年 = -总投资 + Σ_{t=1..n} 净收益_t"""
    out, s = [], -investment
    for n in net_incomes:
        s += n
        out.append(s)
    return out


def temperature_loss_factor(peak_temp_c: float,
                            threshold_c: float = 25.0,
                            loss_per_degree_pct: float = 0.4) -> float:
    """温度折损系数。

    规则：日均最高气温超过阈值(默认 25℃)时，每升高 1℃ 发电量折损 0.4%。
    返回发电量的保留系数（0~1），例如 30℃ 时返回 1-5*0.4% = 0.98
    - 若温度 <= 阈值，返回 1.0（无折损）
    - 若传入 None 或非数值，返回 1.0（不做折损，保持向后兼容）
    """
    try:
        t = float(peak_temp_c)
    except (TypeError, ValueError):
        return 1.0
    if t <= threshold_c:
        return 1.0
    loss = (t - threshold_c) * (loss_per_degree_pct / 100.0)
    # 系数最低限制到 0.5，避免极端高温把发电量折没
    return max(0.5, 1.0 - loss)