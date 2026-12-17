# test_batch_excel.py —— batch_excel.py（模板 / 导入 / 批量计算 / 汇总导出）单元测试
#
# 覆盖目标（Excel 批量链路，此前零测试）：
#   - 模板生成：表头列顺序、说明页、示例行
#   - _to_float：数字/字符串/带单位文本/空值
#   - _build_params：必填校验、投资与运维的自动估算兜底、PR/衰减率默认值
#   - read_rows：按表头文字映射（列顺序打乱也能对）、无表头按位置、错误行记录
#   - read_csv_rows：多编码（UTF-8/BOM/GBK）与别名列
#   - export_summary：汇总表写入与「无解」文本
#   - batch_compute：复用 calculator，不另造公式
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

import batch_excel
from batch_excel import (
    SUMMARY_HEADERS, TEMPLATE_COLUMNS, _build_params, _looks_like_header,
    _match_header, _norm_header, _to_float, batch_compute, export_summary,
    export_template, read_csv_rows, read_rows,
)
from calculator import (
    DEFAULT_OPEX_PER_KW_YEAR, DEFAULT_UNIT_PRICE_PER_W,
    estimate_investment, estimate_opex,
)


@pytest.fixture
def xlsx(tmp_path):
    return tmp_path / "batch.xlsx"


def _write_sheet(path, rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


# ---------------- 模板生成 ----------------
def test_export_template_creates_file(xlsx):
    out = export_template(xlsx)
    assert Path(out).exists()


def test_export_template_headers_match_columns(xlsx):
    out = export_template(xlsx)
    wb = load_workbook(out, read_only=True)
    ws = wb[wb.sheetnames[0]]
    headers = [c for c in next(ws.iter_rows(values_only=True))]
    assert headers == [h for h, _ in TEMPLATE_COLUMNS]


def test_export_template_has_example_row(xlsx):
    out = export_template(xlsx)
    wb = load_workbook(out, read_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    assert len(rows) >= 2
    assert rows[1][0]        # 示例客户名非空
    assert rows[1][1] > 0    # 容量


def test_export_template_has_note_sheet(xlsx):
    out = export_template(xlsx)
    wb = load_workbook(out, read_only=True)
    assert "填写说明" in wb.sheetnames


def test_export_template_example_uses_estimate_helpers(xlsx):
    """示例行的投资/运维应来自 calculator 的估算函数，而非硬编码。"""
    out = export_template(xlsx)
    wb = load_workbook(out, read_only=True)
    ws = wb[wb.sheetnames[0]]
    row = list(ws.iter_rows(values_only=True))[1]
    cap = row[1]
    assert row[4] == pytest.approx(estimate_investment(cap, DEFAULT_UNIT_PRICE_PER_W))
    assert row[5] == pytest.approx(estimate_opex(cap, DEFAULT_OPEX_PER_KW_YEAR))


def test_export_template_creates_parent_dir(tmp_path):
    nested = tmp_path / "x" / "y" / "t.xlsx"
    export_template(nested)
    assert nested.exists()


def test_template_columns_unique_names():
    names = [h for h, _ in TEMPLATE_COLUMNS]
    assert len(names) == len(set(names))


def test_template_column_fields():
    assert [f for _, f in TEMPLATE_COLUMNS] == [
        "name", "capacity", "hours", "price", "investment", "opex", "years"]


# ---------------- _to_float ----------------
def test_to_float_number():
    assert _to_float(3.5) == pytest.approx(3.5)
    assert _to_float(10) == pytest.approx(10.0)


def test_to_float_numeric_string():
    assert _to_float("  2.5  ") == pytest.approx(2.5)


def test_to_float_string_with_unit_suffix():
    assert _to_float("0.55元/kWh") == pytest.approx(0.55)


def test_to_float_empty_returns_default():
    assert _to_float(None, 1.0) == 1.0
    assert _to_float("", 2.0) == 2.0
    assert _to_float("   ", 3.0) == 3.0


def test_to_float_garbage_returns_default():
    assert _to_float("abc", 9.0) == 9.0
    assert _to_float(None) is None


# ---------------- _build_params ----------------
def test_build_params_ok():
    p = _build_params("张三", 10, 1200, 0.55, 35000, 300, 25)
    assert p["name"] == "张三"
    assert p["capacity"] == pytest.approx(10)
    assert p["years"] == 25


def test_build_params_defaults_pr_and_decay():
    p = _build_params("张三", 10, 1200, 0.55, 35000, 300, 25)
    assert p["pr"] == pytest.approx(0.80)
    assert p["d1"] == pytest.approx(2.0)
    assert p["d2"] == pytest.approx(0.55)


def test_build_params_uses_given_pr_and_decay():
    p = _build_params("张三", 10, 1200, 0.55, 35000, 300, 25,
                      pr=0.86, d1=1.2, d2=0.4)
    assert p["pr"] == pytest.approx(0.86)
    assert p["d1"] == pytest.approx(1.2)
    assert p["d2"] == pytest.approx(0.4)


def test_build_params_estimates_missing_investment():
    p = _build_params("张三", 10, 1200, 0.55, None, 300, 25)
    assert p["investment"] == pytest.approx(
        estimate_investment(10, DEFAULT_UNIT_PRICE_PER_W))


def test_build_params_estimates_missing_opex():
    p = _build_params("张三", 10, 1200, 0.55, 35000, None, 25)
    assert p["opex"] == pytest.approx(
        estimate_opex(10, DEFAULT_OPEX_PER_KW_YEAR))


def test_build_params_negative_opex_treated_as_missing():
    p = _build_params("张三", 10, 1200, 0.55, 35000, -100, 25)
    assert p["opex"] == pytest.approx(
        estimate_opex(10, DEFAULT_OPEX_PER_KW_YEAR))


@pytest.mark.parametrize("name,cap,hrs,pri", [
    ("", 10, 1200, 0.55),          # 无名称
    (None, 10, 1200, 0.55),
    ("张三", 0, 1200, 0.55),       # 容量 <= 0
    ("张三", -1, 1200, 0.55),
    ("张三", 10, 0, 0.55),         # 小时 <= 0
    ("张三", 10, 1200, 0),         # 电价 <= 0
    ("张三", None, 1200, 0.55),    # 缺容量
    ("张三", 10, None, 0.55),
    ("张三", 10, 1200, None),
])
def test_build_params_returns_none_for_invalid(name, cap, hrs, pri):
    assert _build_params(name, cap, hrs, pri, 35000, 300, 25) is None


def test_build_params_years_clamped():
    assert _build_params("张三", 10, 1200, 0.55, 1, 1, 99)["years"] == 30
    assert _build_params("张三", 10, 1200, 0.55, 1, 1, 0.2)["years"] == 1


def test_build_params_years_default_when_blank():
    p = _build_params("张三", 10, 1200, 0.55, 35000, 300, None)
    assert p["years"] == 25


def test_build_params_name_stripped():
    p = _build_params("  张三  ", 10, 1200, 0.55, 35000, 300, 25)
    assert p["name"] == "张三"


# ---------------- 表头识别 ----------------
def test_norm_header():
    assert _norm_header("  装机容量 (kW) ") == "装机容量(kw)"
    assert _norm_header(None) == ""


def test_match_header_alias():
    assert _match_header("客户名称") == "name"
    assert _match_header("装机容量(kW)") == "capacity"
    assert _match_header("电价(元/kWh)") == "price"


def test_match_header_english():
    assert _match_header("capacity") == "capacity"
    assert _match_header("PRICE") == "price"


def test_match_header_unknown():
    assert _match_header("随便写的") is None
    assert _match_header(None) is None
    assert _match_header("") is None


def test_looks_like_header_true_for_text():
    assert _looks_like_header(("客户名称", "装机容量", "小时", "电价")) is True


def test_looks_like_header_false_for_numbers():
    assert _looks_like_header(("张三", 10, 1200, 0.55)) is False


def test_looks_like_header_none():
    assert _looks_like_header(None) is False


# ---------------- read_rows：表头映射 ----------------
def test_read_rows_standard_template(xlsx):
    _write_sheet(xlsx, [
        [h for h, _ in TEMPLATE_COLUMNS],
        ["张三屋顶", 10, 1200, 0.55, 35000, 300, 25],
    ])
    params, errors = read_rows(xlsx)
    assert len(params) == 1 and errors == []
    assert params[0]["name"] == "张三屋顶"
    assert params[0]["capacity"] == pytest.approx(10)


def test_read_rows_shuffled_columns(xlsx):
    """列顺序打乱也能按表头文字正确对应（关键回归点）。"""
    _write_sheet(xlsx, [
        ["电价(元/kWh)", "客户名称", "装机容量(kW)", "等效满发小时(h)"],
        [0.55, "打乱顺序", 10, 1200],
    ])
    params, errors = read_rows(xlsx)
    assert len(params) == 1, errors
    assert params[0]["name"] == "打乱顺序"
    assert params[0]["capacity"] == pytest.approx(10)
    assert params[0]["hours"] == pytest.approx(1200)
    assert params[0]["price"] == pytest.approx(0.55)


def test_read_rows_optional_extended_columns(xlsx):
    _write_sheet(xlsx, [
        ["客户名称", "装机容量(kW)", "等效满发小时(h)", "电价(元/kWh)",
         "系统效率PR", "首年衰减率(%)", "后续年衰减率(%)"],
        ["扩展列", 10, 1200, 0.55, 0.88, 1.5, 0.4],
    ])
    params, _ = read_rows(xlsx)
    assert params[0]["pr"] == pytest.approx(0.88)
    assert params[0]["d1"] == pytest.approx(1.5)
    assert params[0]["d2"] == pytest.approx(0.4)


def test_read_rows_no_header_uses_position(xlsx):
    """首行就是数据（无表头）时按模板列位置读取。"""
    _write_sheet(xlsx, [
        ["无表头客户", 10, 1200, 0.55, 35000, 300, 25],
    ])
    params, errors = read_rows(xlsx)
    assert len(params) == 1, errors
    assert params[0]["name"] == "无表头客户"
    assert params[0]["price"] == pytest.approx(0.55)


def test_read_rows_blank_rows_skipped(xlsx):
    _write_sheet(xlsx, [
        [h for h, _ in TEMPLATE_COLUMNS],
        ["甲", 10, 1200, 0.55, 35000, 300, 25],
        [None, None, None, None, None, None, None],
        ["乙", 20, 1100, 0.5, 60000, 500, 25],
    ])
    params, _ = read_rows(xlsx)
    assert [p["name"] for p in params] == ["甲", "乙"]


def test_read_rows_records_error_for_missing_name(xlsx):
    _write_sheet(xlsx, [
        [h for h, _ in TEMPLATE_COLUMNS],
        [None, 10, 1200, 0.55, 35000, 300, 25],
    ])
    params, errors = read_rows(xlsx)
    assert params == []
    assert any("客户名称为空" in e for e in errors)


def test_read_rows_records_error_for_bad_numbers(xlsx):
    _write_sheet(xlsx, [
        [h for h, _ in TEMPLATE_COLUMNS],
        ["坏数据", 0, 1200, 0.55, 35000, 300, 25],
    ])
    params, errors = read_rows(xlsx)
    assert params == []
    assert any("已跳过" in e for e in errors)


def test_read_rows_empty_file(xlsx):
    wb = Workbook()
    wb.save(xlsx)
    params, errors = read_rows(xlsx)
    assert params == []
    assert errors


def test_read_rows_multiple_valid_rows(xlsx):
    _write_sheet(xlsx, [
        [h for h, _ in TEMPLATE_COLUMNS],
        ["甲", 10, 1200, 0.55, 35000, 300, 25],
        ["乙", 20, 1100, 0.50, 60000, 500, 20],
        ["丙", 30, 1000, 0.45, 90000, 800, 15],
    ])
    params, errors = read_rows(xlsx)
    assert len(params) == 3 and errors == []
    assert [p["years"] for p in params] == [25, 20, 15]


# ---------------- read_csv_rows ----------------
def test_read_csv_utf8(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("客户名称,装机容量(kW),等效满发小时(h),电价(元/kWh)\n"
                 "张三,10,1200,0.55\n", encoding="utf-8")
    rows = read_csv_rows(p)
    assert len(rows) == 1
    assert rows[0]["name"] == "张三"
    assert rows[0]["capacity"] == pytest.approx(10)


def test_read_csv_with_bom(tmp_path):
    p = tmp_path / "bom.csv"
    p.write_text("\ufeff客户名称,装机容量(kW),等效满发小时(h),电价(元/kWh)\n"
                 "李四,20,1100,0.6\n", encoding="utf-8")
    rows = read_csv_rows(p)
    assert len(rows) == 1
    assert rows[0]["name"] == "李四"


def test_read_csv_gbk(tmp_path):
    p = tmp_path / "gbk.csv"
    p.write_bytes("客户名称,装机容量(kW),等效满发小时(h),电价(元/kWh)\n"
                  "王五,15,1300,0.5\n".encode("gbk"))
    rows = read_csv_rows(p)
    assert len(rows) == 1
    assert rows[0]["name"] == "王五"


def test_read_csv_alias_english_headers(tmp_path):
    p = tmp_path / "en.csv"
    p.write_text("name,capacity,hours,price\nTom,10,1200,0.55\n",
                 encoding="utf-8")
    rows = read_csv_rows(p)
    assert len(rows) == 1
    assert rows[0]["name"] == "Tom"


def test_read_csv_skips_invalid_rows(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("客户名称,装机容量(kW),等效满发小时(h),电价(元/kWh)\n"
                 "好的,10,1200,0.55\n"
                 ",20,1100,0.6\n", encoding="utf-8")
    rows = read_csv_rows(p)
    assert [r["name"] for r in rows] == ["好的"]


# ---------------- 批量计算 ----------------
def test_batch_compute_returns_pairs():
    p = _build_params("甲", 10, 1200, 0.55, 35000, 300, 25)
    out = batch_compute([p])
    assert len(out) == 1
    params, computed = out[0]
    assert params is p
    assert "irr_pct" in computed and "verdict" in computed


def test_batch_compute_matches_compute_project():
    """批量路径必须与主界面同一套口径（复用 calculator，不另造公式）。"""
    from calculator import compute_project, rate_irr
    p = _build_params("甲", 10, 1200, 0.55, 35000, 300, 25)
    expected = compute_project(p)
    _, got = batch_compute([p])[0]
    assert got["irr_pct"] == pytest.approx(expected["irr_pct"])
    assert got["payback"] == pytest.approx(expected["payback"])
    assert got["verdict"] == rate_irr(expected["irr_pct"])[1]


def test_batch_compute_empty():
    assert batch_compute([]) == []


# ---------------- 汇总导出 ----------------
def test_export_summary_writes_headers(xlsx):
    p = _build_params("甲", 10, 1200, 0.55, 35000, 300, 25)
    results = batch_compute([p])
    out = export_summary(results, xlsx)
    wb = load_workbook(out, read_only=True)
    ws = wb[wb.sheetnames[0]]
    assert list(next(ws.iter_rows(values_only=True))) == SUMMARY_HEADERS


def test_export_summary_row_values(xlsx):
    p = _build_params("甲", 10, 1200, 0.55, 35000, 300, 25)
    results = batch_compute([p])
    out = export_summary(results, xlsx)
    wb = load_workbook(out, read_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    row = rows[1]
    assert row[0] == "甲"
    assert row[1] == pytest.approx(10)
    assert row[11] == pytest.approx(round(results[0][1]["final_cum"], 2))


def test_export_summary_none_texts(xlsx):
    """IRR/回收期无解时应写中文提示而不是 None。"""
    p = _build_params("亏损", 10, 1200, 0.55, 10_000_000, 5000, 25)
    results = batch_compute([p])
    out = export_summary(results, xlsx)
    wb = load_workbook(out, read_only=True)
    ws = wb[wb.sheetnames[0]]
    row = list(ws.iter_rows(values_only=True))[1]
    assert row[8] == "无法回收"
    assert row[9] in ("无法计算", pytest.approx(results[0][1]["irr_pct"], rel=1e-3))


def test_export_summary_creates_parent(tmp_path):
    nested = tmp_path / "a" / "b" / "s.xlsx"
    export_summary([], nested)
    assert nested.exists()


def test_export_summary_freeze_panes(xlsx):
    export_summary([], xlsx)
    wb = load_workbook(xlsx)
    assert wb[wb.sheetnames[0]].freeze_panes == "A2"


def test_summary_headers_count():
    assert len(SUMMARY_HEADERS) == 12


# ---------------- 模块职责 ----------------
def test_module_reuses_calculator():
    import io
    src = io.open(batch_excel.__file__, encoding="utf-8").read()
    assert "from calculator import" in src
    assert "PySide6" not in src