import base64
import csv
import html
import io
from pathlib import Path

from calculator import (
    yearly_generation, yearly_net_income,
    static_payback, calculate_irr, cumulative_cashflow,
)

PARAM_LABELS = {
    "name": "项目名称",
    "capacity": "装机容量 (kW)",
    "hours": "等效满发小时 (h)",
    "pr": "系统效率 PR",
    "d1": "首年衰减率 (%)",
    "d2": "后续年衰减率 (%)",
    "price": "上网电价 (元/kWh)",
    "investment": "总投资 (元)",
    "opex": "年运维成本 (元/年)",
    "years": "测算年限 (年)",
}


def _compute(params: dict) -> dict:
    gens = yearly_generation(params["capacity"], params["hours"], params["pr"],
                             params["d1"], params["d2"], params["years"])
    nets = yearly_net_income(gens, params["price"], params["opex"])
    cum = cumulative_cashflow(params["investment"], nets)
    return {
        "gens": gens,
        "nets": nets,
        "cum": cum,
        "payback": static_payback(params["investment"], nets),
        "irr": calculate_irr(params["investment"], nets),
        "total_gen": sum(gens),
        "first_net": nets[0],
    }


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _charts_base64(params: dict, r: dict) -> str:
    """用 charts.py 的绘图函数画出两张图，存进内存 PNG，返回 base64 字符串。

    全程无磁盘 IO：Figure -> BytesIO(PNG) -> base64，供 HTML 内联 <img> 使用。
    matplotlib 与 charts 采用函数内局部导入，避免影响 CSV 导出等不需绘图的路径。
    """
    from matplotlib.figure import Figure
    from charts import draw_generation_chart, draw_cashflow_chart

    years_axis = list(range(1, int(params["years"]) + 1))

    fig = Figure(figsize=(9, 4.2), dpi=110, tight_layout=True)
    ax1 = fig.add_subplot(121)
    ax2 = fig.add_subplot(122)
    draw_generation_chart(ax1, years_axis, r["gens"])
    draw_cashflow_chart(ax2, years_axis, r["cum"])

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110)
    buf.seek(0)
    png_bytes = buf.getvalue()
    buf.close()

    return base64.b64encode(png_bytes).decode("ascii")


def export_csv(params: dict, out_path: str | Path) -> Path:
    """导出 CSV：UTF-8 with BOM，Excel 打开中文不乱码"""
    out = Path(out_path)
    _ensure_parent(out)
    r = _compute(params)

    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["项目参数", "值"])
        for key, label in PARAM_LABELS.items():
            w.writerow([label, params[key]])
        w.writerow([])

        w.writerow(["核心指标", "值"])
        w.writerow(["首年发电量 (kWh)", round(r["gens"][0], 2)])
        w.writerow([f"{params['years']} 年总发电量 (kWh)", round(r["total_gen"], 2)])
        w.writerow(["首年净收益 (元)", round(r["first_net"], 2)])
        w.writerow(["静态回收期 (年)",
                    round(r["payback"], 2) if r["payback"] is not None else "无法回收"])
        w.writerow(["IRR",
                    f"{r['irr']*100:.2f}%" if r["irr"] is not None else "无法计算"])
        w.writerow([])

        w.writerow(["年份", "发电量 (kWh)", "净收益 (元)", "累计现金流 (元)"])
        for i, (g, n, c) in enumerate(zip(r["gens"], r["nets"], r["cum"]), start=1):
            w.writerow([i, round(g, 2), round(n, 2), round(c, 2)])
    return out


def export_html(params: dict, out_path: str | Path) -> Path:
    """导出单文件 HTML，所有用户输入都 html.escape"""
    out = Path(out_path)
    _ensure_parent(out)
    r = _compute(params)

    def esc(v):
        return html.escape(str(v))

    param_rows = "\n".join(
        f"<tr><th>{esc(label)}</th><td>{esc(params[key])}</td></tr>"
        for key, label in PARAM_LABELS.items()
    )

    payback_txt = f"{r['payback']:.2f} 年" if r["payback"] is not None else "无法回收"
    irr_txt = f"{r['irr']*100:.2f}%" if r["irr"] is not None else "无法计算"

    # 生成图表 PNG 的 base64，内联进 HTML（单文件、无外部图片依赖）。
    # 若绘图环境异常则降级为空串，保证报告文本仍能正常导出。
    try:
        chart_b64 = _charts_base64(params, r)
    except Exception:
        chart_b64 = ""

    chart_section = (
        f'<h2>图表</h2>\n'
        f'<div class="chart">'
        f'<img src="data:image/png;base64,{chart_b64}" alt="逐年发电量与累计现金流图表">'
        f'</div>'
        if chart_b64 else ""
    )

    year_rows = "\n".join(
        f"<tr><td>{i}</td><td>{g:,.0f}</td><td>{n:,.0f}</td><td>{c:,.0f}</td></tr>"
        for i, (g, n, c) in enumerate(
            zip(r["gens"], r["nets"], r["cum"]), start=1)
    )

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>光伏项目测算报告 - {esc(params['name'])}</title>
<style>
  body {{ font-family: "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
         max-width: 900px; margin: 2em auto; color: #333; }}
  h1 {{ border-bottom: 2px solid #4a90d9; padding-bottom: .3em; }}
  table {{ border-collapse: collapse; width: 100%; margin-bottom: 1.5em; }}
  th, td {{ border: 1px solid #ccc; padding: 6px 10px; text-align: left; }}
  th {{ background: #f0f4f8; width: 45%; }}
  .metric {{ font-weight: bold; color: #1a5a96; }}
  .chart {{ text-align: center; margin-bottom: 1.5em; }}
  .chart img {{ max-width: 100%; height: auto; }}
</style>
</head>
<body>
<h1>光伏项目测算报告</h1>
<p>项目：<strong>{esc(params['name'])}</strong></p>
<p>测算年限：{esc(params['years'])} 年</p>

{chart_section}
<h2>项目参数</h2>
<table>{param_rows}</table>

<h2>核心指标</h2>
<table>
  <tr><th>首年发电量</th><td class="metric">{r['gens'][0]:,.0f} kWh</td></tr>
  <tr><th>{esc(params['years'])} 年总发电量</th><td class="metric">{r['total_gen']:,.0f} kWh</td></tr>
  <tr><th>首年净收益</th><td class="metric">{r['first_net']:,.0f} 元</td></tr>
  <tr><th>静态回收期</th><td class="metric">{payback_txt}</td></tr>
  <tr><th>IRR</th><td class="metric">{irr_txt}</td></tr>
</table>

<h2>逐年明细</h2>
<table>
  <tr><th>年份</th><th>发电量 (kWh)</th><th>净收益 (元)</th><th>累计现金流 (元)</th></tr>
  {year_rows}
</table>

<p style="color:#888;font-size:.9em">
  本报告为前期估算结果，不替代专业财务与工程设计。
</p>
</body>
</html>
"""
    out.write_text(doc, encoding="utf-8")
    return out