"""preset_store.py —— 本地预设库的读写与默认值。

预设在 src/presets.json（打包后为用户数据目录下的 presets.json）中持久化，
结构见 DEFAULT_PRESETS / save()。本模块只做「读写 + 安全归一化」，
不放任何 UI 或财务计算，便于单元测试与复用。

参数保存范围（不含项目名称）：
    装机容量 / 等效满发小时 / 系统效率 PR / 首年衰减率 / 后续年衰减率
    / 上网电价 / 总投资 / 年运维成本 / 测算年限
"""
from __future__ import annotations

import json
from pathlib import Path

# 预设里保存的参数键（顺序即展示/校验顺序）；刻意不含 name（项目名称）
PRESET_KEYS = ("capacity", "hours", "pr", "d1", "d2",
               "price", "investment", "opex", "years")

# 内置默认预设：与主界面原先写死的两组场景保持一致
DEFAULT_PRESETS: list[dict] = [
    {
        "name": "户用光伏典型场景",
        "params": {
            "capacity": 10, "hours": 1200, "pr": 0.80, "d1": 2, "d2": 0.55,
            "price": 0.55, "investment": 35000, "opex": 300, "years": 25,
        },
    },
    {
        "name": "工商业典型场景",
        "params": {
            "capacity": 1000, "hours": 1100, "pr": 0.82, "d1": 2, "d2": 0.60,
            "price": 0.60, "investment": 3500000, "opex": 35000, "years": 25,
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
        "price": _safe_float(raw.get("price"), 0.5, 0.1, 1.5),
        "investment": _safe_float(raw.get("investment"), 100000.0, 0.0001, 5e8),
        "opex": _safe_float(raw.get("opex"), 2000.0, 0, 1e7),
        "years": int(round(_safe_float(raw.get("years"), 25.0, 1, 30))),
    }
    return p


def _normalize_preset(item: dict) -> dict | None:
    """把原始条目规整为 {name, params}；名称为空则丢弃该条。"""
    if not isinstance(item, dict):
        return None
    name = str(item.get("name", "")).strip()
    if not name:
        return None
    params = sanitize_params(item.get("params") or item.get("data") or {})
    return {"name": name, "params": params}


def defaults() -> list[dict]:
    """返回内置默认预设的深拷贝（避免调用方意外改动常量）。"""
    return [{"name": d["name"], "params": dict(d["params"])} for d in DEFAULT_PRESETS]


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
            return {"name": it["name"], "params": dict(it["params"])}
    return None
