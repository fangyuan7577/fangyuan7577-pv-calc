# test_preset_store.py —— preset_store.py（预设库读写 / 归一化 / 容错）单元测试
#
# 覆盖目标（v4.1 扩展了储能参数，此前零测试）：
#   - sanitize_params：缺项兜底、区间夹取、years 取整
#   - sanitize_storage：储能与分时参数归一化、时段字符串/列表解析
#   - load / save 往返：结构稳定、未知字段被剥离、名称为空的条目被丢弃
#   - 容错：文件不存在自动建默认、JSON 损坏回退、空列表回退
#   - defaults 深拷贝：调用方改动不污染模块常量
import json

import pytest

import preset_store
from preset_store import (
    DEFAULT_PRESETS, PRESET_KEYS, STORAGE_KEYS,
    _norm_hours, _safe_float, defaults, find, load, sanitize_params,
    sanitize_storage, save,
)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "presets.json"


# ---------------- _safe_float ----------------
def test_safe_float_valid():
    assert _safe_float("1.5", 0.0) == pytest.approx(1.5)


def test_safe_float_none_and_empty_string():
    assert _safe_float(None, 9.0) == 9.0
    assert _safe_float("", 9.0) == 9.0
    assert _safe_float("   ", 9.0) == 9.0


def test_safe_float_invalid_string():
    assert _safe_float("abc", 9.0) == 9.0


def test_safe_float_clamps_low_and_high():
    assert _safe_float(-5.0, 0.0, lo=0.0) == 0.0
    assert _safe_float(100.0, 0.0, hi=10.0) == 10.0


# ---------------- sanitize_params ----------------
def test_sanitize_params_fills_defaults():
    p = sanitize_params({})
    assert set(p) == set(PRESET_KEYS)
    assert p["capacity"] == pytest.approx(50.0)
    assert p["years"] == 25


def test_sanitize_params_keeps_valid_values():
    raw = {"capacity": 12.5, "hours": 1300, "pr": 0.85, "d1": 1.5,
           "d2": 0.6, "price": 0.58, "investment": 40000,
           "opex": 500, "years": 20}
    p = sanitize_params(raw)
    for k, v in raw.items():
        assert p[k] == pytest.approx(v), k


def test_sanitize_params_clamps_out_of_range():
    p = sanitize_params({"capacity": 999999, "hours": 5000, "pr": 3.0,
                         "price": 100, "years": 99})
    assert p["capacity"] <= 50000
    assert p["hours"] <= 2600
    assert p["pr"] <= 0.95
    assert p["price"] <= 10.0
    assert p["years"] <= 30


def test_sanitize_params_clamps_low_side():
    p = sanitize_params({"capacity": -10, "hours": 0, "pr": 0.0, "price": 0})
    assert p["capacity"] >= 0.5
    assert p["hours"] >= 800
    assert p["pr"] >= 0.60
    assert p["price"] >= 0.1


def test_sanitize_params_years_rounded_to_int():
    p = sanitize_params({"years": 20.6})
    assert isinstance(p["years"], int)
    assert p["years"] == 21


def test_sanitize_params_years_min_one():
    p = sanitize_params({"years": 0.2})
    assert p["years"] == 1


def test_sanitize_params_drops_unknown_keys():
    p = sanitize_params({"capacity": 10, "totally_unknown": 123, "name": "x"})
    assert "totally_unknown" not in p
    assert "name" not in p          # 名称不进 params
    assert set(p) == set(PRESET_KEYS)


def test_sanitize_params_handles_none():
    assert set(sanitize_params(None)) == set(PRESET_KEYS)


# ---------------- sanitize_storage ----------------
def test_sanitize_storage_fills_defaults():
    st = sanitize_storage({})
    assert set(st) == set(STORAGE_KEYS)
    assert st["batt_enabled"] is True
    assert st["eff_c"] == pytest.approx(0.95)
    assert st["soc_min"] == pytest.approx(0.10)
    assert st["soc_max"] == pytest.approx(0.90)


def test_sanitize_storage_keeps_valid_values():
    raw = {"batt_cap": 200, "batt_pw": 80, "eff_c": 0.97, "eff_d": 0.96,
           "soc_min": 0.05, "soc_max": 0.95, "daily_kwh": 500,
           "load_scale": 1.2, "peak_price": 1.5}
    st = sanitize_storage(raw)
    for k, v in raw.items():
        assert st[k] == pytest.approx(v), k


def test_sanitize_storage_clamps_efficiency():
    st = sanitize_storage({"eff_c": 5.0, "eff_d": -1.0})
    assert 0.5 <= st["eff_c"] <= 1.0
    assert 0.5 <= st["eff_d"] <= 1.0


def test_sanitize_storage_clamps_soc():
    st = sanitize_storage({"soc_min": -1, "soc_max": 2})
    assert 0 <= st["soc_min"] <= 1
    assert 0 <= st["soc_max"] <= 1


def test_sanitize_storage_bool_flag():
    assert sanitize_storage({"batt_enabled": False})["batt_enabled"] is False
    assert sanitize_storage({})["batt_enabled"] is True


def test_sanitize_storage_invalid_profile_falls_back():
    st = sanitize_storage({"load_profile": 123})
    assert st["load_profile"] == "工商业双峰"


def test_sanitize_storage_valid_profile_kept():
    st = sanitize_storage({"load_profile": "户用晚高峰"})
    assert st["load_profile"] == "户用晚高峰"


def test_sanitize_storage_custom_profile_string_only():
    assert sanitize_storage({"load_custom": 123})["load_custom"] == ""
    assert sanitize_storage({"load_custom": "1,2,3"})["load_custom"] == "1,2,3"


def test_sanitize_storage_drops_unknown_keys():
    st = sanitize_storage({"batt_cap": 100, "whatever": 1})
    assert "whatever" not in st
    assert set(st) == set(STORAGE_KEYS)


def test_sanitize_storage_handles_none():
    assert set(sanitize_storage(None)) == set(STORAGE_KEYS)


# ---------------- 时段解析 ----------------
def test_norm_hours_from_comma_string():
    assert _norm_hours("8,9,17", [0]) == [8, 9, 17]


def test_norm_hours_supports_chinese_comma():
    assert _norm_hours("8，9", [0]) == [8, 9]


def test_norm_hours_dedupes_and_sorts():
    assert _norm_hours("20,8,9,8", []) == [8, 9, 20]


def test_norm_hours_filters_out_of_range():
    assert _norm_hours([-1, 0, 23, 24, 99], []) == [0, 23]


def test_norm_hours_from_list_or_tuple():
    assert _norm_hours([5, 6], []) == [5, 6]
    assert _norm_hours((5, 6), []) == [5, 6]


def test_norm_hours_empty_returns_default():
    assert _norm_hours("", [1, 2]) == [1, 2]
    assert _norm_hours([], [1, 2]) == [1, 2]
    assert _norm_hours(None, [1, 2]) == [1, 2]


def test_norm_hours_garbage_returns_default():
    assert _norm_hours("abc", [3]) == [3]
    assert _norm_hours(object(), [3]) == [3]


# ---------------- defaults 深拷贝 ----------------
def test_defaults_returns_two_presets():
    d = defaults()
    assert len(d) == len(DEFAULT_PRESETS)


def test_defaults_is_deep_copy():
    d = defaults()
    d[0]["params"]["capacity"] = 99999
    d[0]["name"] = "改过了"
    fresh = defaults()
    assert fresh[0]["params"]["capacity"] != 99999
    assert fresh[0]["name"] != "改过了"


def test_defaults_includes_storage_block():
    for item in defaults():
        assert set(item) == {"name", "params", "storage"}
        assert set(item["storage"]) == set(STORAGE_KEYS)


def test_default_presets_have_required_keys():
    for d in DEFAULT_PRESETS:
        assert set(d["params"]) == set(PRESET_KEYS), d["name"]


# ---------------- 读写往返 ----------------
def test_save_creates_file_and_structure(path):
    save(path, defaults())
    assert path.exists()
    obj = json.loads(path.read_text(encoding="utf-8"))
    assert obj["version"] == preset_store._FILE_VERSION
    assert isinstance(obj["presets"], list)


def test_save_roundtrip(path):
    src = defaults()
    save(path, src)
    back = load(path)
    assert [p["name"] for p in back] == [p["name"] for p in src]
    assert back[0]["params"]["capacity"] == pytest.approx(
        src[0]["params"]["capacity"])


def test_save_strips_unknown_fields(path):
    save(path, [{"name": "x", "params": {"capacity": 10, "zzz": 1},
                 "storage": {"unknown": 2}, "extra": 3}])
    back = load(path)
    assert set(back[0]["params"]) == set(PRESET_KEYS)
    assert set(back[0]["storage"]) == set(STORAGE_KEYS)
    assert "extra" not in back[0]


def test_save_drops_entries_without_name(path):
    save(path, [{"name": "", "params": {"capacity": 10}},
                {"name": "有效", "params": {"capacity": 20}},
                {"params": {"capacity": 30}}])
    back = load(path)
    assert [p["name"] for p in back] == ["有效"]


def test_save_creates_parent_directory(tmp_path):
    nested = tmp_path / "a" / "b" / "presets.json"
    save(nested, defaults())
    assert nested.exists()


def test_save_writes_utf8_chinese(path):
    save(path, [{"name": "中文名称测试", "params": {"capacity": 10}}])
    raw = path.read_bytes()
    assert "中文名称测试".encode("utf-8") in raw


def test_save_accepts_legacy_data_key(path):
    """兼容旧结构：params 缺失时回退读 data 键。"""
    save(path, [{"name": "旧格式", "data": {"capacity": 42}}])
    back = load(path)
    assert back[0]["params"]["capacity"] == pytest.approx(42)


# ---------------- 容错 ----------------
def test_load_missing_file_creates_defaults(path):
    assert not path.exists()
    back = load(path)
    assert len(back) == len(DEFAULT_PRESETS)
    assert path.exists()


def test_load_corrupt_json_falls_back(path):
    path.write_text("{ this is not json", encoding="utf-8")
    back = load(path)
    assert len(back) == len(DEFAULT_PRESETS)


def test_load_corrupt_json_repairs_file(path):
    path.write_text("{ broken", encoding="utf-8")
    load(path)
    obj = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(obj["presets"], list)


def test_load_empty_presets_falls_back(path):
    path.write_text('{"version": 1, "presets": []}', encoding="utf-8")
    back = load(path)
    assert len(back) == len(DEFAULT_PRESETS)


def test_load_non_list_structure_falls_back(path):
    path.write_text('{"version": 1, "presets": "oops"}', encoding="utf-8")
    back = load(path)
    assert len(back) == len(DEFAULT_PRESETS)


def test_load_bare_list_format(path):
    """兼容直接是数组的旧文件。"""
    path.write_text(json.dumps([{"name": "裸数组", "params": {"capacity": 7}}],
                               ensure_ascii=False), encoding="utf-8")
    back = load(path)
    assert [p["name"] for p in back] == ["裸数组"]


def test_load_skips_invalid_items_but_keeps_valid(path):
    path.write_text(json.dumps({"presets": [
        {"name": "好的", "params": {"capacity": 10}},
        {"name": "", "params": {}},
        "not-a-dict",
    ]}, ensure_ascii=False), encoding="utf-8")
    back = load(path)
    assert [p["name"] for p in back] == ["好的"]


# ---------------- find ----------------
def test_find_returns_copy():
    items = defaults()
    hit = find(items, items[0]["name"])
    assert hit is not None
    assert hit["name"] == items[0]["name"]
    hit["params"]["capacity"] = 12345
    assert items[0]["params"]["capacity"] != 12345


def test_find_missing_returns_none():
    assert find(defaults(), "不存在的预设") is None


def test_find_strips_whitespace():
    items = defaults()
    assert find(items, "  " + items[0]["name"] + "  ") is not None


def test_find_none_name_returns_none():
    assert find(defaults(), None) is None


def test_find_fills_storage_when_missing():
    items = [{"name": "无储能段", "params": sanitize_params({})}]
    hit = find(items, "无储能段")
    assert hit is not None
    assert set(hit["storage"]) == set(STORAGE_KEYS)


def test_module_has_no_qt_dependency():
    import io
    src = io.open(preset_store.__file__, encoding="utf-8").read()
    assert "PySide6" not in src