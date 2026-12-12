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
    QScrollArea,
)
from PySide6.QtCore import Qt, QThread, Signal

import requests

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from calculator import (
    yearly_generation, yearly_net_income, static_payback,
    calculate_irr, cumulative_cashflow,
)
from validators import validate_inputs
from font_setup import setup_chinese_font
from charts import (draw_generation_chart, draw_cashflow_chart,
                    plot_sensitivity, draw_placeholder)
from storage import (
    save_project, list_projects, load_project, delete_project, DB_PATH,
    backup_database, restore_database,
)
from report_generator import export_csv, export_html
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


class MainWindow(QMainWindow):
    def __init__(self, db_path: Path | str | None = None):
        super().__init__()
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.setWindowTitle("光伏项目收益测算器 v2.0")
        self.resize(1150, 760)

        setup_chinese_font()
        self._setup_style()
        self._setup_menubar()

        # 使用 QSplitter 支持拖拽调整左右比例
        splitter = QSplitter(Qt.Horizontal)
        self.setCentralWidget(splitter)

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

        fields = [
            ("项目名称", self.name), ("装机容量", self.capacity),
            ("等效满发小时", self.hours), ("系统效率 PR", self.pr),
            ("首年衰减率", self.d1), ("后续年衰减率", self.d2),
            ("上网电价", self.price), ("总投资", self.investment),
            ("年运维成本", self.opex), ("测算年限", self.years),
        ]
        for label, w in fields:
            self.form.addRow(label, w)
            # 电价输入框旁加小提示
            if w is self.price:
                price_hint = QLabel("*使用参考电价，请以当地电网实际政策为准")
                price_hint.setStyleSheet("color:#94a3b8;font-size:11px;")
                self.form.addRow("", price_hint)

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
        self.hist_list = QListWidget()
        self.hist_list.setMinimumHeight(190)  # 至少可见约 5 条记录
        self.hist_list.itemDoubleClicked.connect(self.on_history_double_clicked)
        hist_layout.addWidget(self.hist_list)
        left.addWidget(hist_group, 1)  # stretch 让历史列表占据剩余全部高度

        # ---------- 右侧：结果卡片 + 图表 ----------
        right_widget = QWidget()
        right = QVBoxLayout(right_widget)
        right.setContentsMargins(10, 10, 10, 10)

        # 结果摘要卡片：突出核心指标（IRR / 回本年限等），取代大块 TextEdit
        self.summary_card = QFrame()
        self.summary_card.setObjectName("summaryCard")
        summary_layout = QHBoxLayout(self.summary_card)
        summary_layout.setContentsMargins(16, 10, 16, 10)
        summary_layout.setSpacing(24)

        def _metric(title):
            box = QVBoxLayout()
            box.setSpacing(2)
            val = QLabel("—")
            val.setObjectName("metricValue")
            cap = QLabel(title)
            cap.setObjectName("metricCaption")
            box.addWidget(val)
            box.addWidget(cap)
            return box, val

        irr_box, self.metric_irr = _metric("IRR")
        payback_box, self.metric_payback = _metric("静态回收期")
        gen_box, self.metric_gen = _metric("首年发电量")
        net_box, self.metric_net = _metric("首年净收益")
        for b in (irr_box, payback_box, gen_box, net_box):
            summary_layout.addLayout(b)
        summary_layout.addStretch(1)

        # 功能操作按钮：放在指标卡片右侧，更像“操作”而非挤在角落
        self.btn_sensitivity = QPushButton("敏感度分析")
        self.btn_sensitivity.clicked.connect(self.on_sensitivity)
        self.btn_back_overview = QPushButton("返回概览")
        self.btn_back_overview.clicked.connect(self.on_back_overview)
        self.btn_back_overview.setVisible(False)
        summary_layout.addWidget(self.btn_sensitivity)
        summary_layout.addWidget(self.btn_back_overview)

        right.addWidget(self.summary_card)

        # 详细结果文本（紧凑；关闭滚动条，避免卡片里出现多余的竖滚动条）
        self.result = QTextEdit()
        self.result.setObjectName("resultCard")
        self.result.setReadOnly(True)
        self.result.setFixedHeight(112)
        self.result.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.result.setPlainText("填写参数后，数据将自动更新。")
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
        right.addWidget(self.chart_stack, stretch=1)

        # 把左右加入 Splitter（右侧图表区占主要空间）
        # 左侧参数面板包进 QScrollArea：窗口缩小时出现滚动条，按钮不会被挤没/变形
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)      # 内部控件随宽度自适应
        left_scroll.setWidget(left_widget)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setFrameShape(QFrame.NoFrame)  # 去掉默认边框，视觉更融合
        left_scroll.setMinimumWidth(340)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 900])  # 默认左右比例，右图更大
        splitter.setCollapsible(0, False)

        # 状态栏
        self.statusBar().showMessage("就绪")

        # 绑定实时计算信号（除了 name 以外，改数字就自动算）
        for spin in [self.capacity, self.hours, self.pr, self.d1, self.d2,
                     self.price, self.investment, self.opex, self.years]:
            spin.valueChanged.connect(self.on_calc)

        # 回车快捷键：在任一输入框里按 Enter，等同点击“立即计算”
        self.name.returnPressed.connect(self.on_calc)
        for spin in [self.capacity, self.hours, self.pr, self.d1, self.d2,
                     self.price, self.investment, self.opex, self.years]:
            spin.lineEdit().returnPressed.connect(self.on_calc)

        # 启动即显示“等待计算…”占位图，避免默认坐标轴
        self._show_chart_placeholder()
        self.sens_ax.clear()
        draw_placeholder(self.sens_ax, self.dark_mode)
        self.canvas.draw()
        self.sens_canvas.draw()

        self.refresh_project_list()

        # 窗口居中：按主屏幕可用区域计算中心并 move
        self._center_on_screen()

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

    def _setup_style(self):
        # 初始加载浅色主题
        self.dark_mode = False
        self._last_chart_data = None  # 缓存最近一次绘图数据，供切换主题时重绘
        self._last_sens_data = None   # 缓存敏感度分析数据，供切换主题时重绘
        self._local_temperature = None  # 联网获取的当地日均最高温，用于计算温度折损
        self._apply_theme(False)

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

    def on_toggle_theme(self, checked: bool):
        self._apply_theme(bool(checked))
        self._redraw_charts()  # 主题变化后按新模式重绘图表
        self.statusBar().showMessage(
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

    def _show_chart_placeholder(self):
        """概览双图无数据时的占位：左“等待计算…”，右空白，避免默认坐标轴。"""
        self.ax1.clear()
        self.ax2.clear()
        draw_placeholder(self.ax1, self.dark_mode)
        # 右侧保持空白同底色，避免出现 0.0-1.0 坐标轴
        self.ax2.set_facecolor("#2d2d2d" if self.dark_mode else "#ffffff")
        self.ax2.set_xticks([])
        self.ax2.set_yticks([])
        for spine in self.ax2.spines.values():
            spine.set_visible(False)

    def _reset_summary_metrics(self):
        for lbl in (self.metric_irr, self.metric_payback,
                    self.metric_gen, self.metric_net):
            lbl.setText("—")

    def on_sensitivity(self):
        """电价敏感度分析：电价 -20%~+20%（步长 5%，共 9 点），算各点 IRR。"""
        try:
            p = self.collect()
            errors = validate_inputs(p)
            if errors:
                self._mark_red_borders(errors)
                self.result.setPlainText(
                    "输入错误：\n" + "\n".join(f"- {m}" for m in errors.values()))
                QMessageBox.warning(self, "输入错误", "请先确保参数合法再进行敏感度分析。")
                return

            base_price = p["price"]          # ← 提取当前电价基准值
            price_pcts = [-20, -15, -10, -5, 0, 5, 10, 15, 20]
            irr_pcts = []
            for pct in price_pcts:           # ← 循环模拟电价浮动
                price = base_price * (1 + pct / 100.0)
                gens = yearly_generation(p["capacity"], p["hours"], p["pr"],
                                         p["d1"], p["d2"], p["years"],
                                         peak_temp_c=self._local_temperature)
                nets = yearly_net_income(gens, price, p["opex"])
                irr = calculate_irr(p["investment"], nets)
                irr_pcts.append(None if irr is None else irr * 100.0)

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
            self.statusBar().showMessage("已生成电价敏感度分析图", 4000)
        except Exception as e:
            self.result.setPlainText(f"敏感度分析失败：{e}")
            QMessageBox.warning(self, "输入错误",
                                "请输入合法的数字，并检查参数是否合理。")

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

    def on_fetch_weather(self):
        """点击“获取当地数据”：读城市下拉框，后台线程请求，绝不阻塞 UI。"""
        province = self.province_combo.currentText()
        city = self.city_combo.currentText().strip()
        if (province == PROVINCE_PLACEHOLDER or not city
                or city == CITY_PLACEHOLDER):
            QMessageBox.warning(self, "输入错误", "❌ 城市不存在或网络请求失败，请检查")
            return
        # 防止重复点击时重复开线程
        worker = getattr(self, "_weather_worker", None)
        if worker is not None and worker.isRunning():
            self.statusBar().showMessage("正在获取中，请稍候…", 2000)
            return

        self.btn_fetch_weather.setEnabled(False)
        self.btn_fetch_weather.setText("获取中…")
        self.statusBar().showMessage(f"正在获取「{city}」的气象数据…")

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

        self.statusBar().showMessage(status, 8000)

    def _on_weather_failed(self, message):
        self.statusBar().showMessage("获取失败", 3000)
        QMessageBox.warning(self, "获取失败", "❌ 城市不存在或网络请求失败，请检查")

    def _setup_menubar(self):
        menubar = self.menuBar()
        file_menu = menubar.addMenu("文件")

        # 导出数据（子菜单）
        export_menu = file_menu.addMenu("导出数据")
        export_csv_action = export_menu.addAction("导出 CSV")
        export_csv_action.triggered.connect(self.on_export_csv)
        export_html_action = export_menu.addAction("导出 HTML")
        export_html_action.triggered.connect(self.on_export_html)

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
        save_action.triggered.connect(self.on_save)
        load_action = project_menu.addAction("加载选中项目")
        load_action.triggered.connect(self.on_load)
        delete_action = project_menu.addAction("删除选中项目")
        delete_action.triggered.connect(self.on_delete)

        help_menu = menubar.addMenu("帮助")
        about_action = help_menu.addAction("关于")
        about_action.triggered.connect(self._show_about)

        # 菜单栏右上角放一个“深色模式”复选框，用于切换主题
        self.chk_dark = QCheckBox("深色模式")
        self.chk_dark.setChecked(False)
        self.chk_dark.toggled.connect(self.on_toggle_theme)
        menubar.setCornerWidget(self.chk_dark, Qt.TopRightCorner)

    def _show_about(self):
        QMessageBox.about(
            self, "关于",
            "光伏项目收益测算器 v2.0\n\n"
            "专业的新能源前期测算工具。\n"
            "基于 PySide6 + Matplotlib 构建。"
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

    def _clear_red_borders(self):
        for w in [self.capacity, self.hours, self.pr, self.d1, self.d2,
                  self.price, self.investment, self.opex, self.years]:
            w.setStyleSheet("")

    def _mark_red_borders(self, errors):
        field_map = {
            "capacity": self.capacity, "hours": self.hours, "pr": self.pr,
            "d1": self.d1, "d2": self.d2, "price": self.price,
            "investment": self.investment, "opex": self.opex, "years": self.years,
        }
        for key in errors:
            if key in field_map:
                field_map[key].setStyleSheet("border: 1px solid #f56c6c; background-color: #fef0f0;")

    def apply(self, p: dict):
        # 屏蔽信号防止连续触发多次计算
        self.blockSignals(True)
        self.name.setText(p["name"])
        self.capacity.setValue(p["capacity"])
        self.hours.setValue(p["hours"])
        self.pr.setValue(p["pr"])
        self.d1.setValue(p["d1"])
        self.d2.setValue(p["d2"])
        self.price.setValue(p["price"])
        self.investment.setValue(p["investment"])
        self.opex.setValue(p["opex"])
        self.years.setValue(p["years"])
        self.blockSignals(False)
        self.on_calc()

    def refresh_project_list(self):
        self.hist_list.clear()
        for row in list_projects(db_path=self.db_path):
            item = QListWidgetItem(f"[{row['id']}] {row['name']}  {row['created_at']}")
            item.setData(Qt.UserRole, row["id"])
            self.hist_list.addItem(item)

    def _selected_id(self) -> int | None:
        item = self.hist_list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def on_history_double_clicked(self, item):
        # 双击历史条目：用条目里存的 id 从数据库读回完整参数，精准回填到左侧输入框
        if item is None:
            return
        pid = item.data(Qt.UserRole)
        if pid is None:
            return
        p = load_project(pid, db_path=self.db_path)
        if p is None:
            self.statusBar().showMessage(f"项目 {pid} 不存在。", 3000)
            return

        # 仅回填、不自动计算：临时屏蔽数值框信号，避免 setValue 触发 on_calc，
        # 让用户可在原参数基础上继续修改后再自行计算。
        spins = {
            "capacity": self.capacity, "hours": self.hours, "pr": self.pr,
            "d1": self.d1, "d2": self.d2, "price": self.price,
            "investment": self.investment, "opex": self.opex, "years": self.years,
        }
        for spin in spins.values():
            spin.blockSignals(True)
        try:
            self.name.setText(p["name"])
            for key, spin in spins.items():
                spin.setValue(p[key])
        finally:
            for spin in spins.values():
                spin.blockSignals(False)

        self._clear_red_borders()
        self.statusBar().showMessage(
            f"已回填项目 {pid}：{p['name']}，可直接修改后点击“立即计算”", 5000)

    def on_reset(self):
        self.apply(dict(name="示例项目", capacity=50, hours=1200, pr=0.80,
                        d1=2, d2=0.55, price=0.5, investment=100000,
                        opex=2000, years=25))
        self.statusBar().showMessage("已恢复默认参数", 3000)

    def on_clear(self):
        # 清空所有输入：项目名清空，数值框回到各自最小值。
        # 逐个屏蔽数值框信号，避免 setValue 连续触发多次 on_calc。
        spins = [self.capacity, self.hours, self.pr, self.d1, self.d2,
                 self.price, self.investment, self.opex, self.years]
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
        self.statusBar().showMessage("已清空参数与图表", 3000)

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

        # 仅填值，不自动计算：临时屏蔽数值框信号，避免 setValue 触发 on_calc
        spins = {
            "capacity": self.capacity, "hours": self.hours, "pr": self.pr,
            "d1": self.d1, "d2": self.d2, "price": self.price,
            "investment": self.investment, "opex": self.opex, "years": self.years,
        }
        for spin in spins.values():
            spin.blockSignals(True)
        try:
            self.name.setText(p["name"])
            for key, spin in spins.items():
                spin.setValue(p[key])
        finally:
            for spin in spins.values():
                spin.blockSignals(False)

        # 清除校验红框，提示用户手动计算
        self._clear_red_borders()
        self.statusBar().showMessage(
            f"已应用预设「{self.preset_combo.currentText()}」，请点击“立即计算”或按回车", 5000)

    def on_calc(self):
        # 实时计算时，如果用户正在拖拽滚动条，避免频繁重绘可以加防抖，
        # 这里直接计算，PySide6 的性能应对这点数据绰绰有余。
        # 防闪退：把“读取输入 + 校验 + 核心计算”整段包进 try/except，
        # 任何异常都弹窗提示，绝不把异常抛回 Qt 事件循环导致程序崩溃。
        try:
            p = self.collect()
            self._clear_red_borders()
            errors = validate_inputs(p)

            if errors:
                self._mark_red_borders(errors)
                self.result.setPlainText(
                    "输入错误：\n" + "\n".join(f"- {m}" for m in errors.values()))
                return

            gens = yearly_generation(p["capacity"], p["hours"], p["pr"],
                                     p["d1"], p["d2"], p["years"],
                                     peak_temp_c=self._local_temperature)
            nets = yearly_net_income(gens, p["price"], p["opex"])
            payback = static_payback(p["investment"], nets)
            irr = calculate_irr(p["investment"], nets)
            cum = cumulative_cashflow(p["investment"], nets)
            years_axis = list(range(1, p["years"] + 1))

            lines = [
                f"项目：{p['name']}",
                f"首年发电量：{gens[0]:,.0f} kWh",
                f"{p['years']} 年总发电量：{sum(gens):,.0f} kWh",
                f"首年净收益：{nets[0]:,.0f} 元",
                "静态回收期：无法回收" if payback is None else f"静态回收期：{payback:.2f} 年",
                "IRR：无法计算" if irr is None else f"IRR：{irr * 100:.2f}%",
                f"末年累计现金流：{cum[-1]:,.0f} 元",
            ]
            self.result.setPlainText("\n".join(lines))

            # 更新摘要卡片（突出核心指标）
            self.metric_irr.setText("—" if irr is None else f"{irr * 100:.2f}%")
            self.metric_payback.setText("无法回收" if payback is None else f"{payback:.2f} 年")
            self.metric_gen.setText(f"{gens[0]:,.0f} kWh")
            self.metric_net.setText(f"{nets[0]:,.0f} 元")

            self.ax1.clear()
            self.ax2.clear()
            draw_generation_chart(self.ax1, years_axis, gens,
                                  is_dark_mode=self.dark_mode)
            draw_cashflow_chart(self.ax2, years_axis, cum,
                                is_dark_mode=self.dark_mode)
            self.canvas.draw()
            # 缓存绘图数据，供切换深/浅色时按新主题重绘
            self._last_chart_data = (years_axis, gens, cum)
        except Exception as e:
            # 任何异常（非法数值、除零、计算异常等）都弹窗提示，避免闪退
            self.result.setPlainText(f"计算失败：{e}")
            QMessageBox.warning(
                self, "输入错误",
                "请输入合法的数字，并检查参数是否合理。")

    def on_save(self):
        p = self.collect()
        errors = validate_inputs(p)
        if errors:
            self._mark_red_borders(errors)
            self.statusBar().showMessage("保存失败：有输入错误", 3000)
            return
        try:
            pid = save_project(p, db_path=self.db_path)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self.refresh_project_list()
        self.statusBar().showMessage(f"已保存，项目 id = {pid}", 3000)

    def on_load(self):
        pid = self._selected_id()
        if pid is None:
            self.statusBar().showMessage("请先在历史列表选中一个项目。", 3000)
            return
        p = load_project(pid, db_path=self.db_path)
        if p is None:
            self.statusBar().showMessage(f"项目 {pid} 不存在。", 3000)
            return
        self.apply(p)
        self.statusBar().showMessage(f"已加载项目 {pid}：{p['name']}", 3000)

    def on_delete(self):
        pid = self._selected_id()
        if pid is None:
            self.statusBar().showMessage("请先在历史列表选中一个项目。", 3000)
            return
        ok = delete_project(pid, db_path=self.db_path)
        self.refresh_project_list()
        self.statusBar().showMessage(f"已删除项目 {pid}" if ok else f"项目 {pid} 不存在。", 3000)

    def on_backup(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "备份数据", "backup.db", "SQLite 数据库 (*.db);;所有文件 (*)")
        if not path:
            return  # 用户取消，直接返回，不做任何事
        try:
            out = backup_database(path, db_path=self.db_path)
            QMessageBox.information(self, "备份成功", f"数据已备份至：\n{out}")
            self.statusBar().showMessage(f"已备份：{out}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "备份失败", f"备份时出错：\n{e}")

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
            self.statusBar().showMessage("已恢复数据并刷新历史列表", 5000)
        except Exception as e:
            QMessageBox.warning(self, "恢复失败", f"恢复时出错：\n{e}")

    def export_csv_to(self, path: str | Path) -> Path:
        return export_csv(self.collect(), path)

    def export_html_to(self, path: str | Path) -> Path:
        return export_html(self.collect(), path)

    def on_export_csv(self):
        p = self.collect()
        errors = validate_inputs(p)
        if errors:
            self._mark_red_borders(errors)
            self.statusBar().showMessage("导出失败：有输入错误", 3000)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 CSV", f"{p['name']}.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            out = self.export_csv_to(path)
            self.statusBar().showMessage(f"已导出：{out}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def on_export_html(self):
        p = self.collect()
        errors = validate_inputs(p)
        if errors:
            self._mark_red_borders(errors)
            self.statusBar().showMessage("导出失败：有输入错误", 3000)
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 HTML", f"{p['name']}.html", "HTML (*.html)")
        if not path:
            return
        try:
            out = self.export_html_to(path)
            self.statusBar().showMessage(f"已导出：{out}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
