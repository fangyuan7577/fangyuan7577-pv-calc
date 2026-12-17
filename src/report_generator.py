import base64
import csv
import html
import io
from pathlib import Path

from calculator import compute_project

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
    """统一走 calculator.compute_project，避免与 UI / 批量路径重复实现。

    params 内若带 peak_temp_c（主页面 collect 会带），compute_project 自动采用，
    因此报告与主页面温度折损口径一致，不会出现「同一项目两处数字不同」。
    """
    return compute_project(params)


def _decay_text(params: dict, year: int) -> str:
    """逐年明细「衰减率」列文案：第 1 年为首年衰减，其余为后续年逐年衰减。"""
    d1, d2 = params.get("d1", 0), params.get("d2", 0)
    if year == 1:
        return "—" if not d1 else f"{d1:.2f}%（首年）"
    return f"{d2:.2f}%" if d2 else "0.00%"


def _payback_flags(cum: list) -> list[bool]:
    """逐年「是否回本」：累计现金流首次 >= 0 起标记为已回本。

    口径与 calculator.static_payback 一致（含初始投资回收）。
    """
    flags, reached = [], False
    for c in cum:
        if not reached and c >= 0:
            reached = True
        flags.append(reached)
    return flags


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
        rate_pct = f"{(r.get('discount_rate') or 0) * 100:.1f}%"
        w.writerow([f"净现值 NPV（折现率 {rate_pct}）",
                    round(r["npv"], 2) if r.get("npv") is not None else "—"])
        w.writerow([f"动态回收期（折现 {rate_pct}）",
                    round(r["dynamic_payback"], 2)
                    if r.get("dynamic_payback") is not None else "无法回收"])
        w.writerow(["平准化度电成本 LCOE (元/kWh)",
                    round(r["lcoe"], 4) if r.get("lcoe") is not None else "—"])
        w.writerow([])

        w.writerow(["年份", "发电量 (kWh)", "衰减率", "净收益 (元)",
                    "累计现金流 (元)", "是否回本"])
        flags = _payback_flags(r["cum"])
        for i, (g, n, c, recovered) in enumerate(
                zip(r["gens"], r["nets"], r["cum"], flags), start=1):
            w.writerow([i, round(g, 2), _decay_text(params, i),
                        round(n, 2), round(c, 2), "已回本" if recovered else "未回本"])
    return out


def export_html(params: dict, out_path: str | Path,
                dark: bool = False) -> Path:
    """导出单文件 HTML 报告（专业排版，样式与软件界面同色系）。

    - 参数与核心指标自动排成两列，信息密度高但不拥挤
    - 页眉为渐变色横幅 + 项目名称，接近咨询报告质感
    - 所有用户输入仍走 html.escape，避免注入
    - dark: 导出深色版报告（与软件深色主题配色一致）
    """
    out = Path(out_path)
    _ensure_parent(out)
    r = _compute(params)

    def esc(v):
        return html.escape(str(v))

    # ---- 参数排成两列（左列前一半，右列后一半）----
    items = [(label, params[key]) for key, label in PARAM_LABELS.items()]
    half = (len(items) + 1) // 2
    left_items, right_items = items[:half], items[half:]

    def param_rows(pairs):
        return "\n".join(
            f"<tr><th>{esc(lb)}</th><td>{esc(v)}</td></tr>" for lb, v in pairs)

    payback_txt = f"{r['payback']:.2f} 年" if r["payback"] is not None else "无法回收"
    irr_txt = f"{r['irr']*100:.2f}%" if r["irr"] is not None else "无法计算"
    npv_txt = f"{r['npv']:,.0f} 元" if r.get("npv") is not None else "—"
    dpayback_txt = (f"{r['dynamic_payback']:.2f} 年"
                    if r.get("dynamic_payback") is not None else "无法回收")
    lcoe_txt = f"{r['lcoe']:.4f} 元/kWh" if r.get("lcoe") is not None else "—"
    rate_pct = f"{(r.get('discount_rate') or 0) * 100:.1f}%"

    # 评级（与软件红绿灯同口径）
    try:
        from calculator import rate_irr
        level, verdict = rate_irr(None if r["irr"] is None else r["irr"] * 100.0)
    except Exception:
        level, verdict = "unknown", ""

    try:
        chart_b64 = _charts_base64(params, r)
    except Exception:
        chart_b64 = ""

    chart_section = (
        f'<div class="chart-wrap">'
        f'<img src="data:image/png;base64,{chart_b64}" alt="逐年发电量与累计现金流图表">'
        f'</div>'
        if chart_b64 else ""
    )

    _flags = _payback_flags(r["cum"])
    year_rows = "\n".join(
        f"<tr><td>{i}</td><td>{g:,.0f}</td><td>{esc(_decay_text(params, i))}</td>"
        f"<td>{n:,.0f}</td><td>{c:,.0f}</td><td>{'已回本' if rec else '未回本'}</td></tr>"
        for i, (g, n, c, rec) in enumerate(
            zip(r["gens"], r["nets"], r["cum"], _flags), start=1)
    )

    # ---- 配色：深浅两套，与 style.qss / style_dark.qss 同色系 ----
    if dark:
        c = {
            "page_bg": "#1a1a1a", "card": "#252526", "card_border": "#3c3c3c",
            "text": "#d4d4d4", "title": "#e8e8e8", "muted": "#a0a0a0",
            "th_bg": "#212121", "accent": "#60a5fa", "accent2": "#3b82f6",
            "banner_a": "#1e3a8a", "banner_b": "#252526", "line": "#3c3c3c",
        }
    else:
        c = {
            "page_bg": "#f5f5f4", "card": "#fcfcfb", "card_border": "#e5e7eb",
            "text": "#334155", "title": "#1e293b", "muted": "#64748b",
            "th_bg": "#f8fafc", "accent": "#2563eb", "accent2": "#3b82f6",
            "banner_a": "#2563eb", "banner_b": "#3b82f6", "line": "#e5e7eb",
        }

    badge_colors = {
        "excellent": ("#dcfce7", "#15803d"),
        "good": ("#fef9c3", "#a16207"),
        "low": ("#fee2e2", "#b91c1c"),
        "unknown": ("#f1f5f9", "#64748b"),
    }
    if dark:
        badge_colors = {
            "excellent": ("#14351f", "#86efac"),
            "good": ("#3a3010", "#fde047"),
            "low": ("#3b1a1a", "#fca5a5"),
            "unknown": ("#2e2e2e", "#a0a0a0"),
        }
    badge_bg, badge_fg = badge_colors.get(level, badge_colors["unknown"])

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>光伏项目测算报告 - {esc(params['name'])}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 28px 16px 48px;
    background: {c['page_bg']}; color: {c['text']};
    font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 14px; line-height: 1.6;
  }}
  .page {{ max-width: 960px; margin: 0 auto; }}

  /* 页眉横幅 */
  .banner {{
    background: linear-gradient(120deg, {c['banner_a']}, {c['banner_b']});
    color: #fff; border-radius: 14px; padding: 30px 34px;
    margin-bottom: 22px; box-shadow: 0 6px 20px rgba(37,99,235,.18);
  }}
  .banner .eyebrow {{
    font-size: 12px; letter-spacing: 2px; opacity: .85; margin: 0 0 6px;
  }}
  .banner h1 {{ margin: 0; font-size: 24px; font-weight: 700; }}
  .banner .sub {{ margin: 8px 0 0; font-size: 13px; opacity: .9; }}
  /* 页眉免责条：与结论同屏、高对比，避免被"专业外观"淹没 */
  .banner .disclaim {{
    margin: 12px 0 0; padding: 8px 12px; border-radius: 8px;
    background: rgba(255,255,255,.16); border: 1px solid rgba(255,255,255,.45);
    font-size: 12.5px; font-weight: 700; letter-spacing: .3px;
  }}

  /* 卡片 */
  .card {{
    background: {c['card']}; border: 1px solid {c['card_border']};
    border-radius: 12px; padding: 20px 22px; margin-bottom: 18px;
  }}
  h2 {{
    font-size: 15px; margin: 0 0 14px; color: {c['title']};
    padding-left: 10px; border-left: 4px solid {c['accent']};
  }}

  /* 核心指标网格 */
  .metrics {{
    display: grid; grid-template-columns: repeat(4, 1fr);
    gap: 12px; margin-bottom: 16px;
  }}
  .metric {{
    background: {c['th_bg']}; border: 1px solid {c['card_border']};
    border-radius: 10px; padding: 14px 16px;
  }}
  .metric .v {{
    font-size: 20px; font-weight: 700; color: {c['accent']};
    line-height: 1.25; word-break: break-all;
  }}
  .metric .k {{ font-size: 12px; color: {c['muted']}; margin-top: 3px; }}

  /* 评级徽标 */
  .badge {{
    display: inline-block; padding: 5px 14px; border-radius: 14px;
    background: {badge_bg}; color: {badge_fg};
    font-size: 13px; font-weight: 700;
  }}

  /* 表格 */
  table {{ border-collapse: collapse; width: 100%; }}
  /* 参数双列表：左右两个小表并排 */
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 0 22px; }}
  .param-table th, .param-table td {{
    padding: 8px 10px; border-bottom: 1px solid {c['line']};
    text-align: left; font-size: 13px;
  }}
  .param-table th {{ color: {c['muted']}; font-weight: 400; width: 52%; }}
  .param-table td {{ color: {c['title']}; font-weight: 600; }}

  /* 逐年明细 */
  .year-table th, .year-table td {{
    padding: 8px 10px; border-bottom: 1px solid {c['line']};
    text-align: right; font-size: 13px;
  }}
  .year-table th {{
    background: {c['th_bg']}; color: {c['title']};
    font-weight: 600; text-align: right;
  }}
  .year-table tr:hover td {{ background: {c['th_bg']}; }}

  .chart-wrap {{ text-align: center; }}
  .chart-wrap img {{
    max-width: 100%; height: auto; border-radius: 10px;
    border: 1px solid {c['card_border']};
  }}

  .foot {{
    text-align: center; color: {c['muted']}; font-size: 12px;
    margin-top: 26px; padding-top: 16px; border-top: 1px solid {c['line']};
  }}
  @media (max-width: 640px) {{
    .metrics {{ grid-template-columns: repeat(2, 1fr); }}
    .two-col {{ grid-template-columns: 1fr; }}
  }}
  @media print {{
    body {{ background: #fff; padding: 0; }}
    .banner {{ box-shadow: none; }}
    .card {{ break-inside: avoid; }}
  }}
</style>
</head>
<body>
<div class="page">

  <div class="banner">
    <p class="eyebrow">PHOTOVOLTAIC ROI REPORT</p>
    <h1>{esc(params['name'])} · 光伏项目专业测算报告</h1>
    <p class="sub">测算年限 {esc(params['years'])} 年 &nbsp;|&nbsp;
       装机容量 {esc(params['capacity'])} kW &nbsp;|&nbsp;
       本报告由光伏项目收益测算器生成</p>
    <p class="disclaim">⚠ 售前快速估算，仅供参考：不构成设计、采购或融资依据；不替代 PVsyst/SAM 等工程仿真与专业财务测算。</p>
  </div>

  <div class="card">
    <h2>核心结论</h2>
    <div class="metrics">
      <div class="metric"><div class="v">{r['gens'][0]:,.0f}</div>
        <div class="k">首年发电量 (kWh)</div></div>
      <div class="metric"><div class="v">{r['total_gen']:,.0f}</div>
        <div class="k">{esc(params['years'])} 年总发电量 (kWh)</div></div>
      <div class="metric"><div class="v">{r['first_net']:,.0f}</div>
        <div class="k">首年净收益 (元)</div></div>
      <div class="metric"><div class="v">{payback_txt}</div>
        <div class="k">静态回收期</div></div>
    </div>
    <p style="margin:0">
      IRR：<strong style="color:{c['accent']}">{irr_txt}</strong>
      &nbsp;&nbsp;<span class="badge">{esc(verdict) if verdict else '—'}</span>
    </p>
    <div class="metrics" style="margin-top:12px">
      <div class="metric"><div class="v">{npv_txt}</div>
        <div class="k">净现值 NPV（折现率 {rate_pct}）</div></div>
      <div class="metric"><div class="v">{dpayback_txt}</div>
        <div class="k">动态回收期（折现 {rate_pct}）</div></div>
      <div class="metric"><div class="v">{lcoe_txt}</div>
        <div class="k">平准化度电成本 LCOE</div></div>
    </div>
  </div>

  {('<div class="card"><h2>图表分析</h2>' + chart_section + '</div>') if chart_section else ''}

  <div class="card">
    <h2>项目参数</h2>
    <div class="two-col">
      <table class="param-table">{param_rows(left_items)}</table>
      <table class="param-table">{param_rows(right_items)}</table>
    </div>
  </div>

  <div class="card">
    <h2>逐年明细</h2>
    <table class="year-table">
      <thead>
        <tr><th>年份</th><th>发电量 (kWh)</th><th>衰减率</th><th>净收益 (元)</th>
            <th>累计现金流 (元)</th><th>是否回本</th></tr>
      </thead>
      <tbody>
        {year_rows}
      </tbody>
    </table>
  </div>

  <div class="card">
    <h2>测算说明与假设</h2>
    <p style="margin:0 0 8px;color:{c['muted']}">
      本报告由「光伏项目收益测算器」生成，定位为<b>售前快速估算工具</b>，
      用于前期机会筛选与客户沟通，<b>不构成设计、采购或融资依据</b>。
    </p>
    <ul style="margin:0 0 8px;padding-left:20px;line-height:1.7">
      <li><b>口径</b>：税前、全自有资金（不含融资杠杆与建设期利息），期末不计残值。</li>
      <li><b>收入</b>：按首年发电量与单一结算电价测算，不含电价逐年调整、补贴与绿证以外的政策收益。</li>
      <li><b>发电量</b>：首年发电量 = 装机容量 × 等效满发小时 × 系统效率；逐年按首年衰减率与后续年衰减率递减。</li>
      <li><b>成本</b>：年运维成本恒定，不含通胀、保险、清洗、逆变器更换等。</li>
      <li><b>温度</b>：主测算按当地日均最高温近似折损（&gt;25℃ 每度 0.4%）；光储页采用逐时 NOCT 模型。</li>
      <li><b>指标</b>：IRR 为项目内部收益率；NPV 与动态回收期按 {rate_pct} 折现；LCOE 为平准化度电成本。</li>
    </ul>
    <p style="margin:0;color:{c['muted']};font-size:12px">
      数据来源：参数为用户输入；联网时辐照/温度为 Open-Meteo 公开数据（再分析格点，未经地面站校准）。
    </p>
  </div>

  <p class="foot">
    本报告为前期估算结果，不替代专业财务与工程设计。<br>
    测算依据：装机容量、等效满发小时、系统效率与衰减率等参数由用户输入。
  </p>

</div>
</body>
</html>
"""
    out.write_text(doc, encoding="utf-8")
    return out