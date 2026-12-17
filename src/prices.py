# prices.py
# 电价数据访问层：数据唯一来源为同目录下的 pricing_data.json。
#
# 结构（v2）：省 -> {
#   coal_benchmark: 燃煤发电基准价(元/kWh, 含税, 上网侧) 或 None,
#   user_price:     用户侧购电价 或 None（暂无）,
#   renewable_mech: 新能源机制电价 或 None（暂无）,
#   source: 数据来源, needs_review: 是否待核, note: 备注,
#   cities: [地级市…],
#   city_price: {市: 价}  # 仅河北/内蒙等"按电网分区"的省份存在，覆盖 coal_benchmark
# }
# 本模块只负责“读取”，不含任何硬编码电价数值，保证数据与 UI 解耦。
import json
import sys
from pathlib import Path


def _resource_path(filename: str) -> Path:
    """兼容开发环境与 PyInstaller 打包后的资源路径。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "src" / filename
    return Path(__file__).parent / filename


_DATA_PATH = _resource_path("pricing_data.json")

# 下拉框占位项
PROVINCE_PLACEHOLDER = "（未选择省份）"
CITY_PLACEHOLDER = "（未选择城市）"

_cache: dict | None = None


def _load() -> dict:
    global _cache
    if _cache is None:
        with _DATA_PATH.open("r", encoding="utf-8") as f:
            _cache = json.load(f)
    return _cache


def province_names() -> list[str]:
    """所有省份（按 json 顺序）。"""
    return list(_load().keys())


def city_names(province: str) -> list[str]:
    """某省下的城市列表；省份不存在返回空列表。"""
    entry = _load().get(province)
    if not entry:
        return []
    return list(entry.get("cities") or [])


def province_price(province: str) -> float | None:
    """取该省省级燃煤基准价（上网侧）；无该省/无值返回 None。

    河北/内蒙古等按电网拆分、省级无单一价时返回 None（请用 get_price 按城市取）。
    """
    entry = _load().get(province)
    if not entry:
        return None
    return entry.get("coal_benchmark")


def province_meta(province: str) -> dict | None:
    """返回该省元信息（来源/是否待核/备注），供 UI 提示。"""
    entry = _load().get(province)
    if not entry:
        return None
    return {
        "source": entry.get("source"),
        "needs_review": bool(entry.get("needs_review")),
        "note": entry.get("note") or "",
    }


def get_price(province: str, city: str | None = None) -> float | None:
    """取电价（上网侧燃煤基准价）。

    优先：该省 city_price 中该市的价格（河北冀北/冀南、蒙东/蒙西）；
    否则：该省 coal_benchmark（同省各市共用）。
    省份不存在返回 None；城市可为 None（只按省取价）。
    """
    entry = _load().get(province)
    if not entry:
        return None
    city_price = entry.get("city_price")
    if city and city_price and city in city_price:
        return city_price[city]
    return entry.get("coal_benchmark")
