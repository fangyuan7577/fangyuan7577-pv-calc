"""load_storage.py —— 负荷曲线 + 光储（自发自用/余电上网/储能套利）逐小时模拟。

设计原则：
- 纯计算模块，只做 24h/年化能量流与收益测算，不改动 calculator.py 的既有公式；
- 光伏典型日出力由「装机容量 + 等效满发小时」生成（不依赖具体辐照数据）；
- 所有函数输入输出均为普通 dict/list，便于 UI 与单元测试复用。

24h 能量流（逐小时，按顺序处理）：
  1) 光伏出力 PV[h] 先满足负荷 Load[h] -> 自发自用 self_use = min(PV, Load)
  2) 剩余光伏 surplus = PV - self_use：
       a. 先给储能充电（受功率、容量、SOC 上限、效率限制）
       b. 仍有剩余 -> 余电上网 export
  3) 负荷缺口 gap = Load - self_use：
       a. 先由储能放电补足（受功率、SOC 下限、效率限制）
       b. 仍有缺口 -> 电网购电 import

储能策略：谷时段优先充电（用谷电），峰时段优先放电；光伏余电也可充电。
这里采用「每小时内按策略顺序」的简化模型：光伏先用，储能按以下优先级：
  - 峰时段：优先放电满足缺口；
  - 谷时段：若仍有剩余容量且当前有光伏余电则充，无光伏则用谷电充（套利）；
  - 平时段：仅光伏余电充电，不主动用网电充。
"""
from __future__ import annotations

# 典型日负荷形状（相对值，和为 24 段；调用方乘以「日均用电量」得到 kWh 曲线）
LOAD_PROFILES: dict[str, list[float]] = {
    # 工商业双峰：上午 9-11 点、下午 14-17 点各一个峰
    "工商业双峰": [
        0.30, 0.28, 0.26, 0.25, 0.26, 0.30, 0.40, 0.55,
        0.75, 0.95, 1.00, 0.92, 0.70, 0.80, 0.98, 1.00,
        0.90, 0.70, 0.55, 0.45, 0.40, 0.36, 0.33, 0.31,
    ],
    # 户用晚高峰：晚上 18-22 点最高
    "户用晚高峰": [
        0.28, 0.24, 0.22, 0.21, 0.21, 0.24, 0.35, 0.45,
        0.40, 0.34, 0.32, 0.33, 0.36, 0.34, 0.33, 0.36,
        0.48, 0.72, 0.92, 1.00, 0.95, 0.80, 0.55, 0.38,
    ],
}

# 默认分时电价（峰/平/谷）与时段（0-23 时）
DEFAULT_TOU = {
    "peak_price": 1.20,     # 峰 元/kWh
    "flat_price": 0.70,     # 平
    "valley_price": 0.35,   # 谷
    "peak_hours": [8, 9, 10, 11, 17, 18, 19, 20],   # 峰时段
    "valley_hours": [0, 1, 2, 3, 4, 5, 23],         # 谷时段
    "feedin_price": 0.35,   # 余电上网电价 元/kWh
}


def solar_daily_curve(capacity_kw: float, eq_hours: float,
                      pr: float = 1.0) -> list[float]:
    """把「装机容量 + 等效满发小时」摊成典型日 24h 光伏出力曲线（kWh）。

    日发电量 = capacity_kw × eq_hours × pr / 365（等效满发小时是年值口径）。
    用正弦形状分配到白天 6~18 时，并归一化使总和恰等于日发电量。
    """
    daily_kwh = max(0.0, capacity_kw) * max(0.0, eq_hours) * max(0.0, pr) / 365.0
    shape = [0.0] * 24
    # 白天 6:00~18:00 用正弦半波近似
    for h in range(6, 19):
        x = (h - 6) / 12.0          # 0..1
        import math
        shape[h] = max(0.0, math.sin(math.pi * x))
    total = sum(shape)
    if total <= 0:
        return [0.0] * 24
    return [daily_kwh * s / total for s in shape]


def hourly_price_curve(tou: dict) -> list[float]:
    """按分时设置生成 24h 电价曲线（元/kWh）。"""
    price = [tou.get("flat_price", 0.7)] * 24
    for h in tou.get("peak_hours", []):
        if 0 <= h < 24:
            price[h] = tou.get("peak_price", 1.2)
    for h in tou.get("valley_hours", []):
        if 0 <= h < 24:
            price[h] = tou.get("valley_price", 0.35)
    return price


def normalize_load_profile(profile: list[float], daily_kwh: float) -> list[float]:
    """把 0~1 形状曲线按「日总用电量」归一化为 24h kWh 曲线。"""
    s = sum(profile)
    if s <= 0 or daily_kwh <= 0:
        return [0.0] * 24
    return [daily_kwh * v / s for v in profile]


def simulate_day(load: list[float], pv: list[float], price: list[float],
                 batt_capacity_kwh: float, batt_power_kw: float,
                 eff_charge: float, eff_discharge: float,
                 soc_min: float, soc_max: float, enabled: bool,
                 tou: dict) -> dict:
    """对单日 24h 做逐小时能量流模拟，返回能量与费用明细。

    参数均为逐小时列表（长度 24）。SOC 用 0~1 表示（相对容量）。
    返回 dict：
      self_use/export/import_/charge/discharge/loss（日 kWh）
      soc 曲线、cost_grid_无储能基准、cost_grid（含储能）、saving_arbitrage
    以及逐小时的 pv_use/batt_charge/batt_discharge/grid_import/curtail 轨迹。
    """
    peak_hours = set(tou.get("peak_hours", []))
    valley_hours = set(tou.get("valley_hours", []))

    soc = soc_max if enabled else 0.0
    self_use = 0.0
    export = 0.0
    grid_import = 0.0
    charge_total = 0.0
    discharge_total = 0.0
    loss_total = 0.0

    soc_curve = []
    # 逐小时轨迹（供绘图/核对）
    traj = {
        "pv": list(pv), "load": list(load),
        "pv_self_use": [], "batt_charge": [], "batt_discharge": [],
        "grid_import": [], "export": [], "soc": [],
    }

    cap = max(0.0, batt_capacity_kwh)
    pw = max(0.0, batt_power_kw)
    soc_lo = max(0.0, min(1.0, soc_min))
    soc_hi = max(soc_lo, min(1.0, soc_max))
    ec = max(1e-6, min(1.0, eff_charge))
    ed = max(1e-6, min(1.0, eff_discharge))

    for h in range(24):
        l = max(0.0, load[h])
        p = max(0.0, pv[h])

        # 1) 光伏优先自发自用
        su = min(p, l)
        self_use += su
        surplus = p - su
        gap = l - su

        b_charge = 0.0
        b_discharge = 0.0
        exp = 0.0
        imp = 0.0

        if enabled and cap > 0 and pw > 0:
            energy_in_batt = soc * cap          # 当前存储能量 kWh
            room = soc_hi * cap - energy_in_batt  # 可充入的存储空间

            # 2) 剩余光伏先充储能
            if surplus > 0 and room > 0:
                max_charge_by_power = pw
                max_charge_by_room = room / ec      # 受效率与容量限制（交流侧电量）
                b_charge = min(surplus, max_charge_by_power, max_charge_by_room)
                surplus -= b_charge
                energy_in_batt += b_charge * ec
                loss_total += b_charge * (1 - ec)
                charge_total += b_charge

            # 3) 谷时段用谷电补充充电（套利）：仅在谷时且无可充光伏时
            if h in valley_hours and surplus <= 1e-9:
                energy_in_batt = soc * cap
                room = soc_hi * cap - energy_in_batt
                if room > 0:
                    max_charge_by_power = pw
                    max_charge_by_room = room / ec
                    add = min(max_charge_by_power, max_charge_by_room)
                    if add > 0:
                        b_charge += add
                        energy_in_batt += add * ec
                        loss_total += add * (1 - ec)
                        charge_total += add
                        imp += add      # 谷电从电网买

            # 4) 峰时段优先放电，其次光伏余电（此处 surplus 已处理）
            #    负荷缺口由储能补足
            energy_in_batt = soc * cap
            if gap > 0 and energy_in_batt > soc_lo * cap:
                usable_dc = energy_in_batt - soc_lo * cap
                max_dis_dc = min(usable_dc, pw * ed)      # 交流侧可用 = 直流×效率
                b_discharge = min(gap, max_dis_dc)
                gap -= b_discharge
                energy_in_batt -= b_discharge / ed
                loss_total += b_discharge / ed - b_discharge
                discharge_total += b_discharge

            # 峰时段可额外放电给电网套利（简化：峰时若有余电且负荷已满足则暂不无谓放电）
            soc = energy_in_batt / cap if cap > 0 else 0.0
            soc = max(0.0, min(1.0, soc))
        else:
            # 无储能：全部剩余上网、全部缺口买电
            exp = surplus
            surplus = 0.0
            imp += gap
            gap = 0.0

        # 未消纳的光伏余电上网
        exp += max(0.0, surplus)
        # 剩余负荷缺口买电
        imp += max(0.0, gap)

        export += exp
        grid_import += imp

        soc_curve.append(soc)
        traj["pv_self_use"].append(su)
        traj["batt_charge"].append(b_charge)
        traj["batt_discharge"].append(b_discharge)
        traj["grid_import"].append(imp)
        traj["export"].append(exp)
        traj["soc"].append(soc)

    # ---- 费用测算（日） ----
    feedin = float(tou.get("feedin_price", 0.35))
    # 基准：无「光储协同」的对照，仅用于对比节省，不做实际结算
    cost_no_batt = sum(load[h] * price[h] for h in range(24))
    # 有光储后的电网购电费用
    cost_with = sum(traj["grid_import"][h] * price[h] for h in range(24))
    # 余电上网收益
    feedin_income = export * feedin
    # 电费节省 = 基准购电费 - 实际购电费
    saving = cost_no_batt - cost_with
    # 套利/综合收益 = 节省 + 上网收益
    arbitrage = saving + feedin_income

    return {
        "self_use": self_use,
        "export": export,
        "grid_import": grid_import,
        "charge": charge_total,
        "discharge": discharge_total,
        "loss": loss_total,
        "soc_curve": soc_curve,
        "traj": traj,
        "cost_no_batt": cost_no_batt,
        "cost_with": cost_with,
        "feedin_income": feedin_income,
        "saving": saving,
        "arbitrage": arbitrage,
    }


def annualize(day_result: dict) -> dict:
    """把单日结果按 365 天折算为年值（简化：负荷/光伏形状全年一致）。"""
    keys_kwh = ("self_use", "export", "grid_import", "charge",
                "discharge", "loss")
    out = {k: day_result[k] * 365.0 for k in keys_kwh}
    for k in ("cost_no_batt", "cost_with", "feedin_income", "saving",
              "arbitrage"):
        out[k] = day_result[k] * 365.0
    out["soc_curve"] = day_result.get("soc_curve", [])
    out["traj"] = day_result.get("traj", {})
    return out
