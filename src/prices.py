# prices.py
# 电价数据访问层：数据唯一来源为同目录下的 pricing_data.json（省 -> {市: 电价}）。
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
    data = _load()
    return list(data.get(province, {}).keys())


def get_price(province: str, city: str) -> float | None:
    """取“省-市”对应的工商业参考电价；省份/城市不存在返回 None。"""
    data = _load()
    return data.get(province, {}).get(city)
