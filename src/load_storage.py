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

储能策略（修正版，真正的「谷充峰放」）：
  - 谷时段(valley)：只允许用网电充电（低买），不放电；目标 SOC = soc_max。
  - 峰时段(peak)：只允许放电（高卖/自用），不充电。
  - 平时段(flat)：只接受光伏余电充电；不主动用网电充、不额外放电。
  - 任意时段：光伏余电都可优先给储能充电（自发自用最大化）。
  这样避免「谷时既充又放」的物理矛盾：谷时只充、峰时只放。
  （逐小时内先处理光伏自用/余电充电，再按上述时段规则处理网电充/放电。）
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
    # 平准负荷：全天基本平稳，适合三班制/数据中心/连续生产
    "平准负荷": [1.0] * 24,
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

# 储能经济性默认参数（界面可覆盖）
DEFAULT_BATT_COST_PER_KWH = 1000.0   # 电池系统单价 元/kWh
DEFAULT_BATT_CYCLES = 6000           # 电池循环寿命（次）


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


def scale_profile(profile: list[float], factor: float) -> list[float]:
    """把负荷形状整体缩放（保持相对形状，用于“整体放大/缩小”快捷调整）。

    例：factor=1.1 表示全天负荷形状同比放大 10%。
    负值按 0 处理；结果不做归一化，交给 normalize_load_profile 统一处理。
    """
    f = max(0.0, float(factor))
    return [max(0.0, float(v)) * f for v in profile]


def blend_profile(profile: list[float], hour: int,
                  factor: float) -> list[float]:
    """只调整某一个小时的负荷（“少量编辑”），其余时段保持不变。

    factor 为该小时的同比缩放系数（>1 提高、<1 降低）；hour 越界时原样返回。
    """
    out = [max(0.0, float(v)) for v in profile]
    if 0 <= int(hour) < len(out):
        out[int(hour)] = max(0.0, out[int(hour)] * max(0.0, float(factor)))
    return out


def simulate_day(load: list[float], pv: list[float], price: list[float],
                 batt_capacity_kwh: float, batt_power_kw: float,
                 eff_charge: float, eff_discharge: float,
                 soc_min: float, soc_max: float, enabled: bool,
                 tou: dict, strategy: str = "tou",
                 soc_init: float | None = None) -> dict:
    """对单日 24h 做逐小时能量流模拟，返回能量与费用明细。

    参数均为逐小时列表（长度 24）。SOC 用 0~1 表示（相对容量）。

    strategy 支持两种储能调度策略：
      "tou"     : 谷充峰放——谷时用网电充到 SOC 上限、峰时只放电、
                  平时只接受光伏余电充电（默认）。
      "surplus" : 余电优先——光伏余电优先充满电池（任何时段），
                  仅在峰时放电补缺口；不使用网电主动充电（不套利）。
                  适合“只消化自有余电、不拿电网低价电套利”的保守方案。

    返回 dict：
      self_use/export/grid_import/charge/discharge/loss（日 kWh）
      soc_curve、cost_no_batt（无储能基准购电费）、cost_with（含光储购电费）、
      saving（相对完全从电网买电的电费节省）、feedin_income、arbitrage（综合收益）
    以及逐小时的 pv_self_use/batt_charge/batt_discharge/grid_import/export 轨迹。
    """
    peak_hours = set(tou.get("peak_hours", []))
    valley_hours = set(tou.get("valley_hours", []))

    soc = (soc_max if soc_init is None else
           max(soc_min, min(soc_max, float(soc_init)))) if enabled else 0.0
    self_use = 0.0
    export = 0.0
    grid_import = 0.0
    charge_total = 0.0
    discharge_total = 0.0
    loss_total = 0.0

    soc_curve = []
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
    batt_on = bool(enabled and cap > 0 and pw > 0)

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

        if batt_on:
            energy = soc * cap                       # 当前存储能量 kWh

            # 2) 光伏余电优先给储能充电（任何时段）
            if surplus > 0:
                room = soc_hi * cap - energy
                if room > 0:
                    by_power = pw
                    by_room = room / ec
                    c = min(surplus, by_power, by_room)
                    if c > 0:
                        b_charge += c
                        energy += c * ec
                        loss_total += c * (1 - ec)
                        charge_total += c
                        surplus -= c

            # 3) 谷时段：仅用网电充电补到 soc_max（低买），不放电
            #    "surplus" 策略不做网电套利充电，只消化自有余电
            if h in valley_hours and strategy != "surplus":
                room = soc_hi * cap - energy
                if room > 0:
                    by_power = max(0.0, pw - b_charge)   # 本小时剩余充电功率
                    by_room = room / ec
                    add = min(by_power, by_room)
                    if add > 0:
                        b_charge += add
                        energy += add * ec
                        loss_total += add * (1 - ec)
                        charge_total += add
                        imp += add                            # 谷电从电网买
                # 谷时不放电

            # 4) 峰时段：只放电满足缺口（高卖/自用），不充电
            elif h in peak_hours:
                if gap > 0 and energy > soc_lo * cap:
                    usable_dc = energy - soc_lo * cap
                    # 放电效率 ed<1：要放出 d 度电给负荷，电池实际消耗 d/ed 度。
                    # 因此「放出的电量」上限是 usable_dc × ed（扣掉损耗），
                    # 否则按 usable_dc 直接放会透支存储能量、击穿 SOC 下限。
                    max_dis = min(usable_dc * ed, pw * ed)
                    d = min(gap, max_dis)
                    if d > 0:
                        b_discharge = d
                        gap -= d
                        energy -= d / ed
                        loss_total += d / ed - d
                        discharge_total += d
                # 峰时不充电

            # 平时段：不做网电充/额外放电（仅上面的光伏余电充）

            soc = energy / cap if cap > 0 else 0.0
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
    # 对照基准：不用「光储协同」时的购电费（全部负荷从电网买、光伏余电全上网）
    # 口径与「无储能」一致，仅用于衡量电费节省
    cost_no_batt = sum(load[h] * price[h] for h in range(24))
    # 有光储后的实际电网购电费用
    cost_with = sum(traj["grid_import"][h] * price[h] for h in range(24))
    # 余电上网收益
    feedin_income = export * feedin
    # 电费节省 = 基准购电费 - 实际购电费
    saving = cost_no_batt - cost_with
    # 综合收益 = 节省 + 上网收益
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
    """把单日结果按 365 天折算为年值（简化：负荷/光伏形状全年一致）。

    注意：本折算不含逐年衰减、不含运维成本，仅为「首日典型日 × 365」口径。
    它假设每天都从满电重新开始（SOC 不跨日结转），对储能收益会偏乐观，
    仅供向后兼容/单日展示；真正的储能年化请用 annualize_days（SOC 连续）或
    simulate_months（逐月气象）。
    """
    keys_kwh = ("self_use", "export", "grid_import", "charge",
                "discharge", "loss")
    out = {k: day_result[k] * 365.0 for k in keys_kwh}
    for k in ("cost_no_batt", "cost_with", "feedin_income", "saving",
              "arbitrage"):
        out[k] = day_result[k] * 365.0
    out["soc_curve"] = day_result.get("soc_curve", [])
    out["traj"] = day_result.get("traj", {})
    return out


# 年化里需要累加的量化字段（kWh 或 元）
_ANNUAL_SUM_KEYS = ("self_use", "export", "grid_import", "charge",
                    "discharge", "loss", "cost_no_batt", "cost_with",
                    "feedin_income", "saving", "arbitrage")


def annualize_days(load: list[float], pv: list[float], price: list[float],
                   batt_capacity_kwh: float, batt_power_kw: float,
                   eff_charge: float, eff_discharge: float,
                   soc_min: float, soc_max: float, enabled: bool, tou: dict,
                   strategy: str = "tou", days: int = 365) -> dict:
    """按连续 N 天（SOC 跨日结转）模拟并折算成年值，避免「每天从满电重来」。

    与 annualize(单日)×365 的区别：这里把前一天结束的 SOC 带到下一天，
    更接近真实连续运行；对储能收益不再虚高（此前离线路径每天白得满电，
    实测储能年套利收益被高估约 25%）。能量流仍由 simulate_day 完成，口径一致。
    返回键与 annualize 一致，另附 year_days。
    """
    n = max(0, int(days))
    soc_state = (float(soc_max) if enabled else 0.0)
    agg = {k: 0.0 for k in _ANNUAL_SUM_KEYS}
    last_curve, last_traj = [], {}
    for _ in range(n):
        day = simulate_day(load, pv, price, batt_capacity_kwh, batt_power_kw,
                           eff_charge, eff_discharge, soc_min, soc_max,
                           enabled, tou, strategy, soc_init=soc_state)
        curve = day.get("soc_curve") or []
        if curve:
            soc_state = curve[-1]
        for k in _ANNUAL_SUM_KEYS:
            agg[k] += day.get(k, 0.0)
        last_curve = curve
        last_traj = day.get("traj", {})
    out = dict(agg)
    out["soc_curve"] = last_curve
    out["traj"] = last_traj
    out["year_days"] = float(n)
    return out



def simulate_months(months: list[dict], load_daily_kwh: float,
                    load_profile: list[float],
                    batt_capacity_kwh: float, batt_power_kw: float,
                    eff_charge: float, eff_discharge: float,
                    soc_min: float, soc_max: float, enabled: bool,
                    tou: dict, capacity_kw: float,
                    noct_c: float = 45.0,
                    temp_coeff_pct: float = -0.40,
                    inv_kw: float | None = None,
                    soiling: float = 0.0,
                    strategy: str = "tou",
                    pr: float = 1.0) -> dict:
    """按「逐月典型日」做光储模拟，并折算成年值（季节性口径）。

    months 由界面层按 Open-Meteo 逐时数据整理而来，每项形如：
        {"month": 1, "label": "1月",
         "irradiance": [24 个 W/m²], "temp": [24 个 ℃], "wind": [24 个 m/s]}

    与 simulate_day 的区别：光伏出力由真实逐时辐照驱动（含 NOCT 温度折损），
    而不是「等效满发小时摊到正弦形状」；再把各月按当月天数加权成年值。

    pr : 系统效率 PR（0~1），作用在温度损失/灰尘之上的综合损失（含线损、逆变器、
         失配、可用率等）。此前该参数被忽略，导致光储发电量比主页面偏高约 1/PR。
         默认 1.0 以保持既有单元测试口径不变，界面层传入用户真实 PR。

    返回：年化 dict（键与 annualize 一致），另附
        months_detail : 每个月的日结果与关键指标，供 UI 展示/画图
        temp_loss_kwh : 年温度损失电量
        clip_kwh / clipping_ratio : 年限发损失（仅当 inv_kw > 0）
        theoretical_kwh : 温度前的理论发电量（瀑布图起点）
        source        : "months"（真实季节数据）
    """
    import solar_model

    pr_f = max(0.0, min(1.0, float(pr))) if pr is not None else 1.0

    price_curve = hourly_price_curve(tou)
    days = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    load = normalize_load_profile(load_profile, float(load_daily_kwh))

    totals = {k: 0.0 for k in ("self_use", "export", "grid_import", "charge",
                               "discharge", "loss", "cost_no_batt",
                               "cost_with", "feedin_income", "saving",
                               "arbitrage")}
    details = []
    year_days = 0.0
    temp_loss_year = 0.0
    clip_year = 0.0
    dc_year = 0.0          # 削峰后（含 PR 与温度/灰尘）的年电量
    dc_preclip_year = 0.0  # 削峰前（含 PR 与温度/灰尘）的年电量：限发比例分母
    theory_year = 0.0
    # 逐日连续的电池 SOC 状态：首月从 SOC 上限开始，之后按天滚动
    soc_state = float(soc_max)

    for item in months or []:
        m = int(item.get("month") or 1)
        ndays = days[max(0, min(11, m - 1))]
        g = list(item.get("irradiance") or [0.0] * 24)
        ta = list(item.get("temp") or [20.0] * 24)
        ws = list(item.get("wind") or [0.0] * 24)

        pv_info = solar_model.hourly_pv_dc(
            float(capacity_kw), g, ta, noct_c=noct_c,
            temp_coeff_pct=temp_coeff_pct, wind_ms=ws, soiling=soiling)
        # 系统效率 PR：作用在温度/灰尘折损之上的综合损失（线损/逆变器/失配/可用率等）。
        # 必须在削峰之前施加，否则限发按「未经 PR 的高出力」计算会偏大。
        pv = [v * pr_f for v in pv_info["dc_kwh"]]
        dc_preclip_year += sum(pv) * ndays   # 削峰前电量（限发比例分母）
        # 逆变器削峰（可选）
        if inv_kw and inv_kw > 0:
            clip = solar_model.inverter_clipping(pv, float(inv_kw))
            pv = clip["ac_kwh"]
            clip_year += clip["clipping_total"] * ndays
        dc_year += sum(pv) * ndays
        theory_year += capacity_kw * (sum(g) / 1000.0) * ndays
        temp_loss_year += pv_info["temp_loss_kwh"] * ndays
        year_days += ndays

        day = simulate_day(load, pv, price_curve,
                           batt_capacity_kwh, batt_power_kw,
                           eff_charge, eff_discharge, soc_min, soc_max,
                           enabled, tou, strategy, soc_init=soc_state)
        # 把当日结束 SOC 带到下一天，模拟多日连续运行（避免每天白得满电）
        soc_state = day["soc_curve"][-1] if day.get("soc_curve") else soc_state
        for k in totals:
            totals[k] += day[k] * ndays
        details.append({
            "month": m, "label": item.get("label") or f"{m}月",
            "days": ndays,
            "pv_daily": sum(pv),
            "pv_peak": max(pv) if pv else 0.0,
            "avg_temp": (sum(ta) / len(ta)) if ta else 0.0,
            "day": day,
            "annual": {k: day[k] * ndays for k in totals},
        })

    out = dict(totals)
    out["soc_curve"] = details[-1]["day"].get("soc_curve", []) if details else []
    out["traj"] = details[0]["day"].get("traj", {}) if details else {}
    out["months_detail"] = details
    out["temp_loss_kwh"] = temp_loss_year
    out["clipping_ratio"] = ((clip_year / dc_preclip_year)
                             if dc_preclip_year > 0 else 0.0)
    out["clip_kwh"] = clip_year
    out["theoretical_kwh"] = theory_year
    out["pv_year_kwh"] = dc_year
    out["pv_preclip_kwh"] = dc_preclip_year
    out["source"] = "months"
    out["year_days"] = year_days
    return out


def battery_economics(batt_capacity_kwh: float, annual_throughput_kwh: float,
                      first_year_income: float,
                      batt_cost_per_kwh: float = DEFAULT_BATT_COST_PER_KWH,
                      cycles: float = DEFAULT_BATT_CYCLES) -> dict:
    """储能经济性：循环次数、可用年限、电池投资、储能静态回本年限。

    参数：
      batt_capacity_kwh   : 储能容量 kWh
      annual_throughput_kwh: 年放电量 kWh（≈年可用吞吐，用于估循环次数）
      first_year_income   : 首年储能收益 元（有储能 − 无储能的年综合收益差）
      batt_cost_per_kwh   : 电池单价 元/kWh（默认 1000）
      cycles              : 循环寿命（次，默认 6000）

    返回 dict：
      investment          : 电池投资 元 = 容量 × 单价
      annual_cycles       : 年等效循环次数 = 年放电量 / 容量
      life_years          : 电池可用年限 = 循环寿命 / 年循环次数（无法估算则 None）
      payback_years       : 储能静态回本年限 = 电池投资 / 首年储能收益（无法回本 None）
    本函数不改动能量流，仅做经济性换算。
    """
    cap = max(0.0, float(batt_capacity_kwh))
    invest = cap * max(0.0, float(batt_cost_per_kwh))
    annual_cycles = (max(0.0, float(annual_throughput_kwh)) / cap) if cap > 0 else 0.0
    life_years = (float(cycles) / annual_cycles) if (annual_cycles > 0 and cycles > 0) else None
    income = float(first_year_income)
    payback = (invest / income) if (invest > 0 and income > 0) else None
    return {
        "investment": invest,
        "annual_cycles": annual_cycles,
        "life_years": life_years,
        "payback_years": payback,
    }


def _compare_payload(params: dict, yr_pv: dict, yr_bt: dict,
                     batt_invest: float) -> dict:
    """由两条路径的年化结果组装对比口径（日模型与季节模型共用）。

    年收益按「÷ 首年发电量」折算为等效电价后，走 calculator.compute_project
    算 IRR，与主界面同一套口径，不另造财务公式。
    """
    from calculator import compute_project

    base_invest = float(params.get("investment", 0.0) or 0.0)
    first_gen = max(0.0, float(params.get("capacity", 0.0) or 0.0)
                    * float(params.get("hours", 0.0) or 0.0)
                    * float(params.get("pr", 0.0) or 0.0))

    def _irr(income_yr: float, investment: float):
        if first_gen <= 0:
            return None
        p = dict(params)
        p["price"] = max(0.0, income_yr / first_gen)
        p["investment"] = max(0.0, investment)
        # income 来自真实气象（已含 NOCT 温度折损）的等效电价口径，
        # 必须移除温度，否则 compute_project 会按 peak_temp_c 二次折损。
        p.pop("peak_temp_c", None)
        try:
            r = compute_project(p, peak_temp_c=None)
            return r.get("irr_pct")
        except Exception:
            return None

    pv_income = yr_pv["arbitrage"]
    bt_income = yr_bt["arbitrage"]
    income_gain = bt_income - pv_income
    pv_irr = _irr(pv_income, base_invest)
    bt_irr = _irr(bt_income, base_invest + batt_invest)
    irr_gain = (None if (pv_irr is None or bt_irr is None)
                else bt_irr - pv_irr)
    extra_payback = (batt_invest / income_gain) if (batt_invest > 0 and income_gain > 0) else None

    return {
        "pv_income": pv_income,
        "batt_income": bt_income,
        "income_gain": income_gain,
        "pv_irr_pct": pv_irr,
        "batt_irr_pct": bt_irr,
        "irr_gain_pt": irr_gain,
        "extra_investment": batt_invest,
        "extra_payback_years": extra_payback,
        "pv_export": yr_pv["export"],
        "batt_export": yr_bt["export"],
        # 自用口径需含“电池放电再自用”，否则两条路径看起来一样
        "pv_self_use": yr_pv["self_use"],
        "batt_self_use": yr_bt["self_use"] + yr_bt["discharge"],
    }


def compare_pv_vs_storage(params: dict, load: list[float], pv: list[float],
                          price: list[float], tou: dict,
                          batt_capacity_kwh: float, batt_power_kw: float,
                          eff_charge: float, eff_discharge: float,
                          soc_min: float, soc_max: float,
                          batt_cost_per_kwh: float = DEFAULT_BATT_COST_PER_KWH,
                          cycles: float = DEFAULT_BATT_CYCLES) -> dict:
    """「纯光伏 vs 加储能」基线对比（单日典型日口径）。

    两条路径共用同一负荷/光伏/电价，唯一差别是储能开或关；
    返回口径见 _compare_payload。
    """
    cap = max(0.0, float(batt_capacity_kwh))
    batt_invest = cap * max(0.0, float(batt_cost_per_kwh))

    # 连续 365 天口径（SOC 跨日结转），避免「每天满电重来」高估储能收益
    yr_pv = annualize_days(load, pv, price, batt_capacity_kwh, batt_power_kw,
                           eff_charge, eff_discharge, soc_min, soc_max,
                           False, tou)
    yr_bt = annualize_days(load, pv, price, batt_capacity_kwh, batt_power_kw,
                           eff_charge, eff_discharge, soc_min, soc_max,
                           True, tou)
    return _compare_payload(params, yr_pv, yr_bt, batt_invest)


# 三种方案的展示名（顺序即对比表顺序）
STRATEGY_LABELS = {
    "pv_only": "纯光伏",
    "tou": "光伏+储能（谷充峰放）",
    "surplus": "光伏余电优先充电",
}


def compare_strategies(params: dict, months: list[dict], load_daily_kwh: float,
                       load_profile: list[float], tou: dict,
                       batt_capacity_kwh: float, batt_power_kw: float,
                       eff_charge: float, eff_discharge: float,
                       soc_min: float, soc_max: float,
                       capacity_kw: float, noct_c: float = 45.0,
                       temp_coeff_pct: float = -0.40,
                       inv_kw: float | None = None, soiling: float = 0.0,
                       batt_cost_per_kwh: float = DEFAULT_BATT_COST_PER_KWH,
                       cycles: float = DEFAULT_BATT_CYCLES,
                       pr: float = 1.0) -> list[dict]:
    """三条策略并排对比：纯光伏 / 谷充峰放 / 余电优先充电。

    有联网逐月气象时用季节口径（simulate_months），否则由调用方传入
    单月典型日或退化为 12 次相同月份；返回每个方案一行指标：
        key/label/income/export/charge(年充电量)/cycles(年等效循环)
        invest(该方案总投资)/payback(静态回本)/irr_pct
    """
    cap_b = max(0.0, float(batt_capacity_kwh))
    batt_invest = cap_b * max(0.0, float(batt_cost_per_kwh))
    base_invest = float(params.get("investment", 0.0) or 0.0)
    first_gen = max(0.0, float(capacity_kw)
                    * float(params.get("hours", 0.0) or 0.0)
                    * float(params.get("pr", 0.0) or 0.0))

    from calculator import compute_project

    def _row(key: str, yr: dict) -> dict:
        use_batt = key != "pv_only"
        invest = base_invest + (batt_invest if use_batt else 0.0)
        income = yr["arbitrage"]
        irr = None
        if first_gen > 0:
            p = dict(params)
            p["price"] = max(0.0, income / first_gen)
            p["investment"] = max(0.0, invest)
            # income 已含真实气象温度折损，移除温度避免 compute_project 二次折损
            p.pop("peak_temp_c", None)
            try:
                irr = compute_project(p, peak_temp_c=None).get("irr_pct")
            except Exception:
                irr = None
        charge = yr.get("charge", 0.0)
        annual_cycles = (charge / cap_b) if cap_b > 0 else 0.0
        payback = (invest / income) if (invest > 0 and income > 0) else None
        return {
            "key": key,
            "label": STRATEGY_LABELS.get(key, key),
            "income": income,
            "export": yr.get("export", 0.0),
            "self_use": yr.get("self_use", 0.0)
            + (yr.get("discharge", 0.0) if use_batt else 0.0),
            "charge": charge,
            "cycles": annual_cycles,
            "invest": invest,
            "payback": payback,
            "irr_pct": irr,
        }

    # 纯光伏（储能关闭）
    y_pv = simulate_months(months, load_daily_kwh, load_profile,
                           cap_b, batt_power_kw, eff_charge, eff_discharge,
                           soc_min, soc_max, False, tou, capacity_kw,
                           noct_c, temp_coeff_pct, inv_kw, soiling, "tou", pr)
    y_tou = simulate_months(months, load_daily_kwh, load_profile,
                            cap_b, batt_power_kw, eff_charge, eff_discharge,
                            soc_min, soc_max, True, tou, capacity_kw,
                            noct_c, temp_coeff_pct, inv_kw, soiling, "tou", pr)
    y_sur = simulate_months(months, load_daily_kwh, load_profile,
                            cap_b, batt_power_kw, eff_charge, eff_discharge,
                            soc_min, soc_max, True, tou, capacity_kw,
                            noct_c, temp_coeff_pct, inv_kw, soiling, "surplus", pr)
    return [_row("pv_only", y_pv), _row("tou", y_tou),
            _row("surplus", y_sur)]
