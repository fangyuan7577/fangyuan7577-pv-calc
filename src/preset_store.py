"""preset_store.py —— 本地预设库的读写与默认值。

预设在 src/presets.json（打包后为用户数据目录下的 presets.json）中持久化，
结构见 DEFAULT_PRESETS / save()。本模块只做「读写 + 安全归一化」，
不放任何 UI 或财务计算，便于单元测试与复用。

参数保存范围（不含项目名称）：
    主参数：装机容量 / 等效满发小时 / 系统效率 PR / 首年衰减率 / 后续年衰减率
            / 上网电价 / 总投资 / 年运维成本 / 测算年限
    储能与模拟扩展参数（可选，旧预设缺失时自动补默认）：
            电池容量/功率/充放电效率/SOC 上下限/电池单价/循环寿命，
            日用电量/负荷模板/分时电价/峰谷时段/自定义负荷
"""
from __future__ import annotations

import json
from pathlib import Path

# 预设里保存的参数键（顺序即展示/校验顺序）；刻意不含 name（项目名称）
PRESET_KEYS = ("capacity", "hours", "pr", "d1", "d2",
               "price", "investment", "opex", "years")

# 储能配置 + 光储模拟参数的键（与主参数分开存放，兼容旧预设）
STORAGE_KEYS = (
    "batt_enabled", "batt_cap", "batt_pw", "eff_c", "eff_d",
    "soc_min", "soc_max", "batt_cost", "batt_cycles",
    "daily_kwh", "load_profile", "load_custom", "load_scale",
    "peak_price", "flat_price", "valley_price", "feedin_price",
    "peak_hours", "valley_hours",
)

# 太阳能资源区参考（等效满发小时，年）：用于默认预设与"等效小时超出本区常见范围"提示。
# 数值为售前经验区间（非精确资源评估），仅供快速筛选参考。
#   一类（西北高辐照）≈1500–1800h；二类≈1300–1500h；三类≈1100–1300h；四类（川渝黔）≈900–1100h
RESOURCE_ZONES: list[dict] = [
    {"name": "一类资源区（西北）", "hours_lo": 1500, "hours_hi": 1800},
    {"name": "二类资源区（华北/东北）", "hours_lo": 1300, "hours_hi": 1500},
    {"name": "三类资源区（华东/华南）", "hours_lo": 1100, "hours_hi": 1300},
    {"name": "四类资源区（川渝黔）", "hours_lo": 900, "hours_hi": 1100},
]

# 省 → (资源区序号 0–3, 推荐等效满发小时)。数值为售前经验值，非精确资源评估，
# 仅用于「按地区快速套参数」给出可微调的起点，减少销售乱填。
# 约定：某项 hours 必须落在其资源区 [hours_lo, hours_hi] 内（见 test_advisories 自洽校验）。
PROVINCE_PROFILE: dict[str, tuple[int, int]] = {
    # 一类（西北高辐照，1500–1800）
    "甘肃省": (0, 1600), "青海省": (0, 1650), "宁夏回族自治区": (0, 1600),
    "新疆维吾尔自治区": (0, 1600), "内蒙古自治区": (0, 1550),
    # 二类（华北/东北，1300–1500）
    "山东省": (1, 1350), "河北省": (1, 1400), "山西省": (1, 1400),
    "辽宁省": (1, 1400), "吉林省": (1, 1380), "黑龙江省": (1, 1350),
    "北京市": (1, 1350), "天津市": (1, 1350), "河南省": (1, 1300),
    # 三类（华东/华南，1100–1300）
    "江苏省": (2, 1200), "浙江省": (2, 1150), "安徽省": (2, 1180),
    "福建省": (2, 1150), "广东省": (2, 1150), "上海市": (2, 1150),
    "湖北省": (2, 1150), "湖南省": (2, 1150), "江西省": (2, 1120),
    "云南省": (2, 1200), "陕西省": (2, 1250), "海南省": (2, 1250),
    # 四类（川渝黔等弱辐照，900–1100）
    "四川省": (3, 1000), "重庆市": (3, 1000), "贵州省": (3, 1000),
    "广西壮族自治区": (3, 1050),
}


def province_profile(province: str) -> dict | None:
    """按省份返回地区模板：{zone_name, hours, price}。

    - hours 取该省推荐等效满发小时；
    - price 取该省首个城市参考电价（prices.py，失败则 None）；
    - 省份未知返回 None。
    """
    info = PROVINCE_PROFILE.get((province or "").strip())
    if not info:
        return None
    zi, hours = info
    zone_name = RESOURCE_ZONES[zi]["name"] if 0 <= zi < len(RESOURCE_ZONES) else ""
    price = None
    try:
        import prices
        cities = prices.city_names(province)
        if cities:
            price = prices.get_price(province, cities[0])
    except Exception:
        price = None
    return {"zone_name": zone_name, "hours": hours, "price": price}

# 内置默认预设：「行业 × 地区」矩阵，尽量给出贴近实际的初始值，减少销售乱填导致失真。
# 电价以各省参考电价（prices.py / pricing_data.json）为锚，容量/小时按行业与资源区取典型值。
DEFAULT_PRESETS: list[dict] = [
    {
        "name": "户用·华东（浙江）",
        "params": {
            "capacity": 10, "hours": 1150, "pr": 0.80, "d1": 2, "d2": 0.55,
            "price": 0.4153, "investment": 35000, "opex": 300, "years": 25,
        },
    },
    {
        "name": "户用·华南（广东）",
        "params": {
            "capacity": 12, "hours": 1150, "pr": 0.80, "d1": 2, "d2": 0.55,
            "price": 0.4530, "investment": 42000, "opex": 360, "years": 25,
        },
    },
    {
        "name": "工商业·华东（江苏）",
        "params": {
            "capacity": 1000, "hours": 1200, "pr": 0.82, "d1": 2, "d2": 0.60,
            "price": 0.3910, "investment": 3500000, "opex": 35000, "years": 25,
        },
    },
    {
        "name": "工商业·华北（山东）",
        "params": {
            "capacity": 1000, "hours": 1350, "pr": 0.82, "d1": 2, "d2": 0.60,
            "price": 0.3949, "investment": 3500000, "opex": 35000, "years": 25,
        },
    },
    {
        "name": "工商业·西北（甘肃）",
        "params": {
            "capacity": 1000, "hours": 1600, "pr": 0.83, "d1": 2, "d2": 0.60,
            "price": 0.3078, "investment": 3400000, "opex": 35000, "years": 25,
        },
    },
    {
        "name": "工商业·华北（河北）",
        "params": {
            "capacity": 1000, "hours": 1400, "pr": 0.82, "d1": 2, "d2": 0.60,
            "price": 0.3644, "investment": 3450000, "opex": 35000, "years": 25,
        },
    },
    {
        "name": "工商业·西南（四川）",
        "params": {
            "capacity": 1000, "hours": 1000, "pr": 0.81, "d1": 2, "d2": 0.60,
            "price": 0.4012, "investment": 3550000, "opex": 35000, "years": 25,
        },
    },
]

_FILE_VERSION = 1


def _safe_float(value, default, lo=None, hi=None):
    """把输入安全转成 float；非法/空值返回 default，并可夹到 [lo, hi]。"""
    try:
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        v = float(value)
    except (TypeError, ValueError):
        return default
    if lo is not None and v < lo:
        v = lo
    if hi is not None and v > hi:
        v = hi
    return v


def sanitize_params(raw: dict) -> dict:
    """把任意来源的参数归一化成合法的预设参数 dict（缺项/非法自动兜底）。

    只保留 PRESET_KEYS；years 取整并夹到 1~30；其余按合理区间兜底，
    保证应用预设时不会把非法值直接塞进输入框。
    """
    raw = raw or {}
    p = {
        "capacity": _safe_float(raw.get("capacity"), 50.0, 0.5, 50000),
        "hours": _safe_float(raw.get("hours"), 1200.0, 800, 2600),
        "pr": _safe_float(raw.get("pr"), 0.80, 0.60, 0.95),
        "d1": _safe_float(raw.get("d1"), 2.0, 0, 10),
        "d2": _safe_float(raw.get("d2"), 0.55, 0, 5),
        "price": _safe_float(raw.get("price"), 0.5, 0.1, 10.0),
        "investment": _safe_float(raw.get("investment"), 100000.0, 0.0001, 5e8),
        "opex": _safe_float(raw.get("opex"), 2000.0, 0, 1e7),
        "years": int(round(_safe_float(raw.get("years"), 25.0, 1, 30))),
    }
    return p


def _normalize_preset(item: dict) -> dict | None:
    """把原始条目规整为 {name, params, storage}；名称为空则丢弃该条。"""
    if not isinstance(item, dict):
        return None
    name = str(item.get("name", "")).strip()
    if not name:
        return None
    params = sanitize_params(item.get("params") or item.get("data") or {})
    storage = sanitize_storage(item.get("storage") or {})
    return {"name": name, "params": params, "storage": storage}


def sanitize_storage(raw: dict) -> dict:
    """把储能/模拟参数归一化；缺项一律回默认，保证应用预设不会填入非法值。

    全部从原始 dict 取，缺项用与界面一致的默认值兜底。
    """
    raw = raw or {}

    def num(key, default, lo, hi):
        return _safe_float(raw.get(key), default, lo, hi)

    prof = raw.get("load_profile")
    prof = prof if isinstance(prof, str) and prof.strip() else "工商业双峰"
    custom = raw.get("load_custom")
    custom = custom if isinstance(custom, str) else ""
    return {
        "batt_enabled": bool(raw.get("batt_enabled", True)),
        "batt_cap": num("batt_cap", 100.0, 0, 1e6),
        "batt_pw": num("batt_pw", 50.0, 0, 1e6),
        "eff_c": num("eff_c", 0.95, 0.5, 1.0),
        "eff_d": num("eff_d", 0.95, 0.5, 1.0),
        "soc_min": num("soc_min", 0.10, 0, 1),
        "soc_max": num("soc_max", 0.90, 0, 1),
        "batt_cost": num("batt_cost", 1000.0, 0, 10000),
        "batt_cycles": num("batt_cycles", 6000.0, 100, 20000),
        "daily_kwh": num("daily_kwh", 240.0, 1, 1e6),
        "load_profile": prof,
        "load_custom": custom,
        "load_scale": num("load_scale", 1.0, 0.1, 5.0),
        "peak_price": num("peak_price", 1.20, 0, 10),
        "flat_price": num("flat_price", 0.70, 0, 10),
        "valley_price": num("valley_price", 0.35, 0, 10),
        "feedin_price": num("feedin_price", 0.35, 0, 10),
        "peak_hours": _norm_hours(raw.get("peak_hours"),
                                  [8, 9, 10, 11, 17, 18, 19, 20]),
        "valley_hours": _norm_hours(raw.get("valley_hours"),
                                    [0, 1, 2, 3, 4, 5, 23]),
    }


def _norm_hours(value, default: list[int]) -> list[int]:
    """把时段输入规整成 0~23 的去重升序列表；支持 "8,9" 字符串或列表。"""
    try:
        if isinstance(value, str):
            parts = [int(x.strip()) for x in value.replace("，", ",").split(",")
                     if x.strip() != ""]
        elif isinstance(value, (list, tuple)):
            parts = [int(x) for x in value]
        else:
            return list(default)
        out = sorted({h for h in parts if 0 <= h <= 23})
        return out if out else list(default)
    except Exception:
        return list(default)


def defaults() -> list[dict]:
    """返回内置默认预设的深拷贝（避免调用方意外改动常量）。"""
    out = []
    for d in DEFAULT_PRESETS:
        out.append({"name": d["name"],
                    "params": dict(d["params"]),
                    "storage": sanitize_storage({})})
    return out


def load(path: str | Path) -> list[dict]:
    """读取预设库。

    - 文件不存在：自动创建并写入内置默认预设，返回默认列表；
    - JSON 损坏 / 结构异常：回退内置默认预设（并在可能时覆盖修复文件），不抛异常；
    - 文件为空或没有任何合法条目：同样回退默认。
    """
    p = Path(path)
    if not p.exists():
        data = defaults()
        try:
            save(p, data)
        except Exception:
            pass
        return data
    try:
        content = p.read_text(encoding="utf-8")
        obj = json.loads(content)
    except Exception:
        # 损坏：回退默认，并尽量用默认覆盖修复（失败也不影响返回）
        data = defaults()
        try:
            save(p, data)
        except Exception:
            pass
        return data

    # 兼容两种结构：{"presets": [...]} 或直接 [...] 
    items = obj.get("presets") if isinstance(obj, dict) else obj
    if not isinstance(items, list):
        data = defaults()
        try:
            save(p, data)
        except Exception:
            pass
        return data

    presets = []
    for it in items:
        n = _normalize_preset(it)
        if n is not None:
            presets.append(n)
    if not presets:
        data = defaults()
        try:
            save(p, data)
        except Exception:
            pass
        return data
    return presets


def save(path: str | Path, presets: list[dict]) -> Path:
    """把预设列表写回 JSON（UTF-8，缩进 2）。只保留合法条目与 PRESET_KEYS。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = []
    for it in presets:
        n = _normalize_preset(it)
        if n is not None:
            clean.append(n)
    obj = {"version": _FILE_VERSION, "presets": clean}
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def find(presets: list[dict], name: str) -> dict | None:
    """按名称查找预设（返回其副本），找不到返回 None。"""
    name = (name or "").strip()
    for it in presets:
        if it.get("name") == name:
            return {"name": it["name"], "params": dict(it["params"]),
                    "storage": dict(it.get("storage") or sanitize_storage({}))}
    return None
