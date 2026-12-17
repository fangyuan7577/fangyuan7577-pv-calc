"""solar_model.py —— 更贴近工程的太阳能量模型（纯计算，无 UI、无网络）。

本模块只做数值计算，供 main_window / load_storage 调用；不依赖 Qt。
包含四块能力：

1) 组件温度模型（NOCT / Ross 简化）
   组件工作温度 ≈ 环境温度 + (NOCT-20)/800 × 辐照(W/m²)
   其中 NOCT 默认 45℃，即 (45-20)/800 = 0.03125 ℃/(W/m²)，即 Ross 系数近似。
2) 温度功率折损
   - 电池片温度相对 25℃ 每升高 1℃，功率按 temp_coeff_pct 折损（默认 -0.40%/℃）。
   - 返回 0~1 的折损系数，<25℃ 不额外增益（保守，封顶 1.0）。
3) 逆变器容配比 + 削峰（限发）
   DC/AC = 直流组件容量 / 逆变器额定交流功率；当逐时 PV 出力超过逆变器额定
   功率时被削掉，记入限发损失（clipping loss）。
4) 系统损失拆解（瀑布图口径）
   把理论发电量依次乘以各项损失系数，得到实际发电量，并给出每项损失的电量，
   便于界面画瀑布图。

设计原则：所有函数入参与返回值均为普通 float/list/dict，便于单元测试。
"""
from __future__ import annotations

# 默认损失参数（均为「损失比例」，0.03 表示损失 3%）
DEFAULT_LOSSES = {
    "temp": 0.0,        # 温度损失：由温度模型动态计算，占位
    "soiling": 0.02,    # 灰尘/污染遮挡 2%
    "wiring": 0.02,     # 线损（直流+交流）2%
    "inverter": 0.03,   # 逆变器转换效率损失 3%（≈97% 效率）
    "availability": 0.01,   # 系统可用率损失 1%（检修/故障停机）
    "mismatch": 0.01,   # 组件失配/串并联损失 1%
    "pr": 0.0,          # 系统效率 PR（0~1，作为综合损失比例 = 1-PR）：与实算联动时用
    "clipping": 0.0,    # 限发（削峰）损失：由容配比模型动态计算，占位
}

# 损失项展示名（顺序即瀑布图扣减顺序）
LOSS_LABELS = {
    "temp": "温度损失",
    "soiling": "灰尘遮挡",
    "wiring": "线损",
    "inverter": "逆变器效率",
    "mismatch": "组件失配",
    "availability": "可用率",
    "pr": "系统效率PR",
    "clipping": "限发（削峰）",
}

# 默认组件温度参数
DEFAULT_NOCT_C = 45.0
DEFAULT_TEMP_COEFF_PCT = -0.40     # %/℃


def cell_temperature(ambient_c: float, irradiance_wm2: float,
                     noct_c: float = DEFAULT_NOCT_C,
                     wind_ms: float = 0.0) -> float:
    """由环境温度与辐照估算组件工作温度（℃）。

    NOCT 模型：T_cell = T_amb + (NOCT - 20) / 800 × G
    其中 G 为辐照（W/m²）。风的影响在简化模型里通过小幅修正体现：
    风速每 1 m/s 约降低组件温升 1.2℃，最多降低一半温升，避免过度修正。

    例：环境 30℃、辐照 800 W/m²、NOCT=45 → 30 + 25/800*800 = 55℃。
    """
    try:
        t_amb = float(ambient_c)
        g = max(0.0, float(irradiance_wm2))
        noct = float(noct_c)
        wind = max(0.0, float(wind_ms))
    except (TypeError, ValueError):
        # 兜底：环境温度非法时退回 0。这里不能再直接写 float(ambient_c)，
        # 否则遇到非数字字符串会二次抛 ValueError（兜底自己先崩了）。
        try:
            return max(0.0, float(ambient_c))
        except (TypeError, ValueError):
            return 0.0
    rise = max(0.0, (noct - 20.0)) / 800.0 * g          # 组件相对环境的温升
    if wind > 0:
        # 风冷修正：最多削掉一半温升
        relief = min(0.5, wind * 0.012)
        rise *= (1.0 - relief)
    return t_amb + rise


def temperature_derate(cell_temp_c: float,
                       temp_coeff_pct: float = DEFAULT_TEMP_COEFF_PCT,
                       ref_c: float = 25.0) -> float:
    """组件温度折损系数（0~1，1 表示无损）。

    P/P_ref = 1 + coeff/100 × (T_cell - 25)，coeff 为负表示越高越亏。
    结果夹到 [0, 1]：低于 25℃ 不额外增益（保守），高于时按比例折损。
    """
    try:
        t = float(cell_temp_c)
        coeff = float(temp_coeff_pct)
    except (TypeError, ValueError):
        return 1.0
    factor = 1.0 + (coeff / 100.0) * (t - float(ref_c))
    return max(0.0, min(1.0, factor))


def hourly_pv_dc(capacity_kw: float, irradiance_wm2: list[float],
                 ambient_c: list[float] | float,
                 noct_c: float = DEFAULT_NOCT_C,
                 temp_coeff_pct: float = DEFAULT_TEMP_COEFF_PCT,
                 wind_ms: list[float] | float = 0.0,
                 soiling: float = 0.0) -> dict:
    """按逐时辐照生成直流侧光伏出力曲线（kWh）与温度折损明细。

    capacity_kw 为直流组件容量（kWp）。辐照单位 W/m²，1 kW/m² 记为满发。
    返回：
      dc_kwh   : 逐时直流发电量 kWh（已含温度折损与灰尘损失）
      cell_c   : 逐时组件温度 ℃
      temp_f   : 逐时温度折损系数
      total_dc : 合计 kWh
      temp_loss_kwh : 因温度损失的电量 kWh（相对 25℃ 理想）
      avg_temp_factor : 辐照加权平均温度折损系数
    """
    cap = max(0.0, float(capacity_kw))
    n = len(irradiance_wm2)
    if n == 0 or cap <= 0:
        return {"dc_kwh": [0.0] * n, "cell_c": [0.0] * n, "temp_f": [1.0] * n,
                "total_dc": 0.0, "temp_loss_kwh": 0.0, "avg_temp_factor": 1.0}

    def _at(v, i):
        if isinstance(v, (list, tuple)):
            return float(v[i]) if i < len(v) else 0.0
        return float(v)

    soil_f = max(0.0, min(1.0, 1.0 - float(soiling)))
    dc, cells, tfs = [], [], []
    ideal_sum = 0.0    # 若不考虑温度损失的合计（用于算温度损失电量）
    act_sum = 0.0
    g_sum = 0.0
    tf_weighted = 0.0
    for i in range(n):
        g = max(0.0, _at(irradiance_wm2, i))
        ta = _at(ambient_c, i)
        ws = _at(wind_ms, i) if wind_ms is not None else 0.0
        tc = cell_temperature(ta, g, noct_c, ws)
        tf = temperature_derate(tc, temp_coeff_pct)
        ideal = cap * (g / 1000.0)            # 25℃ 理想出力
        actual = ideal * tf * soil_f
        dc.append(actual)
        cells.append(tc)
        tfs.append(tf)
        ideal_sum += ideal
        act_sum += actual
        g_sum += g
        tf_weighted += tf * g
    avg_tf = (tf_weighted / g_sum) if g_sum > 0 else 1.0
    # 温度损失电量 = 理想 ×(1-温度折损系数)，不含灰尘（灰尘是独立损失项，
    # 若乘 soil_f 会让瀑布图温度被多扣、与实算电量对不上账）
    temp_loss = ideal_sum * (1.0 - avg_tf)
    return {
        "dc_kwh": dc,
        "cell_c": cells,
        "temp_f": tfs,
        "total_dc": act_sum,
        "temp_loss_kwh": temp_loss,
        "avg_temp_factor": avg_tf,
    }


def inverter_clipping(pv_dc_kwh: list[float], inv_kw: float) -> dict:
    """逆变器容配比与削峰损失（按逐时功率≈电量，1h 步长）。

    inv_kw 为逆变器额定交流功率（kW）。PV 直流出力超过额定值时被削掉。
    返回：
      ac_kwh        : 削峰后的逐时交流出力 kWh
      clip_kwh      : 逐时被削掉的电量 kWh
      clipping_total: 削峰总量 kWh
      clipping_ratio: 限发比例 = 削峰量 / 直流总量
      dc_capacity   : 直流侧峰值（用于算容配比）
    inv_kw <= 0 时不削峰（视为无逆变器限制）。
    """
    n = len(pv_dc_kwh)
    inv = float(inv_kw or 0.0)
    ac, clip = [], []
    clip_total = 0.0
    dc_total = 0.0
    for v in pv_dc_kwh:
        p = max(0.0, float(v))
        dc_total += p
        if inv > 0 and p > inv:
            ac.append(inv)
            clip.append(p - inv)
            clip_total += p - inv
        else:
            ac.append(p)
            clip.append(0.0)
    ratio = (clip_total / dc_total) if dc_total > 0 else 0.0
    return {
        "ac_kwh": ac,
        "clip_kwh": clip,
        "clipping_total": clip_total,
        "clipping_ratio": ratio,
        "dc_total": dc_total,
    }


def dc_ac_ratio(capacity_kw: float, inv_kw: float) -> float | None:
    """容配比 = 直流组件容量 / 逆变器额定功率。inv_kw<=0 时返回 None。"""
    try:
        inv = float(inv_kw)
        cap = float(capacity_kw)
    except (TypeError, ValueError):
        return None
    if inv <= 0:
        return None
    return cap / inv


def loss_waterfall(theoretical_kwh: float, losses: dict | None = None,
                   temp_factor: float = 1.0,
                   clipping_ratio: float = 0.0,
                   system_loss: bool = False) -> dict:
    """系统损失拆解（瀑布图数据）。

    theoretical_kwh 为「温度前」的理论发电量（= 容量 × 辐照/1000 累计）。
    依次扣减：温度 → 灰尘 → 线损 → 逆变器 → 失配 → 可用率 → 系统效率PR → 限发。

    system_loss=True 时进入「与实算对账」模式：线损/逆变器/失配/可用率清零
    （这几项的综合效果由「系统效率PR」一项代表），配合调用方传入
    losses={"pr": 1-PR, "soiling": 灰尘率}，可使 final_kwh 精确等于
    光储实算的年发电量，避免「图与摘要对不上账」。

    返回：
      steps : [{key,label,pct,loss_kwh,remain_kwh}]，按扣减顺序
      final_kwh : 最终可用电量
      total_loss_kwh : 总损失电量
      total_loss_pct : 总损失比例
    """
    l = dict(DEFAULT_LOSSES)
    if losses:
        l.update({k: v for k, v in losses.items() if k in l})
    # 与实算对账模式：PR 已包含线损/逆变器/失配/可用率的综合损失，
    # 这几项不能重复扣，统一清零（由「系统效率PR」一项代表）。
    if system_loss:
        for k in ("wiring", "inverter", "mismatch", "availability"):
            l[k] = 0.0
    # 温度与限发用实测值覆盖
    l["temp"] = max(0.0, min(1.0, 1.0 - float(temp_factor)))
    l["clipping"] = max(0.0, min(1.0, float(clipping_ratio)))

    order = ["temp", "soiling", "wiring", "inverter", "mismatch",
             "availability", "pr", "clipping"]
    remain = max(0.0, float(theoretical_kwh))
    start = remain
    steps = []
    for key in order:
        pct = max(0.0, min(1.0, float(l.get(key, 0.0))))
        loss = remain * pct
        steps.append({
            "key": key,
            "label": LOSS_LABELS.get(key, key),
            "pct": pct,
            "loss_kwh": loss,
            "remain_kwh": remain - loss,
        })
        remain -= loss
    return {
        "steps": steps,
        "initial_kwh": start,
        "final_kwh": remain,
        "total_loss_kwh": start - remain,
        "total_loss_pct": ((start - remain) / start) if start > 0 else 0.0,
    }