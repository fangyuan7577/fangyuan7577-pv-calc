import sys
from pathlib import Path


def resource_path(filename: str) -> Path:
    """返回资源的绝对路径，兼容开发环境与 PyInstaller 打包后的 exe。

    - 打包后：资源被解压到 sys._MEIPASS 目录，datas 里放的是 'src' 子目录，
      因此拼接 _MEIPASS/src/filename。
    - 开发环境：文件与 main_window.py 同目录，直接返回该目录下文件。
    """
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "src" / filename
    return Path(__file__).parent / filename


from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFormLayout, QDoubleSpinBox,
    QLineEdit, QPushButton, QVBoxLayout, QHBoxLayout, QTextEdit,
    QComboBox, QCheckBox, QGroupBox, QSizePolicy, QListWidget, QListWidgetItem, QMessageBox,
    QLabel, QFrame, QFileDialog, QSplitter, QMenuBar, QStatusBar, QStackedWidget,
    QScrollArea, QAbstractItemView, QDialog,
)
from PySide6.QtCore import Qt, QThread, Signal, QSettings
from PySide6.QtGui import (QGuiApplication, QAction, QPixmap, QKeySequence,
                           QIcon)

import requests

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from calculator import (
    yearly_generation, yearly_net_income, static_payback,
    calculate_irr, cumulative_cashflow, sensitivity_irr, DEFAULT_PRICE_PCTS,
    estimate_investment, estimate_opex, rate_irr, environmental_benefit,
    project_health_scores, HEALTH_DIMENSIONS, compute_project,
    DEFAULT_UNIT_PRICE_PER_W, DEFAULT_OPEX_PER_KW_YEAR,
)
from validators import validate_inputs
from font_setup import setup_chinese_font
from charts import (draw_generation_chart, draw_cashflow_chart,
                    plot_sensitivity, draw_placeholder, chart_bg,
                    draw_compare_chart, draw_radar_chart)
from storage import (
    save_project, list_projects, load_project, delete_project, DB_PATH,
    backup_database, restore_database, rename_project,
)
from report_generator import export_csv, export_html
from batch_excel import (
    export_template as export_batch_template,
    read_rows as read_batch_rows,
    read_csv_rows,
    batch_compute, export_summary,
)
from prices import PROVINCE_PLACEHOLDER, CITY_PLACEHOLDER, province_names, city_names, get_price


class WeatherWorker(QThread):
    """后台线程：调用 Open-Meteo 免鉴权 API 解析城市经纬度并获取辐照数据。

    所有网络请求都在 run() 中执行，绝不占用 UI 主线程；通过信号回传结果/错误。
    """
    # 成功：city, lat, lon, [每日辐照 kWh/m²], [估算日照小时], [日期], 日均最高温(℃)
    finished_ok = Signal(str, float, float, list, list, list, float)
    # 失败：错误信息
    failed = Signal(str)

    def __init__(self, city: str, timeout: float = 8.0, parent=None):
        super().__init__(parent)
        self.city = city
        self.timeout = timeout

    def run(self):
        try:
            # 1) Geocoding：城市名 -> 经纬度（中文优先）
            geo_url = "https://geocoding-api.open-meteo.com/v1/search"
            geo_params = {"name": self.city, "count": 1, "language": "zh"}
            geo_resp = requests.get(geo_url, params=geo_params, timeout=self.timeout)
            geo_resp.raise_for_status()
            geo = geo_resp.json()
            results = geo.get("results") or []
            if not results:
                self.failed.emit("网络连接失败或城市不存在")
                return
            top = results[0]
            lat = float(top["latitude"])
            lon = float(top["longitude"])
            resolved_name = top.get("name") or self.city

            # 2) 太阳能/辐照 + 最高气温 API（daily shortwave_radiation_sum, temperature_2m_max）
            solar_url = "https://api.open-meteo.com/v1/forecast"
            solar_params = {
                "latitude": lat,
                "longitude": lon,
                "daily": "shortwave_radiation_sum,temperature_2m_max",
                "timezone": "auto",
            }
            solar_resp = requests.get(solar_url, params=solar_params, timeout=self.timeout)
            solar_resp.raise_for_status()
            solar = solar_resp.json()

            daily = solar.get("daily") or {}
            dates = daily.get("time") or []
            rad_mj = daily.get("shortwave_radiation_sum") or []
            temps = daily.get("temperature_2m_max") or []
            if not rad_mj:
                self.failed.emit("网络连接失败或城市不存在")
                return

            # MJ/m² -> kWh/m²：除以 3.6；辐照 kWh/m²/日 近似等效满发小时(h)= kWh/m² ×1000/1000，
            # 即 kWh/m²/日 数值可直接视为等效日照小时（1 kWh/m² ≈ 1000 W/m² 满照 1 小时的等效小时数近似）
            rad_kwh = []
            sun_hours = []
            for v in rad_mj:
                if v is None:
                    rad_kwh.append(0.0)
                    sun_hours.append(0.0)
                else:
                    kwh = v / 3.6
                    rad_kwh.append(round(kwh, 2))
                    sun_hours.append(round(kwh, 2))

            # 日均最高气温（用于温度折损）
            temp_valid = [t for t in temps if t is not None]
            avg_tmax = (sum(temp_valid) / len(temp_valid)) if temp_valid else 0.0

            self.finished_ok.emit(resolved_name, lat, lon,
                                  rad_kwh, sun_hours, dates, float(avg_tmax))
        except Exception:
            self.failed.emit("网络连接失败或城市不存在")


# 当前软件版本号；检查更新时与 GitHub 最新 Release 的 tag 比较
APP_VERSION = "3.0.0"
GITHUB_OWNER = "fangyuan7577"
GITHUB_REPO = "fangyuan7577-pv-calc"


def _parse_version(text: str) -> tuple[int, ...]:
    """把 'v2.1.0' / '2.1' / '2.1.0-beta' 解析成可比较的整数元组。

    只取开头的数字段，遇到非数字即停止，保证异常 tag 不会抛错。
    """
    s = (text or "").strip().lstrip("vV")
    parts: list[int] = []
    for seg in s.split("."):
        num = ""
        for ch in seg:
            if ch.isdigit():
                num += ch
            else:
                break
        if num == "":
            break
        parts.append(int(num))
    return tuple(parts)


class UpdateChecker(QThread):
    """后台线程：请求 GitHub Releases 最新版本号，绝不阻塞 UI。"""

    # 成功：(最新版本字符串, 下载页 HTML URL)
    finished_ok = Signal(str, str)
    # 失败：错误信息
    failed = Signal(str)

    def __init__(self, owner: str, repo: str, timeout: float = 10.0, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.repo = repo
        self.timeout = timeout

    def run(self):
        try:
            url = (f"https://api.github.com/repos/{self.owner}/{self.repo}"
                   f"/releases/latest")
            resp = requests.get(
                url, timeout=self.timeout,
                headers={"Accept": "application/vnd.github+json"})
            resp.raise_for_status()
            data = resp.json()
            tag = data.get("tag_name") or ""
            html_url = data.get("html_url") or ""
            if not tag:
                self.failed.emit("未获取到版本信息")
                return
            self.finished_ok.emit(tag, html_url)
        except Exception as e:
            self.failed.emit(f"检查更新失败：{e}")


class MainWindow(QMainWindow):
    def __init__(self, db_path: Path | str | None = None):
        super().__init__()
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.setWindowTitle("光伏项目收益测算器 v3.0")
        self.resize(1240, 820)
        # 标题栏左上角图标：不设的话会显示 Qt 默认图标
        self._setup_window_icon()

        # 支持把 CSV / Excel 文件直接拖进窗口导入
        self.setAcceptDrops(True)

        setup_chinese_font()
        self._setup_style()
        self._setup_menubar()

        # 使用 QSplitter 支持拖拽调整左右比例
        splitter = QSplitter(Qt.Horizontal)
        self.setCentralWidget(splitter)

        left_widget = self._build_left_panel()
        right_widget, right = self._build_right_panel()

        # 把左右加入 Splitter（右侧图表区占主要空间）
        # 左侧参数面板包进 QScrollArea：窗口缩小时出现滚动条，按钮不会被挤没/变形
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)      # 内部控件随宽度自适应
        left_scroll.setWidget(left_widget)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setFrameShape(QFrame.NoFrame)  # 去掉默认边框，视觉更融合
        left_scroll.setMinimumWidth(340)
        # 供“演示模式”隐藏/恢复
        self.left_scroll = left_scroll
        self.splitter = splitter

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 900])  # 默认左右比例，右图更大
        splitter.setCollapsible(0, False)

        # 状态栏
        self._toast("就绪")

        # 绑定实时计算信号 + 回车快捷键（除 name 外，改数字就自动算）
        for spin in self._param_spins().values():
            spin.valueChanged.connect(self.on_calc)
            spin.lineEdit().returnPressed.connect(self.on_calc)
        self.name.returnPressed.connect(self.on_calc)

        # 智能联动：装机容量变动 -> 重估总投资/运维；单价变动 -> 也立即重估
        self.capacity.valueChanged.connect(self._apply_auto_link)
        self.unit_price.valueChanged.connect(self._apply_auto_link)
        self.opex_unit.valueChanged.connect(self._apply_auto_link)

        self.refresh_project_list()

        # 恢复上次草稿并立即计算（若有），让界面直接呈现上次结果；
        # 无草稿时才显示“等待计算…”占位图。
        restored = self._load_draft()
        if not restored:
            self._show_chart_placeholder()
            self.sens_ax.clear()
            draw_placeholder(self.sens_ax, self.dark_mode)
            self.canvas.draw()
            self.sens_canvas.draw()

        # 窗口居中：按主屏幕可用区域计算中心并 move
        self._center_on_screen()

    def showEvent(self, event):
        """窗口首次显示时补一次原生标题栏配色。

        __init__ 里调用 _apply_theme 时窗口尚无 HWND，无法设置 DWM 属性，
        因此必须等窗口真正创建后再设一次。
        """
        super().showEvent(event)
        if not getattr(self, "_titlebar_applied", False):
            self._titlebar_applied = True
            self._apply_native_titlebar(self.dark_mode)


    def _build_left_panel(self):
        """构建左侧参数面板（预设 / 在线数据 / 参数表单 / 按钮 / 历史列表）。"""
        # ---------- 左侧：快捷预设 + 表单 + 按钮 + 历史列表 ----------
        left_widget = QWidget()
        left = QVBoxLayout(left_widget)
        left.setContentsMargins(10, 10, 10, 10)
        left.setSpacing(8)  # 收紧左侧各分组之间的垂直间距

        # 快捷预设场景（顶部工具区）
        preset_group = QGroupBox("快捷预设场景")
        preset_layout = QHBoxLayout(preset_group)
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(["户用光伏典型场景", "工商业典型场景"])
        self.btn_apply_preset = QPushButton("应用预设")
        self.btn_apply_preset.clicked.connect(self.on_apply_preset)
        preset_layout.addWidget(self.preset_combo, 1)
        preset_layout.addWidget(self.btn_apply_preset)
        left.addWidget(preset_group)

        # 在线获取当地辐照数据（Open-Meteo，免鉴权）
        weather_group = QGroupBox("在线辐照数据")
        weather_vbox = QVBoxLayout(weather_group)

        # 省-市 级联选择
        ps_row = QHBoxLayout()
        self.province_combo = QComboBox()
        self.province_combo.addItem(PROVINCE_PLACEHOLDER)
        self.province_combo.addItems(province_names())
        self.city_combo = QComboBox()
        self.city_combo.addItem(CITY_PLACEHOLDER)
        self.province_combo.currentTextChanged.connect(self.on_province_changed)
        self.city_combo.currentTextChanged.connect(self.on_city_changed)
        # 恢复上次的省市选择（需在信号连接、选项就绪之后执行）
        self._restore_city_selection()
        ps_row.addWidget(self.province_combo, 1)
        ps_row.addWidget(self.city_combo, 1)
        weather_vbox.addLayout(ps_row)

        # 经纬度只读显示 + 获取按钮
        lat_row = QHBoxLayout()
        self.latlon_display = QLineEdit("")
        self.latlon_display.setReadOnly(True)
        self.latlon_display.setPlaceholderText("经纬度（获取后只读显示）")
        self.btn_fetch_weather = QPushButton("获取当地数据")
        self.btn_fetch_weather.clicked.connect(self.on_fetch_weather)
        lat_row.addWidget(self.latlon_display, 1)
        lat_row.addWidget(self.btn_fetch_weather)
        weather_vbox.addLayout(lat_row)
        left.addWidget(weather_group)

        form_group = QGroupBox("项目参数")
        self.form = QFormLayout(form_group)
        self.form.setLabelAlignment(Qt.AlignRight)
        self.form.setSpacing(6)
        self.form.setContentsMargins(10, 8, 10, 8)

        self.name = QLineEdit("示例项目")
        self.capacity = self._spin(0.5, 50000, 50, 3, " kW")
        self.hours = self._spin(800, 2600, 1200, 0, " h")
        self.pr = self._spin(0.60, 0.95, 0.80, 2, "")
        self.d1 = self._spin(0, 10, 2, 2, " %")
        self.d2 = self._spin(0, 5, 0.55, 2, " %")
        self.price = self._spin(0.1, 1.5, 0.5, 2, " 元/kWh")
        self.investment = self._spin(1, 5e8, 100000, 0, " 元")
        self.opex = self._spin(0, 1e7, 2000, 0, " 元/年")
        self.years = self._spin(1, 30, 25, 0, " 年")

        # 智能联动：按每瓦单价估算总投资、按每 kW 单价估算运维成本
        self.unit_price = self._spin(0.1, 20.0, DEFAULT_UNIT_PRICE_PER_W, 2, " 元/W")
        self.opex_unit = self._spin(1, 500, DEFAULT_OPEX_PER_KW_YEAR, 0, " 元/kW/年")

        fields = [
            ("项目名称", self.name), ("装机容量", self.capacity),
            ("等效满发小时", self.hours), ("系统效率 PR", self.pr),
            ("首年衰减率", self.d1), ("后续年衰减率", self.d2),
            ("上网电价", self.price), ("总投资", self.investment),
            ("年运维成本", self.opex), ("测算年限", self.years),
        ]
        # 行内校验用的红字标签：{字段名: QLabel}，默认隐藏
        self._inline_error_labels: dict[str, QLabel] = {}
        _field_key_map = {
            id(self.capacity): "capacity", id(self.hours): "hours",
            id(self.pr): "pr", id(self.d1): "d1", id(self.d2): "d2",
            id(self.price): "price", id(self.investment): "investment",
            id(self.opex): "opex", id(self.years): "years",
        }
        for label, w in fields:
            self.form.addRow(label, w)
            # 为需要校验的数值框补一行隐藏红字（不弹窗，就地提示）
            key = _field_key_map.get(id(w))
            if key:
                err_lbl = QLabel("")
                err_lbl.setObjectName("inlineError")
                err_lbl.setStyleSheet("color:#ef4444;font-size:11px;")
                err_lbl.setVisible(False)
                self._inline_error_labels[key] = err_lbl
                self.form.addRow("", err_lbl)
            # 电价输入框旁加小提示
            if w is self.price:
                price_hint = QLabel("*使用参考电价，请以当地电网实际政策为准")
                price_hint.setStyleSheet("color:#94a3b8;font-size:11px;")
                self.form.addRow("", price_hint)

        # 联动开关 + 单价（放在参数表单末尾，紧邻被它驱动的总投资/运维两项）
        self.chk_auto_link = QCheckBox("装机容量变动时自动估算投资与运维")
        self.chk_auto_link.setChecked(True)
        self.chk_auto_link.toggled.connect(self.on_auto_link_toggled)
        self.form.addRow("", self.chk_auto_link)
        self.form.addRow("每瓦单价", self.unit_price)
        self.form.addRow("运维单价", self.opex_unit)

        left.addWidget(form_group)

        # 计算按钮（加入 QSS 强调）
        calc_row = QHBoxLayout()
        self.btn_calc = QPushButton("立即计算")
        self.btn_calc.setObjectName("btnCalc")
        self.btn_calc.clicked.connect(self.on_calc)
        self.btn_reset = QPushButton("恢复默认")
        self.btn_reset.setObjectName("btnReset")
        self.btn_reset.clicked.connect(self.on_reset)
        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("btnClear")
        self.btn_clear.clicked.connect(self.on_clear)
        calc_row.addWidget(self.btn_calc)
        calc_row.addWidget(self.btn_reset)
        calc_row.addWidget(self.btn_clear)
        left.addLayout(calc_row)

        # 历史记录（保存/加载/删除已移至菜单栏“项目”，备份/恢复在“文件>数据库操作”）
        hist_group = QGroupBox("历史项目")
        hist_layout = QVBoxLayout(hist_group)

        # 搜索框：按项目名实时过滤历史列表
        self.hist_search = QLineEdit()
        self.hist_search.setPlaceholderText("搜索项目名称…")
        self.hist_search.setClearButtonEnabled(True)
        self.hist_search.textChanged.connect(self._apply_history_filter)
        hist_layout.addWidget(self.hist_search)

        self.hist_list = QListWidget()
        self.hist_list.setMinimumHeight(190)  # 至少可见约 5 条记录
        # 支持 Ctrl / Shift 多选，供“一键对比”选两条方案
        self.hist_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.hist_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.hist_list.customContextMenuRequested.connect(
            self._show_history_context_menu)
        self.hist_list.itemDoubleClicked.connect(self.on_history_double_clicked)
        self.hist_list.itemClicked.connect(self.on_history_clicked)
        hist_layout.addWidget(self.hist_list)

        # 对比按钮：需正好选中两条历史记录（Ctrl 多选）
        self.btn_compare = QPushButton("图表对比（Ctrl 选中两个方案）")
        self.btn_compare.setObjectName("btnCompare")
        self.btn_compare.setToolTip(
            "按住 Ctrl 在历史记录中选中两个方案，点击后右侧叠加两条现金流折线")
        self.btn_compare.clicked.connect(self.on_compare_selected)
        # 选中数量变化时同步按钮可用状态，避免用户点了才被告知选错
        self.hist_list.itemSelectionChanged.connect(self._update_compare_button)
        hist_layout.addWidget(self.btn_compare)
        left.addWidget(hist_group, 1)  # stretch 让历史列表占据剩余全部高度
        # 初始状态（无选中）就禁用对比按钮
        self._update_compare_button()

        return left_widget

    def _build_right_panel(self):
        """构建右侧结果区（摘要卡片 / 结果文本 / 图表堆叠）。"""
        # ---------- 右侧：结果卡片 + 图表 ----------
        right_widget = QWidget()
        right = QVBoxLayout(right_widget)
        right.setContentsMargins(10, 10, 10, 10)

        # 结果摘要卡片：突出核心指标（IRR / 回本年限等），取代大块 TextEdit
        self.summary_card = QFrame()
        self.summary_card.setObjectName("summaryCard")
        # 两行布局：上面一排指标（6 个），下面一排评级 + 操作按钮。
        # 单行放不下 6 指标 + 徽标 + 3 按钮，会把窗口撑宽到超出屏幕。
        summary_outer = QVBoxLayout(self.summary_card)
        summary_outer.setContentsMargins(16, 10, 16, 10)
        summary_outer.setSpacing(8)

        summary_layout = QHBoxLayout()
        summary_layout.setSpacing(14)
        summary_outer.addLayout(summary_layout)

        def _metric(title):
            box = QVBoxLayout()
            box.setSpacing(2)
            val = QLabel("—")
            val.setObjectName("metricValue")
            # 关键：允许压缩。标签默认的最小宽度是文本宽度，6 个叠加会把
            # 窗口最小宽度顶到 1000+，导致窗口被撑宽、右侧内容超出屏幕。
            val.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            val.setMinimumWidth(0)
            cap = QLabel(title)
            cap.setObjectName("metricCaption")
            cap.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            box.addWidget(val)
            box.addWidget(cap)
            return box, val

        def _vline():
            line = QFrame()
            line.setObjectName("metricSep")
            line.setFrameShape(QFrame.VLine)
            line.setFixedWidth(1)
            return line

        irr_box, self.metric_irr = _metric("IRR")
        payback_box, self.metric_payback = _metric("静态回收期")
        gen_box, self.metric_gen = _metric("首年发电量")
        net_box, self.metric_net = _metric("首年净收益")
        # 环保效益：年减排 CO₂ 与等效植树（按首年发电量折算）
        co2_box, self.metric_co2 = _metric("年减排 CO₂")
        tree_box, self.metric_tree = _metric("等效植树")
        for i, b in enumerate((irr_box, payback_box, gen_box, net_box,
                               co2_box, tree_box)):
            if i:
                summary_layout.addWidget(_vline())
            # 每个指标等分拉伸，窗口变窄时同步收缩而不是撑宽窗口
            summary_layout.addLayout(b, 1)

        # 第二行：评级徽标 + 功能操作按钮
        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        # IRR 红绿灯评级标签：随 IRR 数值实时变色，给「好不好」一个直观结论
        self.irr_badge = QLabel("—")
        self.irr_badge.setObjectName("irrBadge")
        self.irr_badge.setAlignment(Qt.AlignCenter)
        action_row.addWidget(self.irr_badge)
        action_row.addStretch(1)

        # 一键复制摘要：把核心结论拼成一段话复制到剪贴板，便于发微信
        self.btn_copy_summary = QPushButton("复制摘要")
        self.btn_copy_summary.setObjectName("btnCopy")
        self.btn_copy_summary.setToolTip("把首年发电量、回本周期、IRR 等核心结论复制到剪贴板")
        self.btn_copy_summary.clicked.connect(self.on_copy_summary)
        action_row.addWidget(self.btn_copy_summary)

        # 功能操作按钮
        self.btn_sensitivity = QPushButton("敏感度分析")
        self.btn_sensitivity.clicked.connect(self.on_sensitivity)
        self.btn_back_overview = QPushButton("返回概览")
        self.btn_back_overview.clicked.connect(self.on_back_overview)
        self.btn_back_overview.setVisible(False)
        action_row.addWidget(self.btn_sensitivity)
        action_row.addWidget(self.btn_back_overview)

        # 项目健康度雷达图
        self.btn_radar = QPushButton("健康度")
        self.btn_radar.setObjectName("btnRadar")
        self.btn_radar.setToolTip("查看项目五维健康度雷达图（收益率/回本/成本/发电/衰减）")
        self.btn_radar.clicked.connect(self.on_show_radar)
        action_row.addWidget(self.btn_radar)

        # 生成二维码：手机扫码即可带走核心指标
        self.btn_qrcode = QPushButton("二维码")
        self.btn_qrcode.setObjectName("btnQrcode")
        self.btn_qrcode.setToolTip("把核心指标生成二维码，扫码即可保存到手机")
        self.btn_qrcode.clicked.connect(self.on_show_qrcode)
        action_row.addWidget(self.btn_qrcode)

        # 演示模式（F11）：隐藏左侧参数面板，图表铺满，适合汇报
        self.btn_present = QPushButton("演示模式")
        self.btn_present.setObjectName("btnPresent")
        self.btn_present.setToolTip("隐藏左侧参数面板，图表铺满全屏（F11）")
        self.btn_present.clicked.connect(self.on_toggle_presentation)
        action_row.addWidget(self.btn_present)

        summary_outer.addLayout(action_row)

        right.addWidget(self.summary_card)

        # 详细结果文本（紧凑；关闭滚动条，避免卡片里出现多余的竖滚动条）
        self.result = QTextEdit()
        self.result.setObjectName("resultCard")
        self.result.setReadOnly(True)
        self.result.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        # 高度随文本行数自适应（下限 112 / 上限 260），避免内容被截断又留白过多
        self.result.document().documentLayout().documentSizeChanged.connect(
            self._fit_result_height)
        self.result.setPlainText("填写参数后，数据将自动更新。")
        self._fit_result_height()
        right.addWidget(self.result)

        self.fig = Figure(figsize=(8, 5), tight_layout=True)
        self.ax1 = self.fig.add_subplot(121)
        self.ax2 = self.fig.add_subplot(122)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # 敏感度分析专用画布（单图）
        self.sens_fig = Figure(figsize=(8, 5), tight_layout=True)
        self.sens_ax = self.sens_fig.add_subplot(111)
        self.sens_canvas = FigureCanvasQTAgg(self.sens_fig)
        self.sens_canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # 用堆叠控件在“概览双图”和“敏感度图”之间切换
        self.chart_stack = QStackedWidget()
        self.chart_stack.addWidget(self.canvas)       # index 0：概览
        self.chart_stack.addWidget(self.sens_canvas)  # index 1：敏感度

        # 方案对比专用画布（单图，两条折线）
        self.cmp_fig = Figure(figsize=(8, 5), tight_layout=True)
        self.cmp_ax = self.cmp_fig.add_subplot(111)
        self.cmp_canvas = FigureCanvasQTAgg(self.cmp_fig)
        self.cmp_canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.chart_stack.addWidget(self.cmp_canvas)   # index 2：方案对比

        # 项目健康度雷达图（单图，极坐标）
        self.radar_fig = Figure(figsize=(8, 5), tight_layout=True)
        self.radar_ax = self.radar_fig.add_subplot(111, projection="polar")
        self.radar_canvas = FigureCanvasQTAgg(self.radar_fig)
        self.radar_canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.chart_stack.addWidget(self.radar_canvas)  # index 3：健康度雷达

        right.addWidget(self.chart_stack, stretch=1)

        return right_widget, right

    def _setup_window_icon(self):
        """设置窗口图标（标题栏左上角 + 任务栏）。

        优先用 .ico（含 16/24/32/48 多尺寸，Windows 各场景自动挑选合适档位）；
        打包后从 _MEIPASS/assets 读取，开发环境从项目 assets 目录读取。
        同时设置到 QApplication，保证任务栏与 Alt+Tab 也一致。
        """
        base = getattr(sys, "_MEIPASS", None)
        if base:
            assets_dir = Path(base) / "assets"
        else:
            # main_window.py 位于 src/，assets/ 与 src/ 同级
            assets_dir = Path(__file__).resolve().parent.parent / "assets"

        icon_path = assets_dir / "pv-calc.ico"
        if not icon_path.exists():
            icon_path = assets_dir / "pv-calc.png"
        if not icon_path.exists():
            return

        icon = QIcon(str(icon_path))
        if icon.isNull():
            return
        self.setWindowIcon(icon)
        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(icon)

    def _center_on_screen(self):
        """把主窗口移动到当前屏幕（可用区域）正中央。"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        # 用 availableGeometry 排除任务栏/菜单栏占用
        geo = screen.availableGeometry()
        frame = self.frameGeometry()
        frame.moveCenter(geo.center())
        self.move(frame.topLeft())

    # ---------------- 拖拽导入 CSV / Excel ----------------
    SUPPORTED_DROP_SUFFIXES = (".csv", ".xlsx", ".xlsm")

    def dragEnterEvent(self, event):
        """只接受 CSV / Excel 文件，其他类型直接拒绝。"""
        mime = event.mimeData()
        if not mime.hasUrls():
            event.ignore()
            return
        for url in mime.urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if p.suffix.lower() in self.SUPPORTED_DROP_SUFFIXES:
                    event.acceptProposedAction()
                    self._toast(
                        f"松开即可导入：{p.name}", 2000)
                    return
        event.ignore()

    def dragMoveEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        """拖入文件后：解析并填入参数，弹窗提示导入结果。"""
        mime = event.mimeData()
        if not mime.hasUrls():
            event.ignore()
            return
        files = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]
        target = next((f for f in files
                       if f.suffix.lower() in self.SUPPORTED_DROP_SUFFIXES), None)
        if target is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self.import_file(target)

    def import_file(self, path: Path | str) -> None:
        """导入单个 CSV / Excel 文件：填入表单并（若为多行）提示批量入口。

        - 单行数据：直接填入左侧输入框并计算，弹「已成功导入」提示
        - 多行数据：提示用户改用「文件 → Excel 批量处理」批量计算
        """
        p = Path(path)
        suffix = p.suffix.lower()
        try:
            if suffix == ".csv":
                rows = self._read_csv_rows(p)
            else:
                rows, _errs = read_batch_rows(p)
        except Exception as e:
            self._warn("导入失败",
                                f"无法解析文件 {p.name}：\n{e}")
            return

        if not rows:
            self._warn("导入失败",
                                f"{p.name} 中没有找到可用的参数行。\n\n"
                                "CSV 需包含表头：客户名称,装机容量(kW),"
                                "等效满发小时(h),电价(元/kWh),总投资(元),"
                                "年运维成本(元),测算年限(年)")
            return

        if len(rows) > 1:
            # 多行属于批量场景，交给专门的批量流程
            answer = QMessageBox.question(
                self, "检测到多行数据",
                f"{p.name} 中有 {len(rows)} 个方案。\n\n"
                f"是否改用「Excel 批量处理」一次性计算并导出汇总表？\n"
                f"（选择“否”则只导入第一行到当前界面）",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if answer == QMessageBox.Yes:
                self._run_batch(rows)
                return

        first = rows[0]
        # 回填到表单（屏蔽信号，最后统一算一次）
        self._fill_form_from_params(first)
        self.on_calc()
        self._toast(f"已成功导入 {p.name}", 5000)
        QMessageBox.information(
            self, "导入成功",
            f"已成功导入 {p.name}\n\n项目：{first['name']}\n"
            f"装机容量：{first['capacity']:g} kW\n"
            f"电价：{first['price']:g} 元/kWh")

    def _fill_form_from_params(self, p: dict):
        """把参数字典回填到左侧表单（不触发多次计算）。"""
        spins = self._param_spins()
        for spin in spins.values():
            spin.blockSignals(True)
        try:
            self.name.setText(str(p.get("name", "")))
            for key, spin in spins.items():
                if key in p:
                    spin.setValue(p[key])
        finally:
            for spin in spins.values():
                spin.blockSignals(False)
        self._clear_red_borders()

    def _read_csv_rows(self, path: Path) -> list[dict]:
        """读取 CSV 参数文件（解析逻辑统一在 batch_excel.read_csv_rows）。"""
        return read_csv_rows(path)

    def _prefs(self) -> QSettings:
        """用户偏好存储（深色模式 / 上次选择的省市）。

        使用 organization/application 定位注册表或 ini，随用户漫游保存，
        与项目数据库 projects.db 相互独立。
        """
        return QSettings("fangyuan7577", "PVCalc")

    def _load_prefs(self):
        """读取上次的深色模式与省市选择，供启动时恢复。"""
        prefs = self._prefs()
        self._pref_dark = prefs.value("ui/dark_mode", False, type=bool)
        self._pref_province = prefs.value("ui/province", "", type=str)
        self._pref_city = prefs.value("ui/city", "", type=str)

    def _save_pref(self, key: str, value):
        """写入单项偏好；读取失败时不阻塞 UI。"""
        try:
            self._prefs().setValue(key, value)
        except Exception:
            pass

    def _restore_city_selection(self):
        """启动时恢复上次的省市选择；城市选项随省份联动重建。"""
        if not self._pref_province:
            return
        idx = self.province_combo.findText(self._pref_province)
        if idx < 0:
            return
        self.province_combo.setCurrentIndex(idx)   # 触发 on_province_changed 重建城市列表
        if self._pref_city:
            cidx = self.city_combo.findText(self._pref_city)
            if cidx >= 0:
                self.city_combo.setCurrentIndex(cidx)

    def _setup_style(self):
        # 恢复上次的深色模式选择，首次启动默认浅色
        self._load_prefs()
        self.dark_mode = False
        self._last_chart_data = None  # 缓存最近一次绘图数据，供切换主题时重绘
        self._last_sens_data = None   # 缓存敏感度分析数据，供切换主题时重绘
        self._local_temperature = None  # 联网获取的当地日均最高温，用于计算温度折损
        self._apply_theme(self._pref_dark)

    def _apply_theme(self, dark: bool):
        """读取对应 QSS 并应用到整个 QApplication（若拿不到 app 则退回窗口级）。"""
        self.dark_mode = dark
        qss_name = "style_dark.qss" if dark else "style.qss"
        qss_path = resource_path(qss_name)
        if not qss_path.exists():
            return
        qss = qss_path.read_text(encoding="utf-8")
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(qss)   # 全局生效
        else:
            self.setStyleSheet(qss)  # 兜底
        # 同步 Windows 系统标题栏配色（深色主题时标题栏也变深，避免上白下黑割裂）
        self._apply_native_titlebar(dark)

    def _apply_native_titlebar(self, dark: bool):
        """让操作系统标题栏跟随应用主题（仅 Windows，其他平台静默跳过）。

        通过 DWM API 设置「深色标题栏」属性；老系统或非 Windows 上调用失败
        时忽略异常，不影响软件主体功能。
        """
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = int(self.winId())
            # DWMWA_USE_IMMERSIVE_DARK_MODE：Win10 20H1+ 为 20，更早版本为 19
            DWMWA_USE_IMMERSIVE_DARK_MODE = 20
            value = ctypes.c_int(1 if dark else 0)
            dwmapi = ctypes.windll.dwmapi
            for attr in (DWMWA_USE_IMMERSIVE_DARK_MODE, 19):
                hr = dwmapi.DwmSetWindowAttribute(
                    wintypes.HWND(hwnd), ctypes.c_uint(attr),
                    ctypes.byref(value), ctypes.sizeof(value))
                if hr == 0:
                    break
            # 通知系统重绘标题栏
            ctypes.windll.user32.SetWindowPos(
                wintypes.HWND(hwnd), None, 0, 0, 0, 0,
                0x0002 | 0x0001 | 0x0004 | 0x0020)  # SWP_NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
        except Exception:
            pass

    def on_toggle_theme(self, checked: bool):
        self._apply_theme(bool(checked))
        self._save_pref("ui/dark_mode", bool(checked))   # 记住深浅色选择
        self._redraw_charts()  # 主题变化后按新模式重绘图表
        self._toast(
            "已切换为深色模式" if checked else "已切换为浅色模式", 3000)

    def _redraw_charts(self):
        """按当前 self.dark_mode 重绘图表；无数据时显示“等待计算…”占位。"""
        data = getattr(self, "_last_chart_data", None)
        if data is not None:
            years_axis, gens, cum = data
            self.ax1.clear()
            self.ax2.clear()
            draw_generation_chart(self.ax1, years_axis, gens,
                                  is_dark_mode=self.dark_mode)
            draw_cashflow_chart(self.ax2, years_axis, cum,
                                is_dark_mode=self.dark_mode)
        else:
            # 还没算过：显示主题自适应的“等待计算…”占位（不显示 0.0–1.0 坐标轴）
            self._show_chart_placeholder()
        self.canvas.draw()

        # 敏感度图也按新主题重绘（若有缓存数据）
        sens = getattr(self, "_last_sens_data", None)
        if sens is not None:
            price_pcts, irr_pcts = sens
            self.sens_ax.clear()
            plot_sensitivity(self.sens_ax, price_pcts, irr_pcts,
                             is_dark_mode=self.dark_mode)
            self.sens_canvas.draw()
        else:
            self.sens_ax.clear()
            draw_placeholder(self.sens_ax, self.dark_mode)
            self.sens_canvas.draw()

        # 方案对比图也按新主题重绘（若有缓存数据），否则会残留旧主题底色
        cmp_data = getattr(self, "_last_cmp_data", None)
        if cmp_data is not None:
            label_a, cum_a, label_b, cum_b = cmp_data
            self.cmp_ax.clear()
            draw_compare_chart(self.cmp_ax, label_a, cum_a, label_b, cum_b,
                               is_dark_mode=self.dark_mode)
        else:
            self.cmp_ax.clear()
            self.cmp_ax.set_facecolor(chart_bg(self.dark_mode))
            self.cmp_ax.set_xticks([])
            self.cmp_ax.set_yticks([])
        self.cmp_canvas.draw()

        # 健康度雷达图也按新主题重绘
        radar_data = getattr(self, "_last_radar_data", None)
        self.radar_ax.clear()
        if radar_data is not None:
            labels, values = radar_data
            draw_radar_chart(self.radar_ax, labels, values,
                             is_dark_mode=self.dark_mode)
        else:
            self.radar_ax.set_facecolor(chart_bg(self.dark_mode))
            self.radar_ax.set_xticks([])
            self.radar_ax.set_yticks([])
        self.radar_canvas.draw()

    def _show_chart_placeholder(self):
        """概览双图无数据时的占位：左“等待计算…”，右空白，避免默认坐标轴。"""
        self.ax1.clear()
        self.ax2.clear()
        draw_placeholder(self.ax1, self.dark_mode)
        # 右侧保持空白同底色，避免出现 0.0-1.0 坐标轴
        self.ax2.set_facecolor(chart_bg(self.dark_mode))
        self.ax2.set_xticks([])
        self.ax2.set_yticks([])
        for spine in self.ax2.spines.values():
            spine.set_visible(False)

    def _reset_summary_metrics(self):
        for lbl in (self.metric_irr, self.metric_payback,
                    self.metric_gen, self.metric_net,
                    self.metric_co2, self.metric_tree):
            lbl.setText("—")
        self._update_irr_badge(None)
        self._last_summary = None

    def _update_irr_badge(self, irr_pct):
        """按 IRR 数值刷新红绿灯评级标签的文字与配色对象名。"""
        level, text = rate_irr(irr_pct)
        self.irr_badge.setText(text)
        # 用 setProperty 配合 QSS 属性选择器切换配色，避免内联硬编码颜色
        self.irr_badge.setProperty("level", level)
        style = self.irr_badge.style()
        if style is not None:
            style.unpolish(self.irr_badge)
            style.polish(self.irr_badge)

    def on_auto_link_toggled(self, checked: bool):
        """开关「智能联动」；关闭时不影响用户已填的数值。"""
        self.unit_price.setEnabled(bool(checked))
        self.opex_unit.setEnabled(bool(checked))
        if checked:
            self._apply_auto_link()

    def _apply_auto_link(self, *args):
        """按当前装机容量与单价，重估总投资与年运维成本并回填。

        - 受「智能联动」开关控制，关闭时直接返回，不覆盖用户手填值
        - 屏蔽被写入控件的信号，避免 setValue 再触发 on_calc 形成多次计算
        """
        if not self.chk_auto_link.isChecked():
            return
        cap = self.capacity.value()
        inv = estimate_investment(cap, self.unit_price.value())
        opx = estimate_opex(cap, self.opex_unit.value())
        # 夹到控件合法区间
        inv = max(self.investment.minimum(), min(self.investment.maximum(), inv))
        opx = max(self.opex.minimum(), min(self.opex.maximum(), opx))
        for spin, val in ((self.investment, inv), (self.opex, opx)):
            spin.blockSignals(True)
            try:
                spin.setValue(val)
            finally:
                spin.blockSignals(False)

    def on_show_radar(self):
        """把右侧图表切换为项目健康度五维雷达图。"""
        scores = getattr(self, "_last_health", None)
        if not scores:
            self._toast("请先完成一次计算再查看健康度", 3000)
            return
        labels = list(HEALTH_DIMENSIONS)
        values = [scores.get(lb, 0.0) for lb in labels]
        # 缓存数据，供切换主题时重绘
        self._last_radar_data = (labels, values)
        self.radar_ax.clear()
        draw_radar_chart(self.radar_ax, labels, values,
                         is_dark_mode=self.dark_mode)
        self.radar_canvas.draw()
        self.chart_stack.setCurrentWidget(self.radar_canvas)
        self.btn_back_overview.setVisible(True)
        self.btn_sensitivity.setVisible(False)

        # 结果区给出分数明细，方便看出短板
        lines = [f"项目健康度评估（{self.name.text() or '当前项目'}）", ""]
        for lb in labels:
            sc = scores.get(lb, 0.0)
            stars = "★" * max(1, round(sc / 20)) if sc > 0 else "—"
            lines.append(f"{lb}：{sc:.0f} 分  {stars}")
        worst = min(labels, key=lambda k: scores.get(k, 0.0))
        best = max(labels, key=lambda k: scores.get(k, 0.0))
        lines += ["", f"最强项：{best}（{scores.get(best, 0):.0f} 分）",
                  f"最弱项：{worst}（{scores.get(worst, 0):.0f} 分），可作为优化重点。"]
        self.result.setPlainText("\n".join(lines))
        self._toast("已生成项目健康度雷达图", 4000)

    def on_show_qrcode(self):
        """把核心指标生成二维码并弹窗展示，手机扫码即可带走。"""
        s = getattr(self, "_last_summary", None)
        if not s:
            self._toast("请先完成一次计算再生成二维码", 3000)
            return
        text = self._build_qr_text(s)
        try:
            img_path = self._make_qrcode_png(text)
        except Exception as e:
            self._warn("生成二维码失败", f"无法生成二维码：{e}")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("扫码带走结果")
        dlg.setFixedWidth(380)
        vbox = QVBoxLayout(dlg)
        vbox.setContentsMargins(22, 18, 22, 16)
        vbox.setSpacing(12)

        # 标题（不用 emoji：部分系统字体缺失会显示成方框）
        title = QLabel("扫码保存核心指标")
        title.setObjectName("qrTitle")
        title.setAlignment(Qt.AlignCenter)
        vbox.addWidget(title)

        hint = QLabel("用手机相机 / 微信扫一扫即可读取")
        hint.setObjectName("qrHint")
        hint.setAlignment(Qt.AlignCenter)
        vbox.addWidget(hint)

        # 二维码：限制在 240px，四周留白，避免占满整屏又过大
        pic = QLabel()
        pm = QPixmap(str(img_path))
        if not pm.isNull():
            pm = pm.scaled(240, 240, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
        pic.setPixmap(pm)
        pic.setAlignment(Qt.AlignCenter)
        pic.setFixedHeight(250)
        vbox.addWidget(pic)

        # 二维码内容预览（可选中复制）
        preview = QLabel(text)
        preview.setObjectName("qrText")
        preview.setWordWrap(True)
        preview.setAlignment(Qt.AlignLeft)
        preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
        vbox.addWidget(preview)

        btn_row = QHBoxLayout()
        btn_save = QPushButton("保存图片")
        btn_save.setObjectName("btnQrSave")
        btn_save.clicked.connect(
            lambda: self._save_qrcode_image(img_path))
        btn_copy = QPushButton("复制文字")
        btn_copy.setObjectName("btnQrCopy")
        btn_copy.clicked.connect(lambda: self._copy_qr_text(text))
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_save)
        btn_row.addWidget(btn_copy)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        vbox.addLayout(btn_row)

        dlg.exec()
        # 关闭后清理临时图片，避免堆积
        try:
            Path(img_path).unlink(missing_ok=True)
        except Exception:
            pass

    def _save_qrcode_image(self, img_path: str):
        """把当前二维码另存为用户指定位置（弹窗关闭前可用）。"""
        default = f"{self.name.text() or '光伏项目'}_二维码.png"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存二维码", default, "PNG 图片 (*.png)")
        if not path:
            return
        try:
            import shutil
            shutil.copyfile(img_path, path)
            self._toast(f"二维码已保存：{path}", 5000)
        except Exception as e:
            self._warn("保存失败", str(e))

    def _build_qr_text(self, s: dict) -> str:
        """把核心指标拼成适合手机阅读的短文（二维码内容）。"""
        payback_txt = "无法回收" if s["payback"] is None else f"{s['payback']:.2f} 年"
        irr_txt = "无法计算" if s["irr_pct"] is None else f"{s['irr_pct']:.1f}%"
        return (
            f"【{s['name']}】光伏项目测算\n"
            f"装机 {s['capacity']:g}kW / {s['years']}年\n"
            f"年发电 {s['first_gen']:,.0f} 度\n"
            f"年净收益 {s['first_net']:,.0f} 元\n"
            f"总收益 {s.get('total_net', 0):,.0f} 元\n"
            f"回本 {payback_txt} | IRR {irr_txt}"
        )

    def _make_qrcode_png(self, text: str) -> str:
        """把文本渲染成二维码 PNG，返回临时文件路径。

        用主题深蓝而非纯黑，白底 + 4 模块静默区，保证手机扫描成功率。
        """
        import qrcode
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=4,          # 标准静默区为 4 个模块，2 偏少易扫不出
        )
        qr.add_data(text)
        qr.make(fit=True)
        # 深蓝前景（与软件主色同系），比纯黑更柔和且对比度仍然充足
        img = qr.make_image(fill_color="#1e293b", back_color="white")
        tmp = Path(self.db_path).parent / "_qrcode_tmp.png"
        img.save(str(tmp))
        return str(tmp)

    def _copy_qr_text(self, text: str):
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
            self._toast("二维码文字已复制到剪贴板", 3000)

    def on_copy_summary(self):
        """把核心结论拼成一段话复制到剪贴板，便于直接粘贴到聊天工具。"""
        s = getattr(self, "_last_summary", None)
        if not s:
            self._toast("请先完成一次计算再复制摘要", 3000)
            return
        payback_txt = "无法回收" if s["payback"] is None else f"{s['payback']:.2f} 年"
        irr_txt = "无法计算" if s["irr_pct"] is None else f"{s['irr_pct']:.1f}%"
        _, verdict = rate_irr(s["irr_pct"])
        text = (
            f"【{s['name']}】光伏项目测算摘要\n"
            f"装机容量：{s['capacity']:g} kW，测算年限 {s['years']} 年\n"
            f"首年发电量：{s['first_gen']:,.0f} 度"
            f"（{s['first_gen'] / 10000:.2f} 万度）\n"
            f"首年净收益：{s['first_net']:,.0f} 元\n"
            f"静态回本周期：{payback_txt}\n"
            f"IRR：{irr_txt}（{verdict}）"
        )
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
            self._toast("摘要已复制到剪贴板", 4000)
        else:
            self._toast("复制失败：无法访问剪贴板", 4000)

    def on_compare_selected(self):
        """对比历史列表里选中的两个方案：右侧画累计现金流对比图并给出差值。"""
        items = self.hist_list.selectedItems()
        if len(items) != 2:
            QMessageBox.information(
                self, "请选择两个方案",
                "请按住 Ctrl 在历史记录中选中恰好两条记录，再点击“对比选中的两个方案”。")
            return
        # 按历史列表显示顺序（即 id 顺序）排序，避免结果随点击先后顺序漂移
        items = sorted(items, key=self.hist_list.row)
        data = []
        for it in items:
            pid = it.data(Qt.UserRole)
            p = load_project(pid, db_path=self.db_path) if pid is not None else None
            if p is None:
                self._toast(f"项目 {pid} 不存在，无法对比", 3000)
                return
            gens = yearly_generation(p["capacity"], p["hours"], p["pr"],
                                     p["d1"], p["d2"], p["years"])
            nets = yearly_net_income(gens, p["price"], p["opex"])
            cum = cumulative_cashflow(p["investment"], nets)
            irr = calculate_irr(p["investment"], nets)
            data.append({
                "name": p["name"], "cum": cum, "irr": irr,
                "first_net": nets[0], "total_net": sum(nets),
                "final_cum": cum[-1],
                "payback": static_payback(p["investment"], nets),
                "investment": p["investment"],
            })

        # 统一按较长年限对齐横轴（短的方案末端保持末值，便于同图比较）
        a, b = data
        n = max(len(a["cum"]), len(b["cum"]))
        cum_a = list(a["cum"]) + [a["cum"][-1]] * (n - len(a["cum"]))
        cum_b = list(b["cum"]) + [b["cum"][-1]] * (n - len(b["cum"]))

        self.cmp_ax.clear()
        draw_compare_chart(self.cmp_ax, a["name"], cum_a, b["name"], cum_b,
                           is_dark_mode=self.dark_mode)
        self.cmp_canvas.draw()
        # 缓存对比数据，供切换深浅色时按新主题重绘
        self._last_cmp_data = (a["name"], cum_a, b["name"], cum_b)
        self.chart_stack.setCurrentWidget(self.cmp_canvas)
        self.btn_back_overview.setVisible(True)
        self.btn_sensitivity.setVisible(False)

        # 文字差值：让“B 比 A 多赚多少”一眼可见
        def fmt_irr(v):
            return "无法计算" if v is None else f"{v * 100:.2f}%"

        def fmt_pb(v):
            return "无法回收" if v is None else f"{v:.2f} 年"

        diff_final = b["final_cum"] - a["final_cum"]
        diff_first = b["first_net"] - a["first_net"]

        # 谁先穿过 0 轴（回本节点），这是对比图最想回答的问题
        def _cross_year(cum_list):
            for idx, v in enumerate(cum_list, start=1):
                if v >= 0:
                    return idx
            return None

        cross_a = _cross_year(a["cum"])
        cross_b = _cross_year(b["cum"])
        if cross_a is None and cross_b is None:
            cross_note = "两个方案在测算年限内都未回本。"
        elif cross_a is None:
            cross_note = f"{b['name']} 第 {cross_b} 年回本；{a['name']} 测算期内未回本。"
        elif cross_b is None:
            cross_note = f"{a['name']} 第 {cross_a} 年回本；{b['name']} 测算期内未回本。"
        elif cross_a == cross_b:
            cross_note = f"两个方案都在第 {cross_a} 年回本。"
        else:
            earlier = a["name"] if cross_a < cross_b else b["name"]
            gap = abs(cross_a - cross_b)
            cross_note = (f"{earlier} 先回本：第 {min(cross_a, cross_b)} 年穿过 0 轴，"
                          f"比另一方案早 {gap} 年。")

        lines = [
            f"方案对比（{a['name']}  →  {b['name']}）",
            "",
            f"{'':12s}{a['name']:>14s}{b['name']:>16s}",
            f"{'总投资':12s}{a['investment']:>16,.0f}{b['investment']:>16,.0f}",
            f"{'首年净收益':12s}{a['first_net']:>16,.0f}{b['first_net']:>16,.0f}",
            f"{'静态回收期':12s}{fmt_pb(a['payback']):>15s}{fmt_pb(b['payback']):>16s}",
            f"{'IRR':12s}{fmt_irr(a['irr']):>15s}{fmt_irr(b['irr']):>16s}",
            f"{'末年累计现金流':12s}{a['final_cum']:>14,.0f}{b['final_cum']:>16,.0f}",
            "",
            f"回本节点：{cross_note}",
            f"结论：在相同测算年限内，{b['name']} 的累计现金流比 {a['name']} "
            f"{'多' if diff_final >= 0 else '少'} {abs(diff_final):,.0f} 元；"
            f"首年净收益{'多' if diff_first >= 0 else '少'} {abs(diff_first):,.0f} 元。",
        ]
        self.result.setPlainText("\n".join(lines))
        self._toast("已生成方案对比图", 4000)

    def on_sensitivity(self):
        """电价敏感度分析：电价 -20%~+20%（步长 5%，共 9 点），算各点 IRR。"""
        try:
            p = self.collect()
            errors = self._inline_validate(show=True)
            if errors:
                self.result.setPlainText(
                    "参数有误，请按红字提示修正后再做敏感度分析：\n"
                    + "\n".join(f"- {m}" for m in errors.values()))
                return

            base_price = p["price"]          # ← 当前电价基准值（仅用于展示）
            price_pcts = DEFAULT_PRICE_PCTS
            # 浮动模拟与各点 IRR 计算下沉到 calculator.sensitivity_irr
            irr_pcts = sensitivity_irr(
                p["capacity"], p["hours"], p["pr"], p["d1"], p["d2"],
                p["years"], base_price, p["opex"], p["investment"],
                price_pcts=price_pcts, peak_temp_c=self._local_temperature)

            # 交给 charts.py 绘图
            self.sens_ax.clear()
            plot_sensitivity(self.sens_ax, price_pcts, irr_pcts,
                             is_dark_mode=self.dark_mode)
            self.sens_canvas.draw()

            # 缓存数据 + 切到敏感度页
            self._last_sens_data = (price_pcts, irr_pcts)
            self.chart_stack.setCurrentWidget(self.sens_canvas)
            self.btn_back_overview.setVisible(True)
            self.btn_sensitivity.setVisible(False)

            # 结果区给出数值摘要
            lines = [f"电价敏感度分析（基准电价 {base_price:.3f} 元/kWh）"]
            for pct, irr_pct in zip(price_pcts, irr_pcts):
                tag = "（基准）" if pct == 0 else ""
                irr_txt = "无法计算" if irr_pct is None else f"{irr_pct:.2f}%"
                lines.append(f"电价 {pct:+d}%{tag}：IRR {irr_txt}")
            self.result.setPlainText("\n".join(lines))
            self._toast("已生成电价敏感度分析图", 4000)
        except Exception as e:
            self.result.setPlainText(f"敏感度分析失败：{e}")
            self._warn("输入错误",
                                "请输入合法的数字，并检查参数是否合理。")

    def _fit_result_height(self, *args):
        """按文档实际高度调整结果框高度（夹在 112~260 之间），防止内容被裁掉。

        以 documentSizeChanged 槽的身份被调用时会传入 QSizeF；也允许无参直接调用。
        窗口销毁后信号可能仍残留一次投递，故先做存活检查再访问控件。
        """
        try:
            doc = self.result.document()
            h = int(doc.size().height()) + 2 * self.result.frameWidth() + 16
            self.result.setFixedHeight(max(112, min(260, h)))
        except (AttributeError, RuntimeError):
            # 控件已随窗口销毁（如测试中批量创建/回收），忽略该次回调
            pass

    def on_back_overview(self):
        """从敏感度图返回概览双图。"""
        self.chart_stack.setCurrentWidget(self.canvas)
        self.btn_back_overview.setVisible(False)
        self.btn_sensitivity.setVisible(True)

    def on_province_changed(self, province):
        """省份变化 -> 城市下拉框联动刷新为该省主要城市。"""
        self.city_combo.blockSignals(True)
        try:
            self.city_combo.clear()
            cities = city_names(province) if province != PROVINCE_PLACEHOLDER else []
            if cities:
                self.city_combo.addItems(cities)
            else:
                self.city_combo.addItem(CITY_PLACEHOLDER)
        finally:
            self.city_combo.blockSignals(False)
        # 记住省份选择（城市选择在 on_city_changed 中记录）
        if province and province != PROVINCE_PLACEHOLDER:
            self._save_pref("ui/province", province)
            self._save_pref("ui/city", "")

    def on_city_changed(self, city):
        """城市变化 -> 记住当前选择的城市，供下次启动恢复。"""
        self._save_pref("ui/city", city if city != CITY_PLACEHOLDER else "")

    def on_fetch_weather(self):
        """点击“获取当地数据”：读城市下拉框，后台线程请求，绝不阻塞 UI。"""
        province = self.province_combo.currentText()
        city = self.city_combo.currentText().strip()
        if (province == PROVINCE_PLACEHOLDER or not city
                or city == CITY_PLACEHOLDER):
            self._warn("输入错误", "❌ 城市不存在或网络请求失败，请检查")
            return
        # 防止重复点击时重复开线程
        worker = getattr(self, "_weather_worker", None)
        if worker is not None and worker.isRunning():
            self._toast("正在获取中，请稍候…", 2000)
            return

        self.btn_fetch_weather.setEnabled(False)
        self.btn_fetch_weather.setText("获取中…")
        self._toast(f"正在获取「{city}」的气象数据…")

        # geocoding 用去掉“市/省”后缀的纯地名，提升命中率
        query_city = city.replace("市", "").replace("省", "")

        self._weather_worker = WeatherWorker(query_city)
        self._weather_worker.finished_ok.connect(self._on_weather_ok)
        self._weather_worker.failed.connect(self._on_weather_failed)
        self._weather_worker.finished.connect(self._restore_fetch_button)
        self._weather_worker.start()

    def _restore_fetch_button(self):
        self.btn_fetch_weather.setEnabled(True)
        self.btn_fetch_weather.setText("获取当地数据")

    def _on_weather_ok(self, city, lat, lon, rad_kwh, sun_hours, dates, avg_tmax):
        """子线程成功回调（主线程）：回填经纬度、辐照等效小时、温度、省-市参考电价。"""
        province = self.province_combo.currentText()
        sel_city = self.city_combo.currentText()
        self._fetched_weather = {
            "city": city, "lat": lat, "lon": lon,
            "radiation_kwh": rad_kwh, "sun_hours": sun_hours, "dates": dates,
            "avg_tmax": avg_tmax,
        }
        # 记录本地的温度，供 on_calc 的温度折损（由 calculator.yearly_generation 承担）
        self._local_temperature = avg_tmax
        print(f"[Open-Meteo] 城市：{city}  经纬度：({lat}, {lon})  日均最高温：{avg_tmax:.1f}℃")

        # ---- 1) 经纬度只读回填 ----
        self.latlon_display.setText(f"{lat:.4f}, {lon:.4f}")

        # ---- 2) 辐照换算：日均辐照×365 -> 年均等效满发小时（温度折损在计算阶段做，避免重复折算）----
        valid = [v for v in rad_kwh if v and v > 0]
        if not valid:
            self._on_weather_failed("无有效辐照数据")
            return
        avg_daily = sum(valid) / len(valid)          # kWh/m²/日 ≈ 日均等效小时
        annual_hours = avg_daily * 365               # 年均等效满发小时 (h/年)

        # 回填到 self.hours（夹到控件合法区间），屏蔽信号不触发计算
        lo, hi = self.hours.minimum(), self.hours.maximum()
        target = max(lo, min(hi, round(annual_hours)))
        self.hours.blockSignals(True)
        try:
            self.hours.setValue(target)
        finally:
            self.hours.blockSignals(False)

        # ---- 3) 电价回填：按“省-市”取参考电价 ----
        price = get_price(province, sel_city)
        if price is not None:
            self.price.blockSignals(True)
            try:
                self.price.setValue(price)
            finally:
                self.price.blockSignals(False)
            status = (f"✅ 已成功获取 {sel_city} 气象数据（日照/温度 {avg_tmax:.1f}℃）"
                      f"及 {province} 参考电价 {price:.2f} 元/kWh")
        else:
            status = (f"✅ 已成功获取 {sel_city} 气象数据（日照/温度 {avg_tmax:.1f}℃）；"
                      f"未匹配到参考电价，请手动输入")

        self._toast(status, 8000)

    def _on_weather_failed(self, message):
        self._toast("获取失败", 3000)
        self._warn("获取失败", "❌ 城市不存在或网络请求失败，请检查")

    def _setup_menubar(self):
        menubar = self.menuBar()
        file_menu = menubar.addMenu("文件")

        # 导出数据（子菜单）
        export_menu = file_menu.addMenu("导出数据")
        export_csv_action = export_menu.addAction("导出 CSV")
        export_csv_action.triggered.connect(self.on_export_csv)
        export_html_action = export_menu.addAction("导出 HTML")
        export_html_action.setShortcut("Ctrl+E")          # Ctrl+E 导出 HTML 报告
        export_html_action.triggered.connect(self.on_export_html)
        export_html_dark_action = export_menu.addAction("导出 HTML（深色版）")
        export_html_dark_action.triggered.connect(
            lambda: self._export_html_with_theme(True))

        # Excel 批量处理（子菜单）
        batch_menu = file_menu.addMenu("Excel 批量处理")
        batch_import_action = batch_menu.addAction("导入 Excel 并批量计算")
        batch_import_action.triggered.connect(self.on_batch_import)
        batch_template_action = batch_menu.addAction("导出 Excel 模板")
        batch_template_action.triggered.connect(self.on_export_batch_template)

        # 数据库操作（子菜单）
        db_menu = file_menu.addMenu("数据库操作")
        backup_action = db_menu.addAction("备份数据")
        backup_action.triggered.connect(self.on_backup)
        restore_action = db_menu.addAction("恢复数据")
        restore_action.triggered.connect(self.on_restore)

        file_menu.addSeparator()
        exit_action = file_menu.addAction("退出")
        exit_action.triggered.connect(self.close)

        # 项目菜单：保存 / 加载 / 删除（原左侧历史区按钮）
        project_menu = menubar.addMenu("项目")
        save_action = project_menu.addAction("保存当前项目")
        save_action.setShortcut("Ctrl+S")                 # Ctrl+S 保存当前项目
        save_action.triggered.connect(self.on_save)
        load_action = project_menu.addAction("加载选中项目")
        load_action.triggered.connect(self.on_load)
        delete_action = project_menu.addAction("删除选中项目")
        delete_action.triggered.connect(self.on_delete)

        help_menu = menubar.addMenu("帮助")
        about_action = help_menu.addAction("关于")
        about_action.triggered.connect(self._show_about)
        help_doc_action = help_menu.addAction("使用帮助")
        help_doc_action.setShortcut("F1")                 # F1 打开帮助文档
        help_doc_action.triggered.connect(self.on_show_help)
        update_action = help_menu.addAction("检查更新")
        update_action.triggered.connect(self.on_check_update)

        # F5 = 立即计算（用 QAction 绑定，保证窗口任意位置都能触发）
        calc_shortcut_action = QAction(self)
        calc_shortcut_action.setShortcut("F5")
        calc_shortcut_action.setShortcutContext(Qt.WindowShortcut)
        calc_shortcut_action.triggered.connect(self.on_calc)
        self.addAction(calc_shortcut_action)

        # 查看菜单：演示模式 / 全屏图表
        view_menu = menubar.addMenu("查看")
        present_action = view_menu.addAction("演示模式（全屏图表）")
        present_action.triggered.connect(self.on_toggle_presentation)

        # F11 用窗口级 QAction 单独绑定：菜单栏在演示模式下会被隐藏，
        # 若只挂在菜单项上，隐藏后快捷键失效会导致无法退出演示模式。
        self.present_shortcut_action = QAction(self)
        self.present_shortcut_action.setShortcut("F11")
        self.present_shortcut_action.setShortcutContext(Qt.WindowShortcut)
        self.present_shortcut_action.triggered.connect(self.on_toggle_presentation)
        self.addAction(self.present_shortcut_action)
        # 菜单项只负责展示文字，不再单独绑定 F11（避免与窗口级 QAction 冲突）
        present_action.setShortcut(QKeySequence())

        # 菜单栏右上角放一个“深色模式”复选框，用于切换主题
        self.chk_dark = QCheckBox("深色模式")
        # 勾选状态与启动时恢复的主题保持一致（blockSignals 避免重复触发 on_toggle_theme）
        self.chk_dark.blockSignals(True)
        self.chk_dark.setChecked(bool(self.dark_mode))
        self.chk_dark.blockSignals(False)
        self.chk_dark.toggled.connect(self.on_toggle_theme)
        menubar.setCornerWidget(self.chk_dark, Qt.TopRightCorner)

    def on_toggle_presentation(self):
        """演示模式（F11）：隐藏左侧参数面板并全屏，只留图表与核心指标。"""
        if getattr(self, "_present_mode", False):
            self._exit_presentation()
        else:
            self._enter_presentation()

    def on_check_update(self):
        """检查 GitHub Releases 是否有新版本（后台线程请求，不阻塞 UI）。"""
        worker = getattr(self, "_update_worker", None)
        if worker is not None and worker.isRunning():
            self._toast("正在检查更新，请稍候…", 2000)
            return
        self._toast("正在检查更新…")
        self._update_worker = UpdateChecker(GITHUB_OWNER, GITHUB_REPO)
        self._update_worker.finished_ok.connect(self._on_update_ok)
        self._update_worker.failed.connect(self._on_update_failed)
        self._update_worker.start()

    def _on_update_ok(self, tag: str, html_url: str):
        latest = _parse_version(tag)
        current = _parse_version(APP_VERSION)
        if latest > current:
            from PySide6.QtWidgets import QMessageBox as _MB
            box = _MB(self)
            box.setWindowTitle("发现新版本")
            box.setText(f"发现新版本 {tag}（当前版本 v{APP_VERSION}）")
            box.setInformativeText("是否前往下载？")
            btn_go = box.addButton("前往下载", _MB.AcceptRole)
            box.addButton("稍后再说", _MB.RejectRole)
            box.exec()
            if box.clickedButton() is btn_go and html_url:
                from PySide6.QtGui import QDesktopServices
                from PySide6.QtCore import QUrl
                QDesktopServices.openUrl(QUrl(html_url))
                self._toast(f"已在浏览器打开下载页：{html_url}", 5000)
            else:
                self._toast("已忽略新版本提示", 3000)
        else:
            from PySide6.QtWidgets import QMessageBox as _MB
            _MB.information(
                self, "检查更新",
                f"当前已是最新版本。\n\n最新发布版本：{tag}\n"
                f"当前版本：v{APP_VERSION}")
            self._toast("当前已是最新版本", 4000)

    def _on_update_failed(self, message: str):
        from PySide6.QtWidgets import QMessageBox as _MB
        _MB.warning(
            self, "检查更新失败",
            f"{message}\n\n请检查网络连接，或稍后再试。")
        self._toast("检查更新失败", 4000)

    def _enter_presentation(self):
        """进入演示模式：隐藏左侧参数区与菜单栏，专注图表与指标。"""
        # 记住当前窗口状态，退出时还原
        self._present_prev_visible = self.left_scroll.isVisible()
        self._present_prev_maximized = self.isMaximized()
        self.left_scroll.setVisible(False)
        # 隐藏菜单栏（含右上角深色模式开关），让画面只剩结果与图表
        mb = self.menuBar()
        if mb is not None:
            self._present_prev_menubar = mb.isVisible()
            mb.setVisible(False)
        self.btn_present.setText("退出演示（F11）")
        self._present_mode = True
        if not self.isMaximized():
            self.showMaximized()
        # 全屏态下重绘图表，让画布按新尺寸铺满
        self._redraw_after_resize()
        self._toast("演示模式：按 F11 退出", 4000)

    def _exit_presentation(self):
        """退出演示模式，恢复左侧面板与菜单栏。"""
        self.left_scroll.setVisible(True)
        mb = self.menuBar()
        if mb is not None:
            mb.setVisible(getattr(self, "_present_prev_menubar", True))
        self.btn_present.setText("演示模式")
        self._present_mode = False
        if not getattr(self, "_present_prev_maximized", False):
            self.showNormal()
        self._redraw_after_resize()
        self._toast("已退出演示模式", 3000)

    def _redraw_after_resize(self):
        """窗口尺寸变化后重绘图表，避免画布留白或拉伸变形。"""
        try:
            self._redraw_charts()
            for cvs in (self.canvas, self.sens_canvas, self.cmp_canvas):
                cvs.draw_idle()
        except Exception:
            pass

    def _show_about(self):
        QMessageBox.about(
            self, "关于",
            "光伏项目收益测算器 v3.0\n\n"
            "专业的新能源前期测算工具。\n"
            "基于 PySide6 + Matplotlib 构建。"
        )

    def on_show_help(self):
        """F1：显示使用帮助（快捷键与核心流程说明）。"""
        QMessageBox.information(
            self, "使用帮助",
            "【常用快捷键】\n"
            "  Ctrl+S  保存当前项目\n"
            "  Ctrl+E  导出 HTML 报告\n"
            "  F5      立即计算\n"
            "  F11     演示模式（全屏图表）\n"
            "  F1      打开本帮助\n\n"
            "【历史记录】\n"
            "  单击加载并计算；双击可重命名；右键有更多操作；\n"
            "  上方搜索框可按名称快速筛选。\n\n"
            "【批量测算】\n"
            "  文件 → Excel 批量处理 → 导出 Excel 模板，\n"
            "  按模板填好客户数据后，用“导入 Excel 并批量计算”，\n"
            "  软件会自动逐行计算并生成汇总表。\n\n"
            "【防丢失】\n"
            "  每次点击计算都会自动保存草稿，下次打开自动恢复。"
        )

    @staticmethod
    def _spin(lo, hi, val, decimals, suffix):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(decimals)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setSingleStep(0.5 if decimals >= 2 else 1)
        return s

    def collect(self) -> dict:
        return {
            "name": self.name.text(),
            "capacity": self.capacity.value(),
            "hours": self.hours.value(),
            "pr": self.pr.value(),
            "d1": self.d1.value(),
            "d2": self.d2.value(),
            "price": self.price.value(),
            "investment": self.investment.value(),
            "opex": self.opex.value(),
            "years": int(self.years.value()),
        }

    # ---------------- 草稿自动保存 / 恢复 ----------------
    def _draft_path(self) -> Path:
        """草稿文件路径：打包后与 projects.db 同目录，开发环境放源码目录。"""
        return Path(self.db_path).parent / "draft.json"

    def _save_draft(self):
        """把当前参数静默写入 draft.json，用于崩溃/断电后的恢复。

        任何异常都吞掉：草稿属于辅助功能，绝不因它影响主流程。
        """
        try:
            import json
            data = {"params": self.collect(),
                    "unit_price": self.unit_price.value(),
                    "opex_unit": self.opex_unit.value(),
                    "auto_link": self.chk_auto_link.isChecked(),
                    "saved_at": __import__("datetime").datetime.now().isoformat(timespec="seconds")}
            self._draft_path().write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _load_draft(self):
        """启动时若存在草稿：回填参数并立即计算一次，直接呈现上次结果。

        返回 True 表示成功恢复了草稿（调用方据此决定是否跳过默认占位图）。
        """
        try:
            import json
            path = self._draft_path()
            if not path.exists():
                return False
            data = json.loads(path.read_text(encoding="utf-8"))
            p = data.get("params") or {}
            if not p:
                return False
            # 只回填合法字段，避免损坏的草稿把界面打乱
            if isinstance(p.get("name"), str):
                self.name.setText(p["name"])
            spin_map = self._param_spins()
            for key, spin in spin_map.items():
                if key not in p:
                    continue
                try:
                    val = float(p[key])
                except (TypeError, ValueError):
                    continue
                spin.blockSignals(True)
                try:
                    spin.setValue(val)
                finally:
                    spin.blockSignals(False)
            # 联动相关控件也一并恢复（屏蔽信号，避免回填时触发重算覆盖投资值）
            for key, spin in (("unit_price", self.unit_price),
                              ("opex_unit", self.opex_unit)):
                if key in data:
                    try:
                        spin.setValue(float(data[key]))
                    except (TypeError, ValueError):
                        pass
            if "auto_link" in data:
                self.chk_auto_link.blockSignals(True)
                self.chk_auto_link.setChecked(bool(data["auto_link"]))
                self.chk_auto_link.blockSignals(False)
                self.unit_price.setEnabled(self.chk_auto_link.isChecked())
                self.opex_unit.setEnabled(self.chk_auto_link.isChecked())
            # 恢复后立即算一次，让界面直接显示上次的计算结果
            self.on_calc()
            self._toast("已恢复上次的计算结果", 4000)
            return True
        except Exception:
            # 草稿损坏不应阻塞启动：静默忽略，界面退回默认占位状态
            return False

    def _param_spins(self) -> dict:
        """返回 {参数名: 对应输入控件}，全项目唯一来源。

        取代此前散落在 6 处的重复字典字面量；新增参数时只需改这一处。
        """
        return {
            "capacity": self.capacity, "hours": self.hours, "pr": self.pr,
            "d1": self.d1, "d2": self.d2, "price": self.price,
            "investment": self.investment, "opex": self.opex,
            "years": self.years,
        }

    def _toast(self, msg: str, ms: int = 3000):
        """状态栏短暂提示的统一入口，减少重复的 statusBar() 调用样板。"""
        self.statusBar().showMessage(msg, ms)

    def _warn(self, title: str, text: str):
        """错误提示的统一入口。"""
        QMessageBox.warning(self, title, text)

    def _clear_red_borders(self):
        for w in self._param_spins().values():
            w.setStyleSheet("")
        # 一并清掉行内红字提示
        for lbl in getattr(self, "_inline_error_labels", {}).values():
            lbl.setText("")
            lbl.setVisible(False)

    def _mark_red_borders(self, errors):
        field_map = self._param_spins()
        for key in errors:
            if key in field_map:
                field_map[key].setStyleSheet(
                    "border: 1px solid #f56c6c; background-color: #fef0f0;")
        # 在对应输入框下方显示一行红字（不弹窗）
        labels = getattr(self, "_inline_error_labels", {})
        for key, lbl in labels.items():
            msg = errors.get(key)
            lbl.setText(msg or "")
            lbl.setVisible(bool(msg))

    def _inline_validate(self, show: bool = True) -> dict:
        """行内校验：把错误显示为红框 + 输入框下方红字，不弹任何窗口。

        返回错误字典，空字典表示全部合法。
        """
        p = self.collect()
        errors = validate_inputs(p)
        if show:
            self._clear_red_borders()
            if errors:
                self._mark_red_borders(errors)
        return errors

    def apply(self, p: dict):
        # 回填参数（内部逐控件屏蔽信号，避免连续触发多次计算），然后统一算一次
        self._fill_form_from_params(p)
        self.on_calc()

    def refresh_project_list(self):
        self.hist_list.clear()
        for row in list_projects(db_path=self.db_path):
            item = QListWidgetItem(f"[{row['id']}] {row['name']}  {row['created_at']}")
            item.setData(Qt.UserRole, row["id"])
            self.hist_list.addItem(item)
        # 刷新后保持当前搜索过滤条件，避免过滤状态被清空
        kw = self.hist_search.text() if hasattr(self, "hist_search") else ""
        if kw:
            self._apply_history_filter(kw)

    def _selected_id(self) -> int | None:
        item = self.hist_list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def on_history_clicked(self, item):
        """单击历史条目：回填参数并立即计算一次。"""
        self._load_history_item(item, 5000)

    def on_history_double_clicked(self, item):
        """双击历史条目：弹出重命名对话框（加载已由单击完成）。"""
        self._rename_history_item(item)

    def _update_compare_button(self):
        """按当前选中数量启用/禁用对比按钮，并显示提示文案。"""
        n = len(self.hist_list.selectedItems())
        if n == 2:
            self.btn_compare.setEnabled(True)
            self.btn_compare.setText("图表对比（已选 2 个）")
        else:
            self.btn_compare.setEnabled(False)
            self.btn_compare.setText(f"图表对比（Ctrl 选中两个方案，当前 {n} 个）")

    def _show_history_context_menu(self, pos):
        """历史列表右键菜单：图表对比 / 重命名 / 加载 / 删除。"""
        item = self.hist_list.itemAt(pos)
        if item is None:
            return
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)

        # 若右键点在未选中项上，把它纳入选择，避免"右键的对象"和"选中的对象"不一致
        if not item.isSelected():
            self.hist_list.clearSelection()
            item.setSelected(True)

        selected_count = len(self.hist_list.selectedItems())
        act_compare = menu.addAction(
            f"图表对比（已选 {selected_count} 个，需 2 个）")
        act_compare.setEnabled(selected_count == 2)
        menu.addSeparator()
        act_rename = menu.addAction("重命名…")
        act_load = menu.addAction("加载此项目")
        menu.addSeparator()
        act_delete = menu.addAction("删除此项目")
        chosen = menu.exec(self.hist_list.mapToGlobal(pos))
        if chosen is act_compare:
            self.on_compare_selected()
        elif chosen is act_rename:
            self._rename_history_item(item)
        elif chosen is act_load:
            self._load_history_item(item)
        elif chosen is act_delete:
            self.hist_list.setCurrentItem(item)
            self.on_delete()

    def _rename_history_item(self, item):
        """重命名选中的历史项目：弹输入框，写库后刷新列表。"""
        if item is None:
            return
        pid = item.data(Qt.UserRole)
        if pid is None:
            return
        p = load_project(pid, db_path=self.db_path)
        if p is None:
            self._toast(f"项目 {pid} 不存在", 3000)
            return
        from PySide6.QtWidgets import QInputDialog
        new_name, ok = QInputDialog.getText(
            self, "重命名项目", "请输入新的项目名称：", QLineEdit.Normal,
            p["name"])
        if not ok:
            return
        new_name = (new_name or "").strip()
        if not new_name:
            self._warn("重命名失败", "项目名称不能为空。")
            return
        if new_name == p["name"]:
            return
        try:
            ok2 = rename_project(pid, new_name, db_path=self.db_path)
        except ValueError as e:
            self._warn("重命名失败", str(e))
            return
        except Exception as e:
            self._warn("重命名失败", str(e))
            return
        if not ok2:
            self._toast(f"项目 {pid} 不存在", 3000)
            return
        # 若当前正在编辑的就是该项目，同步更新左上的项目名输入框
        if self.name.text() == p["name"]:
            self.name.setText(new_name)
        self.refresh_project_list()
        self._toast(f"已重命名为「{new_name}」", 4000)

    def _apply_history_filter(self, keyword: str = ""):
        """按关键词过滤历史列表（不区分大小写，匹配项目名或 id）。"""
        kw = (keyword or "").strip().lower()
        for i in range(self.hist_list.count()):
            item = self.hist_list.item(i)
            text = item.text().lower()
            item.setHidden(bool(kw) and kw not in text)

    def _load_history_item(self, item, timeout_ms: int = 5000):
        """回填历史项目参数，并立即触发一次计算刷新结果与图表。"""
        if item is None:
            return
        pid = item.data(Qt.UserRole)
        if pid is None:
            return
        p = load_project(pid, db_path=self.db_path)
        if p is None:
            self._toast(f"项目 {pid} 不存在。", 3000)
            return

        # 回填参数（屏蔽信号，最后统一算一次）
        self._fill_form_from_params(p)

        self._clear_red_borders()
        self.on_calc()   # 回填完成后立即计算一次
        self._toast(
            f"已加载项目 {pid}：{p['name']}，并完成计算", timeout_ms)

    def on_reset(self):
        self.apply(dict(name="示例项目", capacity=50, hours=1200, pr=0.80,
                        d1=2, d2=0.55, price=0.5, investment=100000,
                        opex=2000, years=25))
        self._toast("已恢复默认参数", 3000)

    def on_clear(self):
        # 危险操作：清空不可撤销（数值框的 Ctrl+Z 也无法还原），故先二次确认
        confirm = QMessageBox.question(
            self, "确认清空",
            "确定要清空所有参数吗？此操作不可撤销。\n"
            "（如只是想撤销某一步输入，可在输入框内按 Ctrl+Z）",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if confirm != QMessageBox.Yes:
            self._toast("已取消清空", 2000)
            return

        # 清空所有输入：项目名清空，数值框回到各自最小值。
        # 逐个屏蔽数值框信号，避免 setValue 连续触发多次 on_calc。
        spins = list(self._param_spins().values())
        self.name.clear()
        for spin in spins:
            spin.blockSignals(True)
        try:
            for spin in spins:
                spin.setValue(spin.minimum())
        finally:
            for spin in spins:
                spin.blockSignals(False)

        # 清除红框校验标记、结果文本与图表显示
        self._clear_red_borders()
        self.result.setPlainText("已清空，请重新填写参数。")
        self._reset_summary_metrics()
        self._show_chart_placeholder()
        self.canvas.draw()
        self._last_chart_data = None  # 清掉缓存，避免切主题时重绘旧数据
        # 敏感度视图一并复位到概览
        self.sens_ax.clear()
        self.sens_canvas.draw()
        self._last_sens_data = None
        self.chart_stack.setCurrentWidget(self.canvas)
        self.btn_back_overview.setVisible(False)
        self.btn_sensitivity.setVisible(True)
        self._toast("已清空参数与图表", 3000)

    def on_apply_preset(self):
        # 两组典型场景参数（均已通过 validators 校验）
        presets = {
            "户用光伏典型场景": dict(
                name="户用光伏示例", capacity=10, hours=1200, pr=0.80,
                d1=2, d2=0.55, price=0.55, investment=35000,
                opex=300, years=25),
            "工商业典型场景": dict(
                name="工商业光伏示例", capacity=1000, hours=1100, pr=0.82,
                d1=2, d2=0.60, price=0.60, investment=3500000,
                opex=35000, years=25),
        }
        p = presets.get(self.preset_combo.currentText())
        if p is None:
            return

        # 仅填值，不自动计算（_fill_form_from_params 内部已屏蔽信号）
        self._fill_form_from_params(p)

        # 提示用户手动计算
        self._toast(
            f"已应用预设「{self.preset_combo.currentText()}」，请点击“立即计算”或按回车", 5000)

    def on_calc(self):
        # 实时计算时，如果用户正在拖拽滚动条，避免频繁重绘可以加防抖，
        # 这里直接计算，PySide6 的性能应对这点数据绰绰有余。
        # 防闪退：把“读取输入 + 校验 + 核心计算”整段包进 try/except，
        # 任何异常都弹窗提示，绝不把异常抛回 Qt 事件循环导致程序崩溃。
        try:
            p = self.collect()
            # 行内校验：只标红框 + 红字，不弹任何对话框
            errors = self._inline_validate(show=True)

            if errors:
                # 结果区给出简短汇总，主提示已就地显示在输入框下方
                self.result.setPlainText(
                    "参数有误，请按下方红字提示修正：\n"
                    + "\n".join(f"- {m}" for m in errors.values()))
                self._toast("参数有误，已就地标红", 3000)
                return

            # 统一走 calculator.compute_project（与报告导出、批量测算同一套逻辑）
            r = compute_project(p, peak_temp_c=self._local_temperature)
            gens, nets, cum = r["gens"], r["nets"], r["cum"]
            payback, irr = r["payback"], r["irr"]
            years_axis = list(range(1, p["years"] + 1))

            lines = [
                f"项目：{p['name']}",
                f"首年发电量：{r['first_gen']:,.0f} kWh",
                f"{p['years']} 年总发电量：{r['total_gen']:,.0f} kWh",
                f"首年净收益：{r['first_net']:,.0f} 元",
                "静态回收期：无法回收" if payback is None else f"静态回收期：{payback:.2f} 年",
                "IRR：无法计算" if irr is None else f"IRR：{irr * 100:.2f}%",
                f"末年累计现金流：{r['final_cum']:,.0f} 元",
            ]
            self.result.setPlainText("\n".join(lines))

            # 更新摘要卡片（突出核心指标）
            self.metric_irr.setText("—" if irr is None else f"{irr * 100:.2f}%")
            self.metric_payback.setText("无法回收" if payback is None else f"{payback:.2f} 年")
            self.metric_gen.setText(f"{r['first_gen']:,.0f} kWh")
            self.metric_net.setText(f"{r['first_net']:,.0f} 元")
            # 环保效益：按首年发电量折算 CO₂ 减排与等效植树
            env = environmental_benefit(r["first_gen"])
            self.metric_co2.setText(f"{env['co2_ton']:,.1f} 吨")
            self.metric_tree.setText(f"{env['trees']:,.0f} 棵")
            self._update_irr_badge(r["irr_pct"])
            # 缓存本次结果摘要，供“复制摘要”与二维码使用
            self._last_summary = {
                "name": p["name"], "first_gen": r["first_gen"],
                "total_gen": r["total_gen"], "first_net": r["first_net"],
                "payback": payback, "irr_pct": r["irr_pct"],
                "years": p["years"], "capacity": p["capacity"],
                "total_net": r["total_net"],
            }

            # 计算五维健康度并缓存，供雷达图按钮使用
            self._last_health = project_health_scores(
                p["capacity"], p["hours"], p["pr"], p["d1"], p["d2"],
                p["years"], p["price"], p["opex"], p["investment"],
                None if irr is None else irr * 100.0, payback)

            self.ax1.clear()
            self.ax2.clear()
            draw_generation_chart(self.ax1, years_axis, gens,
                                  is_dark_mode=self.dark_mode)
            draw_cashflow_chart(self.ax2, years_axis, cum,
                                is_dark_mode=self.dark_mode)
            self.canvas.draw()
            # 缓存绘图数据，供切换深/浅色时按新主题重绘
            self._last_chart_data = (years_axis, gens, cum)
            # 静默保存草稿：崩溃/断电后可恢复本次参数
            self._save_draft()
        except Exception as e:
            # 真异常（除零等）也不弹窗打断操作，改为状态栏 + 结果区就地提示
            self.result.setPlainText(
                f"计算失败：{e}\n请检查参数是否合理（如装机容量、投资是否为正数）。")
            self._toast("计算失败，请检查参数", 4000)

    def on_save(self):
        p = self.collect()
        errors = self._inline_validate(show=True)
        if errors:
            self._toast("保存失败：请按红字提示修正参数", 3000)
            return
        try:
            pid = save_project(p, db_path=self.db_path)
        except Exception as e:
            self._warn("保存失败", str(e))
            return
        self.refresh_project_list()
        self._toast(f"已保存，项目 id = {pid}", 3000)

    def on_load(self):
        pid = self._selected_id()
        if pid is None:
            self._toast("请先在历史列表选中一个项目。", 3000)
            return
        p = load_project(pid, db_path=self.db_path)
        if p is None:
            self._toast(f"项目 {pid} 不存在。", 3000)
            return
        self.apply(p)
        self._toast(f"已加载项目 {pid}：{p['name']}", 3000)

    def on_delete(self):
        pid = self._selected_id()
        if pid is None:
            self._toast("请先在历史列表选中一个项目。", 3000)
            return
        ok = delete_project(pid, db_path=self.db_path)
        self.refresh_project_list()
        self._toast(f"已删除项目 {pid}" if ok else f"项目 {pid} 不存在。", 3000)

    def on_backup(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "备份数据", "backup.db", "SQLite 数据库 (*.db);;所有文件 (*)")
        if not path:
            return  # 用户取消，直接返回，不做任何事
        try:
            out = backup_database(path, db_path=self.db_path)
            QMessageBox.information(self, "备份成功", f"数据已备份至：\n{out}")
            self._toast(f"已备份：{out}", 5000)
        except Exception as e:
            self._warn("备份失败", f"备份时出错：\n{e}")

    def on_restore(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "恢复数据", "", "SQLite 数据库 (*.db);;所有文件 (*)")
        if not path:
            return  # 用户取消，直接返回
        confirm = QMessageBox.question(
            self, "确认恢复",
            "恢复将用所选备份覆盖当前所有历史数据，且无法撤销。\n确定继续吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return
        try:
            restore_database(path, db_path=self.db_path)
            self.refresh_project_list()  # 刷新历史列表
            QMessageBox.information(self, "恢复成功", "数据已恢复。")
            self._toast("已恢复数据并刷新历史列表", 5000)
        except Exception as e:
            self._warn("恢复失败", f"恢复时出错：\n{e}")

    def export_csv_to(self, path: str | Path) -> Path:
        return export_csv(self.collect(), path)

    def export_html_to(self, path: str | Path, dark: bool | None = None) -> Path:
        """导出 HTML 报告；dark 为 None 时跟随当前界面主题。"""
        use_dark = self.dark_mode if dark is None else dark
        return export_html(self.collect(), path, dark=use_dark)
    def on_export_csv(self):
        p = self.collect()
        errors = self._inline_validate(show=True)
        if errors:
            self._toast("导出失败：请按红字提示修正参数", 3000)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 CSV", f"{p['name']}.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            out = self.export_csv_to(path)
            self._toast(f"已导出：{out}", 5000)
        except Exception as e:
            self._warn("导出失败", str(e))

    def on_export_html(self):
        p = self.collect()
        errors = self._inline_validate(show=True)
        if errors:
            self._toast("导出失败：请按红字提示修正参数", 3000)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 HTML", f"{p['name']}.html", "HTML (*.html)")
        if not path:
            return
        try:
            out = self.export_html_to(path)
            self._toast(f"已导出：{out}", 5000)
        except Exception as e:
            self._warn("导出失败", str(e))

    def _export_html_with_theme(self, dark: bool):
        """按指定主题导出 HTML（供“导出深色版”菜单项调用）。"""
        p = self.collect()
        errors = self._inline_validate(show=True)
        if errors:
            self._toast("导出失败：请按红字提示修正参数", 3000)
            return
        suffix = "_深色版" if dark else ""
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 HTML", f"{p['name']}{suffix}.html", "HTML (*.html)")
        if not path:
            return
        try:
            out = self.export_html_to(path, dark=dark)
            self._toast(f"已导出：{out}", 5000)
        except Exception as e:
            self._warn("导出失败", str(e))

    def on_export_batch_template(self):
        """导出空白 Excel 模板，供用户批量填写客户数据。"""
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 Excel 模板", "光伏批量测算模板.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            out = export_batch_template(path)
            QMessageBox.information(
                self, "模板已导出",
                f"模板已保存至：\n{out}\n\n按「填写说明」页填好数据后，"
                f"用“导入 Excel 并批量计算”即可。")
            self._toast(f"已导出模板：{out}", 5000)
        except Exception as e:
            self._warn("导出模板失败", str(e))

    def on_batch_import(self):
        """导入 Excel，逐行计算，并导出汇总表。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "导入 Excel 批量测算", "", "Excel (*.xlsx *.xlsm)")
        if not path:
            return
        try:
            params_list, errors = read_batch_rows(path)
        except Exception as e:
            self._warn("读取 Excel 失败",
                                f"无法解析该文件：{e}")
            return

        if not params_list:
            detail = "\n".join(errors[:10]) if errors else "没有可用的数据行。"
            self._warn("没有可用数据",
                f"未读取到有效的方案数据。\n\n{detail}")
            return

        self._run_batch(params_list, Path(path).stem, errors)

    def _run_batch(self, params_list: list[dict], stem: str = "批量",
                   errors: list[str] | None = None):
        """对已有参数列表做批量计算并导出汇总表（菜单与拖拽共用）。"""
        errors = errors or []
        results = batch_compute(params_list)

        # 让用户选汇总表的保存位置
        default_name = f"{stem}_测算汇总.xlsx"
        out_path, _ = QFileDialog.getSaveFileName(
            self, "保存汇总表", default_name, "Excel (*.xlsx)")
        if not out_path:
            return
        try:
            out = export_summary(results, out_path)
        except Exception as e:
            self._warn("保存汇总表失败", str(e))
            return

        # 结果区简要做个预览，让用户知道算完了
        lines = [f"批量测算完成：共 {len(results)} 个方案",
                 f"汇总表已保存至：{out}", ""]
        for p, r in results[:10]:
            irr_txt = "无法计算" if r["irr_pct"] is None else f"{r['irr_pct']:.2f}%"
            lines.append(f"· {p['name']}：IRR {irr_txt}，{r['verdict']}")
        if len(results) > 10:
            lines.append(f"…其余 {len(results) - 10} 个方案见汇总表")
        if errors:
            lines.append("")
            lines.append(f"另有 {len(errors)} 行被跳过：")
            lines.extend(errors[:5])
        self.result.setPlainText("\n".join(lines))

        msg = f"已计算 {len(results)} 个方案并导出汇总表：\n{out}"
        if errors:
            msg += f"\n\n有 {len(errors)} 行数据不完整被跳过，详见界面结果区。"
        QMessageBox.information(self, "批量测算完成", msg)
        self._toast(
            f"批量测算完成，共 {len(results)} 个方案", 6000)


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
