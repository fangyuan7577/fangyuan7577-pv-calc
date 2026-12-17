"""batch_excel.py —— Excel 批量测算：模板生成、批量导入、汇总导出。

本模块只负责 Excel 读写与逐行计算编排，核心财务公式仍全部复用 calculator.py，
不在本文件内重复实现任何业务公式。

模板列定义（第 1 行为表头，必须完全一致）：
    客户名称 | 装机容量(kW) | 等效满发小时(h) | 电价(元/kWh)
             | 总投资(元) | 年运维成本(元) | 测算年限(年)

其中「总投资」与「年运维成本」两列可以留空：留空时按
calculator.estimate_investment / estimate_opex，用默认单价自动估算。
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from calculator import (
    compute_project, rate_irr,
    estimate_investment, estimate_opex,
    DEFAULT_UNIT_PRICE_PER_W, DEFAULT_OPEX_PER_KW_YEAR,
)

# 模板表头 -> 内部字段名。顺序即模板列顺序，请勿随意调整以免破坏既有模板。
TEMPLATE_COLUMNS: list[tuple[str, str]] = [
    ("客户名称", "name"),
    ("装机容量(kW)", "capacity"),
    ("等效满发小时(h)", "hours"),
    ("电价(元/kWh)", "price"),
    ("总投资(元)", "investment"),
    ("年运维成本(元)", "opex"),
    ("测算年限(年)", "years"),
]

# 导入时按列位置读取，不依赖表头文字（用户可能微调过表头）
_REQUIRED_FIELDS = ("name", "capacity", "hours", "price")

# 导入时给缺省值兜底，避免模板少填导致整行失败
_DEFAULTS = {
    "pr": 0.80,
    "d1": 2.0,
    "d2": 0.55,
    "years": 25.0,
}

_HEADER_FILL = PatternFill("solid", fgColor="2563EB")
_HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
_THIN = Side(style="thin", color="D9D9D9")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _style_header(ws, ncols: int) -> None:
    for col in range(1, ncols + 1):
        cell = ws.cell(row=1, column=col)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = _BORDER
    ws.row_dimensions[1].height = 24


def _autosize(ws, widths: Iterable[int]) -> None:
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = w


def export_template(out_path: str | Path) -> Path:
    """生成空白 Excel 模板，附带一行示例数据与填写说明。"""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "批量测算模板"

    headers = [h for h, _ in TEMPLATE_COLUMNS]
    ws.append(headers)
    _style_header(ws, len(headers))

    # 示例行：方便用户照葫芦画瓢
    ws.append(["示例-张三屋顶", 10, 1200, 0.55,
               estimate_investment(10, DEFAULT_UNIT_PRICE_PER_W),
               estimate_opex(10, DEFAULT_OPEX_PER_KW_YEAR), 25])

    _autosize(ws, [20, 14, 18, 14, 16, 18, 14])
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(headers)):
        for cell in row:
            cell.border = _BORDER

    # 说明页：讲清楚哪些列可留空
    note = wb.create_sheet("填写说明")
    note_lines = [
        ["填写说明"],
        [""],
        ["1. 只需在「批量测算模板」表里逐行填写客户数据，一行一个方案。"],
        ["2. 必填列：客户名称、装机容量(kW)、等效满发小时(h)、电价(元/kWh)。"],
        [f"3. 「总投资」留空时，按每瓦单价 {DEFAULT_UNIT_PRICE_PER_W} 元/W 自动估算。"],
        [f"4. 「年运维成本」留空时，按 {DEFAULT_OPEX_PER_KW_YEAR} 元/kW/年 自动估算。"],
        ["5. 「测算年限」留空时默认 25 年；系统效率 PR、衰减率使用软件内默认值。"],
        ["6. 填好后在软件里选择「文件 → Excel 批量处理 → 导入 Excel 并批量计算」。"],
    ]
    for line in note_lines:
        note.append(line)
    note["A1"].font = Font(bold=True, size=13)
    note.column_dimensions["A"].width = 80

    wb.save(out)
    return out


def _to_float(value, default: float | None = None) -> float | None:
    """把单元格值转成 float；空值或非法值返回 default。"""
    if value is None:
        return default
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return default
        # 允许用户写 "0.55" 或 "0.55元"
        s = s.rstrip("元/kWh").strip()
        try:
            return float(s)
        except ValueError:
            return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _build_params(name: str, capacity, hours, price,
                  investment, opex, years,
                  pr=None, d1=None, d2=None, peak_temp_c=None) -> dict | None:
    """把一行原始单元格组装成参数字典；必填缺失返回 None。

    这是 Excel 与 CSV 两条导入路径共用的唯一组装逻辑，避免两处各写一遍。
    pr/d1/d2 为可选：表格里若有对应列则采用其值，否则回落到软件默认值。
    peak_temp_c 为可选「日均最高温(℃)」：有则做温度折损，无则不做（与主页面未联网时一致）。
    """
    name = str(name).strip() if name is not None else ""
    cap = _to_float(capacity)
    hrs = _to_float(hours)
    pri = _to_float(price)
    if not name or not cap or cap <= 0 or not hrs or hrs <= 0 or not pri or pri <= 0:
        return None

    inv = _to_float(investment)
    if inv is None or inv <= 0:
        inv = estimate_investment(cap, DEFAULT_UNIT_PRICE_PER_W)
    opx = _to_float(opex)
    if opx is None or opx < 0:
        opx = estimate_opex(cap, DEFAULT_OPEX_PER_KW_YEAR)
    yrs = _to_float(years, _DEFAULTS["years"])
    years_i = max(1, min(30, int(round(yrs)) if yrs else int(_DEFAULTS["years"])))

    pr_v = _to_float(pr, _DEFAULTS["pr"])
    pr_v = _DEFAULTS["pr"] if pr_v is None else pr_v
    d1_v = _to_float(d1, _DEFAULTS["d1"])
    d1_v = _DEFAULTS["d1"] if d1_v is None else d1_v
    d2_v = _to_float(d2, _DEFAULTS["d2"])
    d2_v = _DEFAULTS["d2"] if d2_v is None else d2_v
    pk = _to_float(peak_temp_c, None)

    return {
        "name": name,
        "capacity": cap,
        "hours": hrs,
        "pr": pr_v,
        "d1": d1_v,
        "d2": d2_v,
        "price": pri,
        "investment": inv,
        "opex": opx,
        "years": years_i,
        # 可选温度：仅当表格提供时带回，供 compute_project 做温度折损
        "peak_temp_c": pk,
    }


# 表头别名：键为内部字段名，值为可接受的列名（含模板列名与常见写法、英文名）。
# Excel 导入优先按表头文字匹配这些别名，避免列顺序不同导致数值错配。
_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("客户名称", "项目名称", "客户", "项目", "name"),
    "capacity": ("装机容量(kW)", "装机容量", "装机量", "容量", "capacity"),
    "hours": ("等效满发小时(h)", "等效满发小时", "日照小时", "小时", "hours"),
    "price": ("电价(元/kWh)", "电价", "price"),
    "investment": ("总投资(元)", "总投资", "投资", "investment"),
    "opex": ("年运维成本(元)", "年运维成本", "运维成本", "opex"),
    "years": ("测算年限(年)", "测算年限", "年限", "years"),
    "pr": ("系统效率pr", "pr", "系统效率"),
    "d1": ("首年衰减率(%)", "首年衰减率", "首年衰减", "d1"),
    "d2": ("后续年衰减率(%)", "后续年衰减率", "后续衰减", "d2"),
    # 可选列：日均最高温（用于温度折损，与主页面/报告口径一致；缺省不折损）
    "peak_temp_c": ("日均最高温(℃)", "日均最高温", "最高气温(℃)", "最高气温",
                    "peak_temp_c", "peak_temp"),
}


def _norm_header(value) -> str:
    """归一化表头文字：去空格、转小写，便于稳健匹配（不依赖精确大小写/空格）。"""
    import re
    if value is None:
        return ""
    return re.sub(r"\s+", "", str(value).strip().lower())


def _match_header(value) -> str | None:
    """把一个表头单元格文字匹配成内部字段名，匹配不到返回 None。"""
    key = _norm_header(value)
    if not key:
        return None
    for field, names in _HEADER_ALIASES.items():
        if key in {_norm_header(n) for n in names}:
            return field
    return None


def _looks_like_header(raw: tuple) -> bool:
    """判断某一行是否像表头：容量/小时/电价等数值列若出现数字，则更像数据行。"""
    if raw is None:
        return False
    for pos in (1, 2, 3):
        if pos < len(raw):
            v = raw[pos]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return False
            if _to_float(v) is not None:
                return False
    return True


def read_csv_rows(in_path: str | Path) -> list[dict]:
    """读取 CSV 参数表（兼容 UTF-8 BOM / UTF-8 / GBK / GB18030）。

    表头支持中文模板列名与常见别名，返回参数字典列表。
    """
    import csv

    src = Path(in_path)
    raw = src.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("无法识别文件编码，请另存为 UTF-8 后重试")

    # 表头别名表：键为内部字段名，值为可接受的列名
    alias = {
        "name": ("客户名称", "项目名称", "name"),
        "capacity": ("装机容量(kW)", "装机容量", "装机量", "capacity"),
        "hours": ("等效满发小时(h)", "等效满发小时", "日照小时", "hours"),
        "price": ("电价(元/kWh)", "电价", "price"),
        "investment": ("总投资(元)", "总投资", "investment"),
        "opex": ("年运维成本(元)", "年运维成本", "运维成本", "opex"),
        "years": ("测算年限(年)", "测算年限", "年限", "years"),
        "peak_temp_c": ("日均最高温(℃)", "日均最高温", "最高气温(℃)",
                        "最高气温", "peak_temp_c"),
    }

    def pick(row, key):
        for k in alias[key]:
            if k in row and row[k] not in (None, ""):
                return row[k]
        return None

    params_list: list[dict] = []
    for row in csv.DictReader(text.splitlines()):
        p = _build_params(
            pick(row, "name"), pick(row, "capacity"), pick(row, "hours"),
            pick(row, "price"), pick(row, "investment"), pick(row, "opex"),
            pick(row, "years"), peak_temp_c=pick(row, "peak_temp_c"))
        if p is not None:
            params_list.append(p)
    return params_list


def read_rows(in_path: str | Path) -> tuple[list[dict], list[str]]:
    """读取 Excel，返回 (有效参数列表, 错误说明列表)。

    列映射策略（关键：避免列顺序不同导致数值错配）：
    1. 优先按表头文字匹配常见别名（客户名称/装机容量/电价…，见 _HEADER_ALIASES），
       即使列顺序与模板不同也能正确对应；
    2. 若首行不像表头（数值列已是数字），视为无表头，按模板列位置读取；
    3. 表头存在但缺少关键列时，退回按模板列位置读取，保证兼容旧模板。
    每行缺少必填项或数值非法时跳过并记录错误，不影响其余行。
    """
    src = Path(in_path)
    wb = load_workbook(src, data_only=True, read_only=True)
    ws = wb[wb.sheetnames[0]]

    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return [], ["Excel 内容为空"]

    params_list: list[dict] = []
    errors: list[str] = []

    # ---- 识别表头：按文字映射列；否则按位置 ----
    header_map: dict[str, int] = {}
    data_start = 0          # 默认把全部行当数据（无表头文件）
    first = rows[0]
    if _looks_like_header(first):
        # 第 1 行是文字表头：无论能否全部映射，它本身都当表头跳过
        data_start = 1
        for idx, cell in enumerate(first):
            field = _match_header(cell)
            if field and field not in header_map:
                header_map[field] = idx
        # 关键列齐全才采用「按表头映射」，否则退化为按位置读
        if not all(k in header_map for k in _REQUIRED_FIELDS):
            header_map = {}

    def cell_of(cells: list, field: str, pos_fallback: int):
        idx = header_map.get(field, pos_fallback if not header_map else -1)
        if idx < 0 or idx >= len(cells):
            return None
        return cells[idx]

    for excel_row, raw in enumerate(rows[data_start:], start=data_start + 1):
        # 整行为空则跳过（模板常见尾部空行）
        if raw is None or all(v is None or str(v).strip() == "" for v in raw):
            continue

        cells = list(raw)
        # 按模板列位置兜底时的取值（无表头 / 表头不全）
        padded = cells + [None] * (len(TEMPLATE_COLUMNS) - len(cells))
        if header_map:
            name = cell_of(cells, "name", 0)
            cap = cell_of(cells, "capacity", 1)
            hrs = cell_of(cells, "hours", 2)
            pri = cell_of(cells, "price", 3)
            inv = cell_of(cells, "investment", 4)
            opx = cell_of(cells, "opex", 5)
            yrs = cell_of(cells, "years", 6)
            pr = cell_of(cells, "pr", 7)
            d1 = cell_of(cells, "d1", 8)
            d2 = cell_of(cells, "d2", 9)
            peak_temp_c = cell_of(cells, "peak_temp_c", 10)
        else:
            name, cap, hrs, pri, inv, opx, yrs = padded[:7]
            pr = d1 = d2 = peak_temp_c = None

        name = str(name).strip() if name is not None else ""
        if not name:
            errors.append(f"第 {excel_row} 行：客户名称为空，已跳过")
            continue

        p = _build_params(name, cap, hrs, pri, inv, opx, yrs,
                          pr=pr, d1=d1, d2=d2, peak_temp_c=peak_temp_c)
        if p is None:
            errors.append(
                f"第 {excel_row} 行（{name}）：装机容量/等效满发小时/电价缺失或非法，已跳过")
            continue
        params_list.append(p)

    try:
        wb.close()
    except Exception:
        pass

    return params_list, errors


def _compute_one(p: dict) -> dict:
    """对单个方案算核心指标（统一走 calculator.compute_project）。"""
    r = compute_project(p)
    _, r["verdict"] = rate_irr(r["irr_pct"])
    return r


SUMMARY_HEADERS = [
    "客户名称", "装机容量(kW)", "等效满发小时(h)", "电价(元/kWh)", "总投资(元)",
    "首年发电量(kWh)", "总发电量(kWh)", "首年净收益(元)",
    "静态回收期(年)", "IRR(%)", "投资收益评级", "末年累计现金流(元)",
]


def export_summary(results: list[tuple[dict, dict]], out_path: str | Path) -> Path:
    """把批量计算结果导出为汇总表（一行一个方案）。

    results: [(params, computed), ...]
    """
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "批量测算汇总"
    ws.append(SUMMARY_HEADERS)
    _style_header(ws, len(SUMMARY_HEADERS))

    for p, r in results:
        ws.append([
            p["name"],
            p["capacity"],
            p["hours"],
            p["price"],
            round(p["investment"], 2),
            round(r["first_gen"], 2),
            round(r["total_gen"], 2),
            round(r["first_net"], 2),
            "无法回收" if r["payback"] is None else round(r["payback"], 2),
            "无法计算" if r["irr_pct"] is None else round(r["irr_pct"], 2),
            r["verdict"],
            round(r["final_cum"], 2),
        ])

    _autosize(ws, [20, 14, 18, 14, 16, 18, 18, 16, 16, 12, 20, 22])
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row,
                            max_col=len(SUMMARY_HEADERS)):
        for cell in row:
            cell.border = _BORDER
    ws.freeze_panes = "A2"

    wb.save(out)
    return out


def batch_compute(params_list: list[dict]) -> list[tuple[dict, dict]]:
    """对参数列表逐个计算，返回 [(params, computed), ...]。"""
    return [(p, _compute_one(p)) for p in params_list]
