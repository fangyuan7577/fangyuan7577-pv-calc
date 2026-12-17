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


def _set_dark_titlebar(widget, dark: bool):
    """把某个顶层窗口（主窗口或对话框）的 Windows 标题栏设为深/浅色。

    弹窗是独立 HWND，主窗口设置过标题栏并不会自动继承；因此每个弹窗都要
    单独调用一次。非 Windows 或调用失败时静默跳过，不影响功能。
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(widget.winId())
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


from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFormLayout, QDoubleSpinBox,
    QLineEdit, QPushButton, QVBoxLayout, QHBoxLayout, QTextEdit,
    QComboBox, QCheckBox, QGroupBox, QSizePolicy, QListWidget, QListWidgetItem, QMessageBox,
    QLabel, QFrame, QFileDialog, QSplitter, QMenuBar, QStatusBar, QStackedWidget,
    QScrollArea, QAbstractItemView, QDialog, QTabWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QInputDialog, QProgressBar, QToolButton,
)
from PySide6.QtCore import Qt, QThread, Signal, QSettings, QEvent, QObject, QTimer
from PySide6.QtGui import (QGuiApplication, QAction, QPixmap, QKeySequence,
                           QIcon, QColor)

import requests

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure


def _add_collapsible_group(owner, layout, key: str, title: str, body,
                           expanded: bool = False) -> QToolButton:
    """在 layout 中加入「标题按钮 + 可折叠正文」一组控件（模块级，各面板共用）。

    body 可以是 QLabel，也可以是任何支持 setVisible 的 QWidget（如 QTableWidget）。
    owner 用于登记同步函数（owner._collapsibles[key]），便于程序化切换状态。
    """
    btn = QToolButton()
    btn.setCheckable(True)
    btn.setChecked(expanded)
    btn.setAutoRaise(True)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
    btn.setStyleSheet(
        "QToolButton{border:none;color:#94a3b8;font-size:11px;padding:2px;}")

    def _sync(*_a):
        on = btn.isChecked()
        body.setVisible(on)
        arrow = "▾ " if on else "▸ "
        act = "收起" if on else "展开"
        btn.setText(f"{arrow}{act}{title}")

    btn.clicked.connect(_sync)
    if not hasattr(owner, "_collapsibles"):
        owner._collapsibles = {}
    owner._collapsibles[key] = _sync
    layout.addWidget(btn)
    layout.addWidget(body)
    _sync()
    return btn


def _build_hourly_profile(obj: dict) -> dict | None:
    """把 Open-Meteo 逐时响应整理成「12 个月典型日」气象档案。

    按 (月, 小时) 求平均，得到每个月 24 点的辐照/温度/风速典型曲线。
    没有有效数据时返回 None，调用方据此退回典型日模型。
    """
    hourly = (obj or {}).get("hourly") or {}
    times = hourly.get("time") or []
    rad = hourly.get("shortwave_radiation") or []
    temp = hourly.get("temperature_2m") or []
    wind = hourly.get("wind_speed_10m") or []
    if not times or not rad:
        return None

    buckets: dict = {}
    for i, ts in enumerate(times):
        try:
            month = int(str(ts)[5:7])
            hour = int(str(ts)[11:13])
        except (ValueError, IndexError):
            continue
        g = rad[i] if i < len(rad) else None
        if g is None:
            continue
        t = temp[i] if i < len(temp) else None
        w = wind[i] if i < len(wind) else None
        buckets.setdefault((month, hour), []).append(
            (float(g), float(t) if t is not None else 20.0,
             float(w) if w is not None else 0.0))

    if not buckets:
        return None
    month_names = ["1月", "2月", "3月", "4月", "5月", "6月",
                   "7月", "8月", "9月", "10月", "11月", "12月"]
    months = []
    for m in sorted({k[0] for k in buckets}):
        irr, tmp, wnd = [], [], []
        for h in range(24):
            vals = buckets.get((m, h))
            if vals:
                irr.append(round(sum(v[0] for v in vals) / len(vals), 1))
                tmp.append(round(sum(v[1] for v in vals) / len(vals), 1))
                wnd.append(round(sum(v[2] for v in vals) / len(vals), 1))
            else:
                irr.append(0.0); tmp.append(20.0); wnd.append(0.0)
        months.append({"month": m, "label": month_names[m - 1],
                       "irradiance": irr, "temp": tmp, "wind": wnd})
    if not months:
        return None
    return {"months": months, "source": "open-meteo-hourly"}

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
from decision import (
    DEFAULT_GREEN_CERT_PRICE_PER_MWH, green_cert_summary,
    target_irr_analysis, annual_green_cert_revenue,
)
import preset_store
import montecarlo
import load_storage
import solar_model
import applog
from batch_excel import (
    export_template as export_batch_template,
    read_rows as read_batch_rows,
    read_csv_rows,
    batch_compute, export_summary,
)
from prices import PROVINCE_PLACEHOLDER, CITY_PLACEHOLDER, province_names, city_names, get_price


class _DialogTitlebarFilter(QObject):
    """应用级事件过滤器：弹窗显示时把系统标题栏同步成当前主题。

    QMessageBox / QInputDialog 多用静态方法创建，我们无法在构造处调用
    _set_dark_titlebar，于是在它们收到 Show 事件时统一处理一次。
    调用开销极小（单次 DWM API），无需去重。
    """

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def eventFilter(self, obj, event):
        try:
            if (event.type() == QEvent.Show
                    and isinstance(obj, (QMessageBox, QInputDialog, QDialog))):
                _set_dark_titlebar(obj, getattr(self.owner, "dark_mode", False))
        except Exception:
            pass
        return False   # 不拦截，事件继续正常处理


class WeatherWorker(QThread):
    """后台线程：调用 Open-Meteo 免鉴权 API 解析城市经纬度并获取辐照数据。

    所有网络请求都在 run() 中执行，绝不占用 UI 主线程；通过信号回传结果/错误。
    """
    # 成功：city, lat, lon, [每日辐照 kWh/m²], [估算日照小时], [日期], 日均最高温(℃),
    #       hourly_profile（逐时气象 12 个月典型日，可为 None）
    finished_ok = Signal(str, float, float, list, list, list, float, object)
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

            # 2) 历史气象（archive，整年逐时 + 逐日），一次请求拿到 12 个月
            #    旧实现用 forecast 接口只取「未来 7 天」，导致光储页年化实际只覆盖 1 个月。
            #    改用 archive 接口取「最近约一年」的实况：逐日辐照/最高温回填等效小时与温度，
            #    逐时辐照/温度/风速聚合 12 个月典型日驱动光储季节性模拟。
            import datetime as _dt
            _end = _dt.date.today() - _dt.timedelta(days=6)   # archive 有约 5 天延迟
            _start = _end - _dt.timedelta(days=365)
            solar_url = "https://archive-api.open-meteo.com/v1/archive"
            solar_params = {
                "latitude": lat,
                "longitude": lon,
                "start_date": _start.isoformat(),
                "end_date": _end.isoformat(),
                "daily": "shortwave_radiation_sum,temperature_2m_max",
                "hourly": "shortwave_radiation,temperature_2m,wind_speed_10m",
                "timezone": "auto",
            }
            solar_resp = requests.get(solar_url, params=solar_params, timeout=max(self.timeout, 20.0))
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

            # 3) 逐时辐照/温度/风速：直接复用上面 archive 那次请求的 hourly 部分
            #    （整年 1–12 月），驱动光储的季节性与逐时模拟。
            #    若 archive 未返回 hourly（个别坐标/日期），再单独请求 forecast 兜底，
            #    仍失败则 hourly_profile=None，光储页退回「典型日×365」并标注未联网。
            hourly_profile = _build_hourly_profile(solar)
            if hourly_profile is None:
                try:
                    h_resp = requests.get(
                        "https://api.open-meteo.com/v1/forecast",
                        params={"latitude": lat, "longitude": lon,
                                "hourly": "shortwave_radiation,temperature_2m,wind_speed_10m",
                                "timezone": "auto", "forecast_days": 7},
                        timeout=self.timeout)
                    h_resp.raise_for_status()
                    hourly_profile = _build_hourly_profile(h_resp.json())
                except Exception:
                    hourly_profile = None

            self.finished_ok.emit(resolved_name, lat, lon,
                                  rad_kwh, sun_hours, dates, float(avg_tmax),
                                  hourly_profile)
        except Exception:
            self.failed.emit("网络连接失败或城市不存在")


# 当前软件版本号；检查更新时与 GitHub 最新 Release 的 tag 比较。
# 唯一源头：界面标题、关于窗口的短版本号都由 APP_VERSION 派生，改版本只改这一行。
# 注意：发版时另需手动同步 version_info.txt（exe 文件属性）与 README.md / releases/<tag>.md。
APP_VERSION = "4.1.0"
APP_VERSION_DISPLAY = "v" + ".".join(APP_VERSION.split(".")[:2])   # 形如 v4.1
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
        self.setWindowTitle(f"光伏项目收益测算器 {APP_VERSION_DISPLAY}")
        self.resize(1120, 740)
        # 标题栏左上角图标：不设的话会显示 Qt 默认图标
        self._setup_window_icon()

        # 支持把 CSV / Excel 文件直接拖进窗口导入
        self.setAcceptDrops(True)

        setup_chinese_font()
        self._setup_style()
        self._setup_menubar()

        # 应用级事件过滤器：让所有 QMessageBox / QInputDialog（用静态方法创建、
        # 我们无法逐个接管）在显示时也同步深色标题栏，避免「主体深色、标题栏白色」。
        self._dialog_theme_filter = _DialogTitlebarFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self._dialog_theme_filter)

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
        # 左栏不出现横向滚动条：宽度按内容最小需求设定，避免左右拖动
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setFrameShape(QFrame.NoFrame)  # 去掉默认边框，视觉更融合
        # 主界面左栏内容最小需要 375px；纵向滚动条还要占约 14px，
        # 因此给到 396 才能保证内容不被横向裁切（不出现横向滚动条）
        left_scroll.setMinimumWidth(396)
        left_scroll.setMaximumWidth(470)
        # 供“演示模式”隐藏/恢复
        self.left_scroll = left_scroll
        self.splitter = splitter

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([396, 904])  # 左栏宽度按内容+纵向滚动条需求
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
        if not getattr(self, "_centered_after_show", False):
            self._centered_after_show = True
            # 用单次定时器等布局完成后再居中：__init__ 时窗口还是初始尺寸，
            # show() 后会被 minimumSizeHint 撑大，只有此时居中才准确。
            QTimer.singleShot(0, self._center_on_screen)


    def _build_left_panel(self):
        """构建左侧参数面板（预设 / 在线数据 / 参数表单 / 按钮 / 历史列表）。"""
        # ---------- 左侧：快捷预设 + 表单 + 按钮 + 历史列表 ----------
        left_widget = QWidget()
        left = QVBoxLayout(left_widget)
        left.setContentsMargins(10, 10, 10, 10)
        left.setSpacing(8)  # 收紧左侧各分组之间的垂直间距

        # 快捷预设场景（顶部工具区）：下拉框启动时从 presets.json 动态加载
        preset_group = QGroupBox("快捷预设场景")
        preset_layout = QHBoxLayout(preset_group)
        self.preset_combo = QComboBox()
        self.btn_apply_preset = QPushButton("应用预设")
        self.btn_apply_preset.clicked.connect(self.on_apply_preset)
        self.btn_manage_presets = QPushButton("管理预设")
        self.btn_manage_presets.setToolTip("新增 / 覆盖 / 重命名 / 删除本地预设")
        self.btn_manage_presets.clicked.connect(self.on_manage_presets)
        preset_layout.addWidget(self.preset_combo, 1)
        preset_layout.addWidget(self.btn_apply_preset)
        preset_layout.addWidget(self.btn_manage_presets)
        left.addWidget(preset_group)

        # 按地区快速套参数：选省份 → 自动带出参考电价与资源区推荐等效满发小时（可再微调）
        region_group = QGroupBox("按地区套参数")
        region_layout = QHBoxLayout(region_group)
        self.region_combo = QComboBox()
        self.region_combo.addItem("（选择省份）")
        self.region_combo.addItems(list(preset_store.PROVINCE_PROFILE.keys()))
        self.btn_apply_region = QPushButton("套用")
        self.btn_apply_region.setToolTip(
            "按所选省份带出参考电价与该地区推荐等效满发小时（售前经验值，可再微调）")
        self.btn_apply_region.clicked.connect(self.on_apply_region)
        region_layout.addWidget(self.region_combo, 1)
        region_layout.addWidget(self.btn_apply_region)
        left.addWidget(region_group)
        # 预设从本地 JSON 加载并填充下拉框（失败自动回退默认）
        self._reload_presets()

        # 在线获取当地辐照数据（Open-Meteo，免鉴权）
        # 该分组不再放在左侧面板，而是收进「数据 → 在线辐照数据…」菜单弹窗。
        self.weather_group = QGroupBox("在线辐照数据")
        weather_group = self.weather_group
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
        # 不加入左侧布局；初始挂到窗口下并隐藏，供菜单弹窗装载
        weather_group.setParent(self)
        weather_group.hide()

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
        self.price = self._spin(0.1, 1.5, 0.5, 4, " 元/kWh")  # 4 位小数：容纳燃煤基准价(如 0.3910)
        self.investment = self._spin(1, 5e8, 100000, 0, " 元")
        self.opex = self._spin(0, 1e7, 2000, 0, " 元/年")
        self.years = self._spin(1, 30, 25, 0, " 年")

        # 智能联动：按每瓦单价估算总投资、按每 kW 单价估算运维成本
        self.investment.setMinimum(0.0001)  # 「万元」显示单位下也要能表示正数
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

        # 投资单位、锁定开关等收进独立「高级选项」，让「项目参数」只保留纯数值项
        self.invest_unit_combo = QComboBox()
        self.invest_unit_combo.addItems(["元", "万元"])
        self.invest_unit_combo.currentTextChanged.connect(self._on_invest_unit_changed)
        self.form.addRow("投资单位", self.invest_unit_combo)

        left.addWidget(form_group)

        # 「高级选项」：联动 / 锁定 / 绿证，收纳零散勾选项，左侧更清爽
        adv_group = QGroupBox("高级选项")
        adv = QFormLayout(adv_group)
        adv.setLabelAlignment(Qt.AlignRight)
        adv.setSpacing(6)
        adv.setContentsMargins(10, 8, 10, 8)

        # 智能联动：容量变动时自动估算投资与运维
        self.chk_auto_link = QCheckBox("容量变动时自动估算投资与运维")
        self.chk_auto_link.setChecked(True)
        self.chk_auto_link.toggled.connect(self.on_auto_link_toggled)
        adv.addRow("", self.chk_auto_link)
        self.unit_price = self._spin(0.1, 20.0, DEFAULT_UNIT_PRICE_PER_W, 2, " 元/W")
        self.opex_unit = self._spin(1, 500, DEFAULT_OPEX_PER_KW_YEAR, 0, " 元/kW/年")
        adv.addRow("每瓦单价", self.unit_price)
        adv.addRow("运维单价", self.opex_unit)

        # 参数锁定：反复试算时保护手填值不被预设 / 联网 / 联动覆盖
        self.chk_lock_price = QCheckBox("锁定电价（不被预设 / 联网覆盖）")
        self.chk_lock_price.toggled.connect(self._on_lock_price_toggled)
        adv.addRow("", self.chk_lock_price)
        self.chk_lock_investment = QCheckBox("锁定总投资（不被预设 / 联动覆盖）")
        self.chk_lock_investment.toggled.connect(self._on_lock_investment_toggled)
        adv.addRow("", self.chk_lock_investment)

        # 绿证 / 碳收益：开关 + 绿证单价，控制摘要卡片「绿证收益」是否计入
        self.chk_green_cert = QCheckBox("计入绿证/碳收益")
        self.chk_green_cert.setChecked(False)
        self.chk_green_cert.toggled.connect(self._on_green_cert_toggled)
        adv.addRow("", self.chk_green_cert)
        self.cert_price = self._spin(
            0, 500, DEFAULT_GREEN_CERT_PRICE_PER_MWH, 0, " 元/张")
        self.cert_price.setToolTip("绿证参考单价，1 张 = 1000 kWh（1 MWh）")
        self.cert_price.setEnabled(False)
        self.cert_price.valueChanged.connect(self.on_calc)
        adv.addRow("绿证单价", self.cert_price)

        left.addWidget(adv_group)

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
        # 该分组不再放在左侧面板，而是收进「数据 → 历史项目…」菜单弹窗。
        self.hist_group = QGroupBox("历史项目")
        hist_group = self.hist_group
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

        # 对比按钮：点击后弹窗选择两个方案（无需在列表中 Ctrl 多选）
        self.btn_compare = QPushButton("图表对比（点击选择两个方案）")
        self.btn_compare.setObjectName("btnCompare")
        self.btn_compare.setToolTip(
            "点击后弹出选择窗口，勾选两个方案即可叠加两条现金流折线对比")
        self.btn_compare.clicked.connect(self.on_compare_selected)
        # 选中数量变化时同步按钮可用状态，避免用户点了才被告知选错
        self.hist_list.itemSelectionChanged.connect(self._update_compare_button)
        hist_layout.addWidget(self.btn_compare)
        # 不加入左侧布局；初始挂到窗口下并隐藏，供菜单弹窗装载
        hist_group.setParent(self)
        hist_group.hide()
        # 初始状态（无选中）就禁用对比按钮
        self._update_compare_button()

        # 历史分组已移入菜单弹窗，左侧剩余空间用弹簧收尾，避免控件被拉伸
        left.addStretch(1)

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
        # 环保/绿证：首年等效减排 CO₂ 与绿证收益（绿证收益按开关与单价计算）
        co2_box, self.metric_co2 = _metric("首年减排 CO₂")
        cert_box, self.metric_cert = _metric("绿证收益")
        for i, b in enumerate((irr_box, payback_box, gen_box, net_box,
                               co2_box, cert_box)):
            if i:
                summary_layout.addWidget(_vline())
            # 每个指标等分拉伸，窗口变窄时同步收缩而不是撑宽窗口
            summary_layout.addLayout(b, 1)

        # 次要指标行：NPV / 动态回收期 / LCOE（一行紧凑文本，避免再加卡片撑宽窗口）
        self.lbl_extra_metrics = QLabel("")
        self.lbl_extra_metrics.setObjectName("metricCaption")
        self.lbl_extra_metrics.setWordWrap(True)
        self.lbl_extra_metrics.setTextInteractionFlags(Qt.TextSelectableByMouse)
        summary_outer.addWidget(self.lbl_extra_metrics)

        # 常驻「已固定关键假设」提示：提醒用户这些值不会随参数变化，避免误读结果
        self.lbl_assumptions = QLabel(
            "⚠ 固定假设：税前·全自有资金·不含融资/税/残值；年运维恒定（不含通胀、"
            "逆变器更换、保险清洗）；售前快速估算，不作设计/融资依据。")
        self.lbl_assumptions.setObjectName("metricCaption")
        self.lbl_assumptions.setWordWrap(True)
        self.lbl_assumptions.setStyleSheet("font-size:11px;color:#b45309;")
        self.lbl_assumptions.setTextInteractionFlags(Qt.TextSelectableByMouse)
        summary_outer.addWidget(self.lbl_assumptions)

        # 第二个行：评级徽标 + 功能操作按钮
        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        # IRR 红绿灯评级标签：随 IRR 数值实时变色，给「好不好」一个直观结论
        self.irr_badge = QLabel("—")
        self.irr_badge.setObjectName("irrBadge")
        self.irr_badge.setAlignment(Qt.AlignCenter)
        action_row.addWidget(self.irr_badge)
        action_row.addStretch(1)

        # 说明：分析类（敏感度 / 目标反算 / 健康度 / 方案对比）与分享类
        # （复制摘要 / 二维码）已收入顶部菜单，减少按钮区拥挤；
        # 这里只保留上下文的「返回概览」与「演示模式」。
        self.btn_back_overview = QPushButton("返回概览")
        self.btn_back_overview.clicked.connect(self.on_back_overview)
        self.btn_back_overview.setVisible(False)
        action_row.addWidget(self.btn_back_overview)

        # 演示模式（F11）：隐藏左侧参数面板，图表铺满，适合汇报
        self.btn_present = QPushButton("演示模式")
        self.btn_present.setObjectName("btnPresent")
        self.btn_present.setToolTip("隐藏左侧参数面板，图表铺满全屏（F11）")
        self.btn_present.clicked.connect(self.on_toggle_presentation)
        action_row.addWidget(self.btn_present)

        summary_outer.addLayout(action_row)

        right.addWidget(self.summary_card)

        # 详细结果文本：作为图表右侧的「分析结果」边栏，默认隐藏。
        # 主计算的核心结论已由上方摘要卡片呈现；此框仅在「敏感度 / 方案对比 /
        # 健康度」等需要逐条文字时，出现在图表旁边（而不是压在图表上方），
        # 既方便对照图形阅读，又不占用图表的纵向空间。
        self.result = QTextEdit()
        self.result.setObjectName("resultCard")
        self.result.setReadOnly(True)
        self.result.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.result.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.result.setFixedWidth(320)
        self.result.setMinimumHeight(0)
        self.result.setPlainText("填写参数后，数据将自动更新。")
        self.result.setVisible(False)   # 默认隐藏，仅在分析视图时出现在图表旁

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

        # 图表视图页内容：顶部「视图选择器」+ 左侧图表堆叠 + 右侧「分析结果」边栏。
        # 视图选择器把 概览/敏感度/健康度/方案对比 四种图表统一在一个下拉里切换，
        # 取代原先散落在「分析」菜单的入口；结果框与图表并排，默认隐藏。
        chart_view = QWidget()
        chart_view_v = QVBoxLayout(chart_view)
        chart_view_v.setContentsMargins(0, 0, 0, 0)
        chart_view_v.setSpacing(6)

        sel_row = QHBoxLayout()
        sel_row.setSpacing(6)
        sel_row.addWidget(QLabel("视图"))
        self.chart_view_combo = QComboBox()
        # 与 chart_stack 索引一一对应
        self.chart_view_combo.addItem("概览双图", 0)
        self.chart_view_combo.addItem("敏感度分析", 1)
        self.chart_view_combo.addItem("方案对比", 2)
        self.chart_view_combo.addItem("健康度雷达", 3)
        self.chart_view_combo.currentIndexChanged.connect(self._on_chart_view_selected)
        sel_row.addWidget(self.chart_view_combo)
        sel_row.addStretch(1)
        chart_view_v.addLayout(sel_row)

        chart_row = QHBoxLayout()
        chart_row.setContentsMargins(0, 0, 0, 0)
        chart_row.setSpacing(8)
        chart_row.addWidget(self.chart_stack, 1)
        chart_row.addWidget(self.result)
        chart_view_v.addLayout(chart_row, 1)

        # 用标签页「图表视图 / 逐年明细表 / 风险模拟 / 光储模拟」并列：
        # 图表视图内沿用原 chart_stack（概览／敏感度／对比／雷达）的多视图切换逻辑；
        # 逐年明细表逐格列出每年的发电量、衰减率、净现金流、累计现金流和回本状态；
        # 风险模拟为蒙特卡洛沙盘，切到该页时自动按当前参数模拟一次；
        # 光储模拟为负荷曲线 + 光伏 + 储能的逐小时能量流与收益测算。
        self.view_tabs = QTabWidget()
        self.view_tabs.setDocumentMode(True)          # 更轻量的标签条外观
        self.view_tabs.setTabPosition(QTabWidget.North)
        self.view_tabs.addTab(chart_view, "图表视图")
        self.view_tabs.addTab(self._build_detail_table(), "逐年明细表")
        self.view_tabs.addTab(self._build_montecarlo_panel(), "风险模拟")
        self.view_tabs.addTab(self._build_load_storage_panel(), "光储模拟")
        self.view_tabs.currentChanged.connect(self._on_view_tab_changed)
        self._apply_view_tabs_theme(self.dark_mode)
        right.addWidget(self.view_tabs, stretch=1)

        return right_widget, right

    def _build_load_storage_panel(self) -> QWidget:
        """构建「光储模拟」页：负荷曲线 + 光伏 + 储能的逐小时能量流与收益。"""
        self.ls_panel = LoadStoragePanel(self)
        return self.ls_panel

    def _on_view_tab_changed(self, index: int):
        """切页钩子：风险模拟页自动跑一次；光储模拟页首次进入时自动算一次。"""
        try:
            if index == 2 and hasattr(self, "mc_panel"):
                if self.mc_panel.can_auto_run():
                    self.mc_panel.start(auto=True)
            elif index == 3 and hasattr(self, "ls_panel"):
                self.ls_panel.maybe_auto_run()
        except Exception:
            pass

    def _build_montecarlo_panel(self) -> QWidget:
        """构建「风险模拟」页：内嵌蒙特卡洛沙盘（与逐年明细表并列的第三个标签页）。"""
        self.mc_panel = MonteCarloPanel(self)
        return self.mc_panel

    def _apply_view_tabs_theme(self, is_dark: bool):
        """视图标签页（图表视图 / 逐年明细表）主题配色，代码内联不依赖 QSS。"""
        if not hasattr(self, "view_tabs"):
            return
        if is_dark:
            self.view_tabs.setStyleSheet(
                "QTabWidget::pane{border:1px solid #3c3c3c;border-radius:6px;"
                "top:-1px;background:#252526;}"
                "QTabBar::tab{background:#2b2b2b;color:#a0a0a0;padding:7px 18px;"
                "margin-right:2px;border:1px solid #3c3c3c;border-bottom:none;"
                "border-top-left-radius:6px;border-top-right-radius:6px;font-size:13px;}"
                "QTabBar::tab:selected{background:#252526;color:#60a5fa;"
                "border-bottom:2px solid #60a5fa;font-weight:600;}"
                "QTabBar::tab:hover:!selected{color:#c8c8c8;background:#313131;}")
        else:
            self.view_tabs.setStyleSheet(
                "QTabWidget::pane{border:1px solid #e5e7eb;border-radius:6px;"
                "top:-1px;background:#ffffff;}"
                "QTabBar::tab{background:#f1f5f9;color:#64748b;padding:7px 18px;"
                "margin-right:2px;border:1px solid #e5e7eb;border-bottom:none;"
                "border-top-left-radius:6px;border-top-right-radius:6px;font-size:13px;}"
                "QTabBar::tab:selected{background:#ffffff;color:#2563eb;"
                "border-bottom:2px solid #2563eb;font-weight:600;}"
                "QTabBar::tab:hover:!selected{color:#334155;background:#e9eef5;}")

    def _build_detail_table(self) -> QWidget:
        """构建「逐年明细表」页：汇总条 + 表格（年份/发电量/衰减率/净现金流/累计/回本）。"""
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(12, 10, 12, 8)
        lay.setSpacing(8)

        # ---- 顶部汇总条：一眼看到全周期关键数字，不必翻到底 ----
        self.detail_summary = QLabel("—")
        self.detail_summary.setObjectName("detailSummary")
        self.detail_summary.setWordWrap(True)
        lay.addWidget(self.detail_summary)

        self.detail_table = QTableWidget(0, 6)
        self.detail_table.setHorizontalHeaderLabels(
            ["年份", "当年发电量 (kWh)", "衰减率", "年净现金流 (元)",
             "累计现金流 (元)", "是否回本"])
        self.detail_table.verticalHeader().setVisible(False)
        self.detail_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.detail_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.detail_table.setFocusPolicy(Qt.NoFocus)
        self.detail_table.setAlternatingRowColors(True)
        self.detail_table.setWordWrap(False)
        self.detail_table.verticalHeader().setDefaultSectionSize(28)
        hh = self.detail_table.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setMinimumSectionSize(64)
        hh.setFixedHeight(34)
        # 数值列平分宽度；年份/衰减率/回本按内容收紧
        hh.setSectionResizeMode(QHeaderView.Stretch)
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        lay.addWidget(self.detail_table, stretch=1)

        # ---- 底部：口径说明 + 快捷操作 ----
        foot = QHBoxLayout()
        self.detail_hint = QLabel("")
        self.detail_hint.setStyleSheet("color:#94a3b8;font-size:11px;")
        self.detail_hint.setText(
            "累计现金流已计入初始总投资（第 1 年 = 首年净收益 − 总投资）；"
            "「累计」首次由负转正（≥0）的年份即为回本之年。")
        self.detail_hint.setWordWrap(True)
        foot.addWidget(self.detail_hint, 1)

        self.btn_detail_csv = QPushButton("导出 CSV")
        self.btn_detail_csv.setObjectName("btnCopy")
        self.btn_detail_csv.setToolTip("把逐年明细导出为 CSV（Excel 可直接打开）")
        self.btn_detail_csv.clicked.connect(self.on_export_csv)
        self.btn_detail_copy = QPushButton("复制表格")
        self.btn_detail_copy.setObjectName("btnCopy")
        self.btn_detail_copy.setToolTip("把逐年明细复制到剪贴板（可直接粘进 Excel）")
        self.btn_detail_copy.clicked.connect(self._copy_detail_table)
        foot.addWidget(self.btn_detail_csv)
        foot.addWidget(self.btn_detail_copy)
        lay.addLayout(foot)

        # 应用与当前主题匹配的表格配色（不依赖 QSS，深/浅色都能看清）
        self._apply_detail_table_theme(self.dark_mode)
        return wrap

    def _copy_detail_table(self):
        """把明细表以制表符分隔复制到剪贴板，粘到 Excel 即分列。"""
        t = self.detail_table
        if t.rowCount() == 0:
            self._toast("暂无明细可复制，请先完成一次计算", 3000)
            return
        headers = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
        lines = ["\t".join(headers)]
        for row in range(t.rowCount()):
            lines.append("\t".join(
                (t.item(row, c).text() if t.item(row, c) else "")
                for c in range(t.columnCount())))
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText("\n".join(lines))
            self._toast("逐年明细已复制到剪贴板", 3000)

    def _apply_detail_table_theme(self, is_dark: bool):
        """按主题给明细表设置表头 / 斑马纹 / 文字配色（代码内联，兼容深色主题）。"""
        t = self.detail_table
        if is_dark:
            qss = (
                "QTableWidget{background:#252526;color:#d4d4d4;"
                "alternate-background-color:#2b2b2b;gridline-color:#3c3c3c;"
                "border:1px solid #3c3c3c;selection-background-color:#264f78;}"
                "QHeaderView::section{background:#2d2d2d;color:#c8c8c8;"
                "border:none;border-bottom:1px solid #3c3c3c;padding:6px 4px;}"
                "QTableCornerButton::section{background:#2d2d2d;border:none;}"
            )
        else:
            qss = (
                "QTableWidget{background:#ffffff;color:#1e293b;"
                "alternate-background-color:#f6f8fb;gridline-color:#e5e7eb;"
                "border:1px solid #e5e7eb;selection-background-color:#dbeafe;}"
                "QHeaderView::section{background:#f1f5f9;color:#475569;"
                "border:none;border-bottom:1px solid #e5e7eb;padding:6px 4px;}"
                "QTableCornerButton::section{background:#f1f5f9;border:none;}"
            )
        t.setStyleSheet(qss)
        # 顶部汇总条同期适配（避免用 QSS 改两份样式表，代码内联即可）
        if hasattr(self, "detail_summary"):
            if is_dark:
                self.detail_summary.setStyleSheet(
                    "background:#2d2d2d;color:#e8e8e8;border:1px solid #3c3c3c;"
                    "border-radius:6px;padding:8px 12px;font-size:12px;")
            else:
                self.detail_summary.setStyleSheet(
                    "background:#eff6ff;color:#1e3a8a;border:1px solid #bfdbfe;"
                    "border-radius:6px;padding:8px 12px;font-size:12px;")

    def _refresh_detail_table(self, p: dict, r: dict):
        """把一次计算的结果逐行填入明细表（年份 / 发电量 / 衰减率 / 净现金流 / 累计 / 回本）。

        视觉增强（不影响数值口径）：
        - 顶部汇总条：总发电量 / 总净收益 / 末年累计现金流 / 回本年；
        - 首个回本年份整行高亮，并写入表内备注；
        - 净现金流、累计现金流按正负着色（红负/绿正），便于快速扫读。
        """
        t = self.detail_table
        gens, nets, cum = r["gens"], r["nets"], r["cum"]
        years = len(gens)
        t.setRowCount(years)

        d1 = float(p.get("d1", 0.0))     # 首年衰减率（%）
        d2 = float(p.get("d2", 0.0))     # 后续年衰减率（%）
        investment = float(p.get("investment", 0.0))
        dark = self.dark_mode
        # 正负着色：深色底用亮一档，浅色底用深一档，保证对比度
        pos_color = "#4ade80" if dark else "#16a34a"
        neg_color = "#f87171" if dark else "#dc2626"
        payback_row_color = "#3a2f12" if dark else "#fef9c3"   # 回本行底色
        payback_changed = False

        payback_reached = False
        first_payback_year = None
        for i in range(years):
            row_year = i + 1
            # 衰减率：第 1 年为首年衰减（相对首年基线）；第 2 年起为后续年逐年衰减
            if row_year == 1:
                decay_txt = "—" if d1 == 0 else f"{d1:.2f}%（首年）"
            else:
                decay_txt = f"{d2:.2f}%" if d2 else "0.00%"
            c = cum[i]
            if not payback_reached and c >= 0:
                payback_reached = True
                first_payback_year = row_year
            payback_txt = "已回本" if payback_reached else "未回本"

            cells = [
                str(row_year),
                f"{gens[i]:,.0f}",
                decay_txt,
                f"{nets[i]:,.0f}",
                f"{c:,.0f}",
                payback_txt,
            ]
            is_payback_row = (row_year == first_payback_year)
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0 or col == 5:
                    item.setTextAlignment(Qt.AlignCenter)
                else:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                # 净现金流 / 累计现金流按正负着色
                if col in (3, 4):
                    val = nets[i] if col == 3 else cum[i]
                    if val < 0:
                        item.setForeground(QColor(neg_color))
                    elif val > 0:
                        item.setForeground(QColor(pos_color))
                # 回本那一行 / 回本状态列加粗，突出里程碑
                if is_payback_row or (col == 5 and payback_reached):
                    f = item.font()
                    f.setBold(True)
                    item.setFont(f)
                if is_payback_row and col != 5:
                    item.setBackground(QColor(payback_row_color))
                t.setItem(i, col, item)

        # ---- 顶部汇总条 ----
        total_gen = sum(gens)
        total_net = sum(nets)
        final_cum = cum[-1]
        pb_txt = (f"第 {first_payback_year} 年" if first_payback_year
                  else "期内未回本")
        self.detail_summary.setText(
            f"全周期汇总：总发电量 {total_gen:,.0f} kWh　·　"
            f"总净收益 {total_net:,.0f} 元　·　"
            f"末年累计现金流 {final_cum:,.0f} 元　·　回本：{pb_txt}")

        # ---- 底部口径说明 ----
        self.detail_hint.setText(
            f"初始总投资：{investment:,.0f} 元（累计现金流以此为起点：第 1 年 = 首年净收益 − 总投资）；"
            "「累计」首次 ≥ 0 的年份即为回本之年，已高亮显示。")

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
        """把主窗口在屏幕可用区域内居中，并保证不超出屏幕（小屏自动缩小）。"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        # 用 availableGeometry 排除任务栏/菜单栏占用
        geo = screen.availableGeometry()
        # 若窗口比可用区域还大（小屏/高分屏缩放），先收缩到屏幕内再居中
        max_w = max(720, geo.width() - 40)
        max_h = max(560, geo.height() - 40)
        cur = self.size()
        if cur.width() > max_w or cur.height() > max_h:
            self.resize(min(cur.width(), max_w), min(cur.height(), max_h))
        # 用 frameGeometry 才能把标题栏/边框算进去，否则会整体偏下
        frame = self.frameGeometry()
        frame.moveCenter(geo.center())
        self.move(frame.topLeft())
        # 兜底：仍越界（多屏/缩放异常）时把左上角夹回可用区域
        f2 = self.frameGeometry()
        nx = max(geo.left(), min(f2.left(), geo.right() - f2.width() + 1))
        ny = max(geo.top(), min(f2.top(), geo.bottom() - f2.height() + 1))
        if (nx, ny) != (f2.left(), f2.top()):
            self.move(nx, ny)

    # ---------------- 拖拽导入 CSV / Excel ----------------
    SUPPORTED_DROP_SUFFIXES = (".csv", ".xlsx", ".xlsm")
    LEGACY_EXCEL_SUFFIXES = (".xls",)   # 旧版二进制 Excel，openpyxl 不支持，需另存为 xlsx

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
            # 拖入旧版 .xls 时给出明确指引，而不是静默忽略
            legacy = next((f for f in files
                           if f.suffix.lower() in self.LEGACY_EXCEL_SUFFIXES), None)
            if legacy is not None:
                event.acceptProposedAction()
                self._warn(
                    "不支持旧版 .xls",
                    f"{legacy.name} 是旧版 Excel 格式（.xls），无法直接读取。\n\n"
                    "请用 Excel 打开后「另存为」.xlsx，再拖进来即可。")
                return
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
        """把参数字典回填到左侧表单（不触发多次计算）。

        被「锁定」的参数（电价 / 总投资）不回填，保证反复试算时锁定值
        不会被预设、加载历史、拖拽导入等自动回填覆盖。
        """
        spins = self._param_spins()
        # 计算需要跳过的锁定字段
        skip = set()
        if getattr(self, "chk_lock_price", None) and self.chk_lock_price.isChecked():
            skip.add("price")
        if (getattr(self, "chk_lock_investment", None)
                and self.chk_lock_investment.isChecked()):
            skip.add("investment")
        for spin in spins.values():
            spin.blockSignals(True)
        try:
            self.name.setText(str(p.get("name", "")))
            for key, spin in spins.items():
                if key in p and key not in skip:
                    spin.setValue(self._to_display_investment(key, p[key]))
        finally:
            for spin in spins.values():
                spin.blockSignals(False)
        self._clear_red_borders()

    def _to_display_investment(self, key: str, value):
        """回填投资额时按当前显示单位换算：内部参数为「元」，字段可能显示「万元」。"""
        if key == "investment" and getattr(self, "_invest_unit", "元") == "万元":
            try:
                return float(value) / 10000.0
            except (TypeError, ValueError):
                return value
        return value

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
        self._invest_unit = "元"        # 总投资显示单位："元" / "万元"（内部始终存元）
        self._target_irr_default = 8.0  # 「目标反算」弹窗上次使用的目标 IRR（%）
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
        """让操作系统标题栏跟随应用主题（仅 Windows，其他平台静默跳过）。"""
        _set_dark_titlebar(self, dark)

    def on_toggle_theme(self, checked: bool):
        self._apply_theme(bool(checked))
        self._save_pref("ui/dark_mode", bool(checked))   # 记住深浅色选择
        self._redraw_charts()  # 主题变化后按新模式重绘图表
        # 明细表 / 标签页配色也跟随主题（用代码内联，不依赖 QSS）
        if hasattr(self, "detail_table"):
            self._apply_detail_table_theme(self.dark_mode)
            self._apply_view_tabs_theme(self.dark_mode)
            # 正负/回本行着色依赖主题，按缓存数据重绘一次表格配色
            data = getattr(self, "_last_chart_data", None)
            if data is not None:
                try:
                    self._refresh_detail_table(self.collect(), compute_project(
                        self.collect(), peak_temp_c=self._local_temperature))
                except Exception:
                    pass
        # 风险模拟面板图表配色也跟随主题
        if hasattr(self, "mc_panel"):
            try:
                self.mc_panel.refresh_theme()
            except Exception:
                pass
        # 光储模拟面板配色也跟随主题
        if hasattr(self, "ls_panel"):
            try:
                self.ls_panel.refresh_theme()
            except Exception:
                pass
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
                    self.metric_co2, self.metric_cert):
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
        inv_yen = estimate_investment(cap, self.unit_price.value())  # 估计值单位：元
        opx = estimate_opex(cap, self.opex_unit.value())
        # 按当前显示单位换算总投资（「万元」时 /10000），再夹到控件合法区间
        inv_display = (inv_yen / 10000.0
                       if getattr(self, "_invest_unit", "元") == "万元" else inv_yen)
        inv_display = max(self.investment.minimum(),
                          min(self.investment.maximum(), inv_display))
        opx = max(self.opex.minimum(), min(self.opex.maximum(), opx))
        # 锁定总投资时，不覆盖用户填写的投资额，只重估运维
        locked = getattr(self, "chk_lock_investment", None)
        skip_investment = bool(locked and locked.isChecked())
        pairs = [(self.opex, opx)]
        if not skip_investment:
            pairs.insert(0, (self.investment, inv_display))
        for spin, val in pairs:
            spin.blockSignals(True)
            try:
                spin.setValue(val)
            finally:
                spin.blockSignals(False)

    # ---------------- 单位切换（元 / 万元）与参数锁定 ----------------
    def _on_invest_unit_changed(self, unit: str):
        """在「元 / 万元」之间切换总投资输入框的显示单位，数值随之换算。

        内部始终以「元」存储（与 calculator 保持一致），切换只改善显示、
        方便在大额项目上避免满屏 0，不改变真值和计算结果。
        """
        if not hasattr(self, "invest_unit_combo"):
            return
        target = "万元" if unit == "万元" else "元"
        if getattr(self, "_invest_unit", None) == target:
            return
        yen = self._invest_value_yen()   # 先用旧单位换算成元，保证真值不丢
        self._invest_unit = target
        self.investment.blockSignals(True)
        try:
            if target == "万元":
                # 元 -> 万元：设范围（万元区间）再换算显示，避免被元范围下限夹成 1
                self.investment.setRange(0.0001, 50000)
                self.investment.setDecimals(3)
                self.investment.setValue(yen / 10000.0)
                self.investment.setSuffix(" 万元")
            else:
                # 万元 -> 元：还原范围、精度与后缀
                self.investment.setRange(1, 5e8)
                self.investment.setDecimals(0)
                self.investment.setValue(yen)
                self.investment.setSuffix(" 元")
        finally:
            self.investment.blockSignals(False)

    def _on_lock_price_toggled(self, checked: bool):
        """锁定电价：勾选后置灰输入框，且不被预设 / 联网取数覆盖。"""
        if hasattr(self, "price"):
            self.price.setReadOnly(bool(checked))
        self._toast("已锁定电价，应用预设 / 联网取数不再覆盖" if checked
                    else "已解锁电价", 2500)

    def _on_lock_investment_toggled(self, checked: bool):
        """锁定总投资：勾选后置灰输入框，且不被预设 / 容量联动覆盖。"""
        if hasattr(self, "investment"):
            self.investment.setReadOnly(bool(checked))
        self._toast("已锁定总投资，容量联动 / 应用预设不再覆盖" if checked
                    else "已解锁总投资", 2500)

    # ---------------- 绿证/碳收益 与 目标 IRR 反算 ----------------
    def _on_green_cert_toggled(self, checked: bool):
        """绿证收益开关：联动启用单价输入，并即时刷新摘要卡片。"""
        self.cert_price.setEnabled(bool(checked))
        # 复算一次以更新摘要卡片的「绿证收益」
        self.on_calc()

    def on_target_irr_dialog(self):
        """弹出「目标反算」小窗口：输入目标 IRR，输出三项决策依据。

        安全设计：默认只展示结果、不改动任何参数；「应用该电价」为可选动作，
        即便点击也先弹确认。
        """
        try:
            p = self.collect()
            errors = validate_inputs(p)
            if errors:
                self._warn("参数有误",
                           "请先修正左侧红字提示的参数，再做目标反算。")
                return
        except Exception as e:
            self._warn("无法反算", f"读取参数失败：{e}")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("目标 IRR 反算")
        dlg.setMinimumWidth(400)
        # 弹窗是独立窗口，标题栏需单独同步主题，否则深色模式下会是白标题栏
        _set_dark_titlebar(dlg, self.dark_mode)
        vbox = QVBoxLayout(dlg)
        vbox.setContentsMargins(20, 16, 20, 14)
        vbox.setSpacing(10)

        # 目标收益率输入行（默认记住上次使用的目标）
        in_row = QHBoxLayout()
        in_row.addWidget(QLabel("目标 IRR"))
        default_target = float(getattr(self, "_target_irr_default", 8.0))
        spin = self._spin(1, 60, default_target, 1, " %")
        in_row.addWidget(spin)
        in_row.addStretch(1)
        vbox.addLayout(in_row)

        # 结果展示区（三项：当前 IRR 差距 / 投资上限 / 电价下限）
        result = QLabel()
        result.setWordWrap(True)
        result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        result.setStyleSheet("font-size:13px;")
        vbox.addWidget(result)

        # 提示：默认不改参数
        hint = QLabel("提示：本窗口只做测算展示，不会自动修改你的参数。")
        hint.setStyleSheet("color:#94a3b8;font-size:11px;")
        hint.setWordWrap(True)
        vbox.addWidget(hint)

        # 现价（用于「应用该电价」的确认说明）
        state = {"min_price": None}

        def recompute(*_a):
            target = float(spin.value())
            self._target_irr_default = target   # 记住本次目标，下次打开沿用
            a = target_irr_analysis(p, target, peak_temp_c=self._local_temperature)
            cur_irr = None
            try:
                cur = compute_project(p, peak_temp_c=self._local_temperature)
                cur_irr = cur["irr_pct"]
            except Exception:
                cur_irr = None
            max_inv = a["max_investment"]
            min_pr = a["min_price"]
            state["min_price"] = min_pr

            if cur_irr is None:
                gap_txt = "当前方案 IRR 无法计算（收益可能为负或不收敛）"
            else:
                gap = cur_irr - target
                sign = "高于" if gap >= 0 else "低于"
                gap_txt = (f"当前 IRR {cur_irr:.2f}%，目标 {target:.1f}%；"
                           f"{sign}目标 {abs(gap):.2f} 个百分点")
            inv_txt = ("无法反算（当前净收益现值为负）" if max_inv is None
                       else f"{max_inv:,.0f} 元（{max_inv/10000:,.1f} 万元）")
            pr_txt = ("无法反算" if min_pr is None else f"{min_pr:.3f} 元/kWh")
            result.setText(
                f"① 与目标差距：{gap_txt}\n\n"
                f"② 达标所需最高总投资：{inv_txt}\n"
                f"   当前总投资 {a['current_investment']:,.0f} 元 "
                f"{'✅ 未超限' if a['invest_ok'] else '⚠️ 已超限'}\n\n"
                f"③ 达标所需最低上网电价：{pr_txt}\n"
                f"   当前电价 {a['current_price']:.3f} 元/kWh "
                f"{'✅ 已达线' if a['price_ok'] else '⚠️ 低于线'}")

        spin.valueChanged.connect(recompute)
        recompute()

        # 按钮行：应用电价（可选，先确认）/ 关闭
        btn_row = QHBoxLayout()
        btn_apply = QPushButton("应用该电价")
        btn_apply.setToolTip("把左侧上网电价改为达标所需最低电价（会先弹确认）")

        def apply_price():
            mp = state["min_price"]
            if mp is None:
                self._toast("当前无有效电价下限，无法应用", 3000)
                return
            ok = QMessageBox.question(
                dlg, "确认应用电价",
                f"将把上网电价由 {self.price.value():.3f} 元/kWh "
                f"改为 {mp:.3f} 元/kWh，是否继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ok != QMessageBox.Yes:
                return
            self.price.blockSignals(True)
            try:
                self.price.setValue(min(self.price.maximum(),
                                        max(self.price.minimum(), mp)))
            finally:
                self.price.blockSignals(False)
            self.on_calc()
            self._toast("已应用目标电价并重新计算", 3000)
            dlg.accept()

        btn_apply.clicked.connect(apply_price)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_apply)
        btn_row.addWidget(btn_close)
        vbox.addLayout(btn_row)

        dlg.exec()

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
        # 从「逐年明细表」标签页点功能按钮时，自动切回「图表视图」以显示图表
        if hasattr(self, "view_tabs"):
            self.view_tabs.setCurrentIndex(0)
        self._sync_chart_combo(3)   # 下拉同步到「健康度雷达」
        self.btn_back_overview.setVisible(True)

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
        self._show_result("\n".join(lines))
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
        # 弹窗标题栏同样跟随当前主题
        _set_dark_titlebar(dlg, self.dark_mode)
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
            f"减排 CO₂ {s.get('co2_ton', 0):,.1f} 吨\n"
            f"绿证收益 {s.get('cert_revenue', 0):,.0f} 元\n"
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
            f"首年减排 CO₂：{s.get('co2_ton', 0):,.1f} 吨\n"
            f"首年绿证收益：{s.get('cert_revenue', 0):,.0f} 元\n"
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

    def _ask_choose_two_projects(self):
        """弹出「选择两个方案」窗口，返回选中两个项目的 id 列表；取消返回 None。"""
        rows = list_projects(db_path=self.db_path)
        if len(rows) < 2:
            QMessageBox.information(
                self, "历史项目不足",
                f"方案对比需要至少 2 个历史项目，当前只有 {len(rows)} 个。\n"
                "请先保存几个方案后再对比。")
            return None

        dlg = QDialog(self)
        dlg.setWindowTitle("选择两个方案对比")
        dlg.setMinimumSize(440, 420)
        _set_dark_titlebar(dlg, self.dark_mode)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        tip = QLabel("单击方案即可选中/取消（最多两个，选第三个时会自动取消最早选的）")
        tip.setObjectName("cmpTip")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        lw = QListWidget()
        # 用 SingleSelection 关闭 Qt 自带的 Ctrl 多选，改为自行维护「点击顺序」：
        # 单击=切换选中；超过两个时自动取消最早选中的那个。
        lw.setSelectionMode(QAbstractItemView.SingleSelection)
        for row in rows:
            item = QListWidgetItem(f"[{row['id']}] {row['name']}  {row['created_at']}")
            item.setData(Qt.UserRole, row["id"])
            lw.addItem(item)
        lay.addWidget(lw, 1)

        # 已选项目按点击先后顺序存放（用于「先进先出」淘汰）
        selected_order: list[int] = []

        def _apply_marks():
            """根据 selected_order 刷新每行的选中态与标记文字。"""
            for i in range(lw.count()):
                it = lw.item(i)
                pid = it.data(Qt.UserRole)
                base = it.data(Qt.UserRole + 1) or it.text()
                it.setData(Qt.UserRole + 1, base)
                if pid in selected_order:
                    idx = selected_order.index(pid) + 1
                    it.setText(f"✔{idx}  " + str(base))
                else:
                    it.setText(str(base))
            n = len(selected_order)
            btn_ok.setEnabled(n == 2)

        def on_item_clicked(item):
            pid = item.data(Qt.UserRole)
            if pid in selected_order:
                selected_order.remove(pid)          # 再次点击 = 取消
            else:
                selected_order.append(pid)           # 追加到末尾
                if len(selected_order) > 2:
                    selected_order.pop(0)            # 超两个：淘汰最早选的
            _apply_marks()
            # SingleSelection 下点到的行会被 Qt 选中；这里清掉高亮，统一用 ✔ 标记表达
            lw.clearSelection()

        lw.itemClicked.connect(on_item_clicked)

        # 默认预选历史列表当前已选中的方案（若正好两项），减少重复操作
        try:
            pre_ids = [it.data(Qt.UserRole) for it in self.hist_list.selectedItems()]
            for pid in pre_ids[:2]:
                if pid is not None and pid not in selected_order:
                    selected_order.append(pid)
        except Exception:
            pass

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_ok = QPushButton("开始对比")
        btn_cancel = QPushButton("取消")
        btn_ok.setEnabled(False)

        btn_ok.clicked.connect(dlg.accept)
        btn_cancel.clicked.connect(dlg.reject)
        btn_row.addWidget(btn_ok)
        btn_row.addWidget(btn_cancel)
        lay.addLayout(btn_row)

        _apply_marks()   # 依据预选结果刷新标记与按钮状态

        if dlg.exec() != QDialog.Accepted:
            return None
        # 按点击顺序返回（保持用户在窗口里选择的先后）
        return list(selected_order)

    def on_compare_selected(self):
        """对比两个方案：右侧画累计现金流对比图并给出差值。

        交互简化：不再要求先在历史列表里 Ctrl 多选——直接弹出「选择两个方案」
        窗口勾选即可（若历史列表已选了两项则默认预选，方便直接回车确认）。
        """
        chosen_pids = self._ask_choose_two_projects()
        if not chosen_pids:
            return
        picked = [(pid, None) for pid in chosen_pids]
        data = []
        for pid, _nm in picked:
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
        if hasattr(self, "view_tabs"):
            self.view_tabs.setCurrentIndex(0)   # 切回「图表视图」显示对比图
        self._sync_chart_combo(2)   # 下拉同步到「方案对比」
        self.btn_back_overview.setVisible(True)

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
        self._show_result("\n".join(lines))
        self._toast("已生成方案对比图", 4000)

    def on_sensitivity(self):
        """电价敏感度分析：电价 -20%~+20%（步长 5%，共 9 点），算各点 IRR。"""
        try:
            p = self.collect()
            errors = self._inline_validate(show=True)
            if errors:
                self._show_result(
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
            if hasattr(self, "view_tabs"):
                self.view_tabs.setCurrentIndex(0)   # 切回「图表视图」显示敏感度图
            self._sync_chart_combo(1)   # 下拉同步到「敏感度分析」
            self.btn_back_overview.setVisible(True)

            # 结果区给出数值摘要
            lines = [f"电价敏感度分析（基准电价 {base_price:.3f} 元/kWh）"]
            for pct, irr_pct in zip(price_pcts, irr_pcts):
                tag = "（基准）" if pct == 0 else ""
                irr_txt = "无法计算" if irr_pct is None else f"{irr_pct:.2f}%"
                lines.append(f"电价 {pct:+d}%{tag}：IRR {irr_txt}")
            self._show_result("\n".join(lines))
            self._toast("已生成电价敏感度分析图", 4000)
        except Exception as e:
            self._show_result(f"敏感度分析失败：{e}")
            self._warn("输入错误",
                                "请输入合法的数字，并检查参数是否合理。")

    def _show_result(self, text: str):
        """在「分析结果」边栏显示指定文字并使其可见（敏感度/对比/健康度等按需显示）。"""
        self.result.setPlainText(text)
        self.result.setVisible(True)

    def on_back_overview(self):
        """从敏感度图返回概览双图。"""
        self.chart_stack.setCurrentWidget(self.canvas)
        if hasattr(self, "view_tabs"):
            self.view_tabs.setCurrentIndex(0)   # 保证回到「图表视图」
        self.btn_back_overview.setVisible(False)
        self.result.setVisible(False)           # 概览由摘要卡片呈现，隐藏文字框
        # 下拉回到「概览双图」，保持入口与显示一致
        if hasattr(self, "chart_view_combo"):
            self.chart_view_combo.blockSignals(True)
            self.chart_view_combo.setCurrentIndex(0)
            self.chart_view_combo.blockSignals(False)

    def _sync_chart_combo(self, kind: int):
        """把图表视图下拉同步到某个子视图（kind 与 chart_stack 索引一致），不触发回调。"""
        if not hasattr(self, "chart_view_combo"):
            return
        self.chart_view_combo.blockSignals(True)
        try:
            idx = self.chart_view_combo.findData(kind)
            if idx >= 0:
                self.chart_view_combo.setCurrentIndex(idx)
        finally:
            self.chart_view_combo.blockSignals(False)

    def _on_chart_view_selected(self, idx: int):
        """图表视图下拉选择：按选中项绘制对应图表（概览/敏感度/对比/雷达）。

        - 概览：切回概览双图，隐藏结果边栏
        - 敏感度：调用 on_sensitivity() 计算并绘制，结果显示在右侧边栏
        - 方案对比：需先选两个历史方案（on_compare_selected 自带选择提示）
        - 健康度：调用 on_show_radar() 绘制，结果显示在右侧边栏
        """
        kind = self.chart_view_combo.itemData(idx)
        if kind == 0:
            self.chart_stack.setCurrentWidget(self.canvas)
            self.result.setVisible(False)
        elif kind == 1:
            self.on_sensitivity()
        elif kind == 2:
            self.on_compare_selected()
        elif kind == 3:
            self.on_show_radar()
        # 若对应视图未能真正切换（如方案对比未选够两个方案、或参数非法），
        # 把下拉复位到图表堆叠当前实际显示的视图，避免"下拉名不符实"。
        cur = self.chart_stack.currentWidget()
        actual = {id(self.canvas): 0, id(self.sens_canvas): 1,
                  id(self.cmp_canvas): 2, id(self.radar_canvas): 3}.get(id(cur))
        if actual is not None and actual != kind:
            self._sync_chart_combo(actual)

    def _switch_view_tab(self, index: int):
        """切换右侧视图标签页：0=图表视图，1=逐年明细表（供菜单调用）。"""
        if not hasattr(self, "view_tabs"):
            return
        # 切到「图表视图」时顺带回到概览双图，避免停留在敏感度/雷达子视图
        if index == 0:
            self.chart_stack.setCurrentWidget(self.canvas)
            self.btn_back_overview.setVisible(False)
            self.result.setVisible(False)
        self.view_tabs.setCurrentIndex(index)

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

    def _on_weather_ok(self, city, lat, lon, rad_kwh, sun_hours, dates,
                       avg_tmax, hourly_profile=None):
        """子线程成功回调（主线程）：回填经纬度、辐照等效小时、温度、省-市参考电价。"""
        province = self.province_combo.currentText()
        sel_city = self.city_combo.currentText()
        self._fetched_weather = {
            "city": city, "lat": lat, "lon": lon,
            "radiation_kwh": rad_kwh, "sun_hours": sun_hours, "dates": dates,
            "avg_tmax": avg_tmax,
        }
        # 逐时气象档案：直接交给光储页驱动季节性/逐时模拟
        self._hourly_weather = hourly_profile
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
        # 辐照合理性区间：日均 1–9 kWh/m² 属正常（约 365–3285 h/年）；越界提示数据可能异常
        if not (1.0 <= avg_daily <= 9.0):
            self._toast(
                f"⚠ 日均辐照 {avg_daily:.2f} kWh/m² 超出常见范围(1–9)，"
                f"气象数据可能异常，请核对", 8000)

        # 回填到 self.hours（夹到控件合法区间），屏蔽信号不触发计算
        lo, hi = self.hours.minimum(), self.hours.maximum()
        target = max(lo, min(hi, round(annual_hours)))
        self.hours.blockSignals(True)
        try:
            self.hours.setValue(target)
        finally:
            self.hours.blockSignals(False)

        # ---- 3) 电价回填：按“省-市”取参考电价（若已锁定电价则跳过，不覆盖）----
        price = get_price(province, sel_city)
        # 待核省份（如陕西多来源、西藏无基准价）给醒目提示，避免被当成权威值
        from prices import province_meta as _pmeta
        _meta = _pmeta(province) or {}
        _review_hint = ""
        if _meta.get("needs_review"):
            _review_hint = f"（⚠ 该省电价待核：{_meta.get('note') or '数据来源待确认'}）"
        price_locked = (getattr(self, "chk_lock_price", None)
                        and self.chk_lock_price.isChecked())
        if price is not None and price_locked:
            status = (f"✅ 已成功获取 {sel_city} 气象数据（日照/温度 {avg_tmax:.1f}℃）；"
                      f"已锁定电价（{self.price.value():.2f} 元/kWh），未用参考价覆盖{_review_hint}")
        elif price is not None:
            self.price.blockSignals(True)
            try:
                self.price.setValue(price)
            finally:
                self.price.blockSignals(False)
            status = (f"✅ 已成功获取 {sel_city} 气象数据（日照/温度 {avg_tmax:.1f}℃）"
                      f"及 {province} 上网基准价 {price:.4f} 元/kWh{_review_hint}")
        else:
            status = (f"✅ 已成功获取 {sel_city} 气象数据（日照/温度 {avg_tmax:.1f}℃）；"
                      f"未匹配到参考电价，请手动输入{_review_hint}")

        # 逐时气象已就绪：标记状态并立即按真实季节曲线重算一次
        if hourly_profile:
            n_months = len((hourly_profile or {}).get("months") or [])
            status += f"　·　已同步 {n_months} 个月典型日逐时数据到光储模拟"
            # 护栏：气象未覆盖满 12 个月时，光储年化会只按已有月份加权（year_days<365），
            # 结果不可信，必须显式提示，避免把「部分月份」误当「全年」。
            if n_months < 12:
                status += ("　⚠ 仅覆盖 %d 个月，光储年化结果仅供参考"
                           "（建议改用整年历史气象）" % n_months)
            try:
                if getattr(self, "ls_panel", None) is not None:
                    self.ls_panel.set_hourly_weather(hourly_profile)
                    self.ls_panel.run()
            except Exception:
                pass
        self._toast(status, 8000)
        try:
            applog.get_logger().info(
                "联网取数成功 city=%s lat=%.4f lon=%.4f tmax=%.1f months=%d",
                city, lat, lon, avg_tmax,
                len(((hourly_profile or {}).get("months") or [])))
        except Exception:
            pass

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
        project_menu.addSeparator()
        manage_preset_action = project_menu.addAction("管理预设…")
        manage_preset_action.triggered.connect(self.on_manage_presets)

        # 数据菜单：在线辐照数据 / 历史项目（原左侧两个分组，收进菜单弹窗，左侧更清爽）
        data_menu = menubar.addMenu("数据")
        act_weather = data_menu.addAction("在线辐照数据…")
        act_weather.triggered.connect(self.on_open_weather_dialog)
        act_history = data_menu.addAction("历史项目…")
        act_history.triggered.connect(self.on_open_history_dialog)
        data_menu.addSeparator()
        act_backup = data_menu.addAction("备份数据")
        act_backup.triggered.connect(self.on_backup)
        act_restore = data_menu.addAction("恢复数据")
        act_restore.triggered.connect(self.on_restore)

        # 「反算」作为菜单栏上的直接动作：点击即弹出目标 IRR 反算窗口，
        # 无需展开下拉再选一项（原「分析」菜单已并入图表视图下拉/标签页）。
        act_target_irr = QAction("反算", self)
        act_target_irr.setToolTip("输入目标 IRR，反算达标所需的最高总投资与最低上网电价")
        act_target_irr.triggered.connect(lambda: self.on_target_irr_dialog())
        menubar.addAction(act_target_irr)

        # 分享菜单：复制摘要 / 二维码
        share_menu = menubar.addMenu("分享")
        act_copy_summary = share_menu.addAction("复制测算摘要")
        act_copy_summary.triggered.connect(self.on_copy_summary)
        act_qrcode = share_menu.addAction("生成二维码…")
        act_qrcode.triggered.connect(self.on_show_qrcode)

        # 说明：右侧四个标签页本身就是切换入口，演示模式也有按钮（F11），
        # 故不再单独设「查看」菜单，减少冗余。
        # F11 用窗口级 QAction 绑定：演示模式下菜单栏会被隐藏，快捷键仍需可用。
        self.present_shortcut_action = QAction(self)
        self.present_shortcut_action.setShortcut("F11")
        self.present_shortcut_action.setShortcutContext(Qt.WindowShortcut)
        self.present_shortcut_action.triggered.connect(self.on_toggle_presentation)
        self.addAction(self.present_shortcut_action)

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
        """关于窗口：版本、署名与 GitHub 仓库链接（链接可点击打开浏览器）。"""
        repo_url = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"
        dlg = QDialog(self)
        dlg.setWindowTitle("关于")
        dlg.setMinimumWidth(420)
        _set_dark_titlebar(dlg, self.dark_mode)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        title = QLabel(f"光伏项目收益测算器 {APP_VERSION_DISPLAY}")
        f = title.font(); f.setPointSize(f.pointSize() + 3); f.setBold(True)
        title.setFont(f)
        lay.addWidget(title)

        sub = QLabel("面向售前/销售的前期快速估算工具\n"
                     "用于机会筛选与客户沟通，不构成设计或融资依据\n"
                     "基于 PySide6 + Matplotlib 构建")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        author = QLabel("作者：fangyuan7577")
        lay.addWidget(author)

        # 可点击的 GitHub 仓库链接
        link = QLabel(f'GitHub 仓库：<a href="{repo_url}">{repo_url}</a>')
        link.setOpenExternalLinks(True)          # 点击直接用系统浏览器打开
        link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(link)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        row.addWidget(btn_close)
        lay.addLayout(row)

        dlg.exec()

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

    def _invest_value_yen(self) -> float:
        """读取总投资并统一换算为「元」：输入框显示单位可能为「万元」。"""
        raw = self.investment.value()
        if getattr(self, "_invest_unit", "元") == "万元":
            return raw * 10000.0
        return raw

    def collect(self) -> dict:
        return {
            "name": self.name.text(),
            "capacity": self.capacity.value(),
            "hours": self.hours.value(),
            "pr": self.pr.value(),
            "d1": self.d1.value(),
            "d2": self.d2.value(),
            "price": self.price.value(),
            "investment": self._invest_value_yen(),
            "opex": self.opex.value(),
            "years": int(self.years.value()),
            # 联网取到的当地日均最高温（供 compute_project 温度折损）。
            # 未联网/未取数时为 None，calculate 阶段不做温度折损（与旧行为一致）。
            # 纳入 collect 使报告导出、蒙特卡洛、批量等入口温度口径自动一致。
            "peak_temp_c": getattr(self, "_local_temperature", None),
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
                    "invest_unit": getattr(self, "_invest_unit", "元"),
                    "lock_price": self.chk_lock_price.isChecked(),
                    "lock_investment": self.chk_lock_investment.isChecked(),
                    "green_cert": self.chk_green_cert.isChecked(),
                    "cert_price": self.cert_price.value(),
                    "target_irr": getattr(self, "_target_irr_default", 8.0),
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
            # 先恢复投资显示单位（草稿里的 investment 以「元」存储，回填时按单位换算）
            unit = data.get("invest_unit", "元")
            if unit == "万元":
                self._invest_unit = "万元"
                self.invest_unit_combo.blockSignals(True)
                self.invest_unit_combo.setCurrentText("万元")
                self.invest_unit_combo.blockSignals(False)
                self.investment.setRange(0.0001, 50000)
                self.investment.setDecimals(3)
                self.investment.setSuffix(" 万元")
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
                    spin.setValue(self._to_display_investment(key, val))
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
            # 参数锁定的勾选状态也恢复，并同步只读状态
            if "lock_price" in data:
                self.chk_lock_price.blockSignals(True)
                self.chk_lock_price.setChecked(bool(data["lock_price"]))
                self.chk_lock_price.blockSignals(False)
                self.price.setReadOnly(self.chk_lock_price.isChecked())
            if "lock_investment" in data:
                self.chk_lock_investment.blockSignals(True)
                self.chk_lock_investment.setChecked(bool(data["lock_investment"]))
                self.chk_lock_investment.blockSignals(False)
                self.investment.setReadOnly(self.chk_lock_investment.isChecked())
            if "auto_link" in data:
                self.chk_auto_link.blockSignals(True)
                self.chk_auto_link.setChecked(bool(data["auto_link"]))
                self.chk_auto_link.blockSignals(False)
                self.unit_price.setEnabled(self.chk_auto_link.isChecked())
                self.opex_unit.setEnabled(self.chk_auto_link.isChecked())
            # 绿证开关 / 单价 / 目标收益率
            if "cert_price" in data:
                try:
                    self.cert_price.blockSignals(True)
                    self.cert_price.setValue(float(data["cert_price"]))
                except (TypeError, ValueError):
                    pass
                finally:
                    self.cert_price.blockSignals(False)
            if "green_cert" in data:
                self.chk_green_cert.blockSignals(True)
                self.chk_green_cert.setChecked(bool(data["green_cert"]))
                self.chk_green_cert.blockSignals(False)
                self.cert_price.setEnabled(self.chk_green_cert.isChecked())
            if "target_irr" in data:
                try:
                    self._target_irr_default = float(data["target_irr"])
                except (TypeError, ValueError):
                    pass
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
        """对比按钮始终可用（点击后弹窗选择两个方案），仅按已选数量更新提示文案。"""
        n = len(self.hist_list.selectedItems())
        self.btn_compare.setEnabled(True)
        if n == 2:
            self.btn_compare.setText("图表对比（已选 2 个，点击对比）")
        else:
            self.btn_compare.setText("图表对比（点击选择两个方案）")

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
        act_compare = menu.addAction("图表对比（选择两个方案…）")
        act_compare.setEnabled(True)   # 点击后弹窗选择，无需预先多选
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
        # 恢复默认时一并解除锁定、把投资单位切回「元」，避免锁定挡住默认值回填
        self.chk_lock_price.setChecked(False)
        self.chk_lock_investment.setChecked(False)
        self._reset_invest_unit()
        self.apply(dict(name="示例项目", capacity=50, hours=1200, pr=0.80,
                        d1=2, d2=0.55, price=0.5, investment=100000,
                        opex=2000, years=25))
        self._toast("已恢复默认参数", 3000)

    def _reset_invest_unit(self):
        """把投资显示单位切回「元」（用于恢复默认 / 清空后的状态归一）。"""
        if getattr(self, "_invest_unit", "元") == "万元":
            self.invest_unit_combo.blockSignals(True)
            self.invest_unit_combo.setCurrentText("元")
            self.invest_unit_combo.blockSignals(False)
            self._invest_unit = "元"
            self.investment.setRange(1, 5e8)
            self.investment.setDecimals(0)
            self.investment.setSuffix(" 元")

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
        # 同时解除锁定并把投资单位切回「元」，保证「清空」回到干净初始态。
        self.chk_lock_price.setChecked(False)
        self.chk_lock_investment.setChecked(False)
        self._reset_invest_unit()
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
        self.result.setVisible(False)   # 清空后隐藏文字框，由摘要卡片" — " 呈现空态
        self._reset_summary_metrics()
        self._show_chart_placeholder()
        self.canvas.draw()
        self._last_chart_data = None  # 清掉缓存，避免切主题时重绘旧数据
        # 逐年明细表也清空，避免残留上次的表格数据
        self.detail_table.setRowCount(0)
        self.detail_hint.setText("")
        # 敏感度视图一并复位到概览
        self.sens_ax.clear()
        self.sens_canvas.draw()
        self._last_sens_data = None
        self.chart_stack.setCurrentWidget(self.canvas)
        self.btn_back_overview.setVisible(False)
        self._toast("已清空参数与图表", 3000)

    # ---------------- 本地预设库（presets.json） ----------------
    def _presets_path(self) -> Path:
        """预设文件路径：打包后与 projects.db / draft.json 同目录，开发环境在源码目录。"""
        return Path(self.db_path).parent / "presets.json"

    def _load_presets(self) -> list:
        """从磁盘读取预设列表（不存在会自动创建，损坏则回退默认，不抛异常）。"""
        try:
            return preset_store.load(self._presets_path())
        except Exception:
            return preset_store.defaults()

    def _save_presets(self, presets: list) -> bool:
        """把预设写回磁盘；成功返回 True，失败提示并返回 False（不抛异常）。"""
        try:
            preset_store.save(self._presets_path(), presets)
            return True
        except Exception as e:
            self._warn("保存预设失败", f"无法写入 {self._presets_path()}：\n{e}")
            return False

    def _reload_presets(self, select_name=None):
        """重新从磁盘加载预设并刷新下拉框，尽量保持/恢复选中项。"""
        if not hasattr(self, "preset_combo"):
            return
        keep = select_name or self.preset_combo.currentText()
        presets = self._load_presets()
        self.preset_combo.blockSignals(True)
        try:
            self.preset_combo.clear()
            self.preset_combo.addItems([p["name"] for p in presets])
            if keep:
                idx = self.preset_combo.findText(keep)
                if idx >= 0:
                    self.preset_combo.setCurrentIndex(idx)
        finally:
            self.preset_combo.blockSignals(False)

    def on_apply_preset(self):
        """按当前选中的预设名，从 presets.json 读取参数并填入输入框。"""
        name = self.preset_combo.currentText()
        if not name:
            self._toast("预设库为空，请先点「管理预设」新增", 4000)
            return
        preset = preset_store.find(self._load_presets(), name)
        if preset is None:
            self._warn("预设不存在", f"未找到预设「{name}」，可能已被删除。")
            self._reload_presets()
            return
        # 复用现有回填逻辑：_fill_form_from_params 内部已屏蔽信号，回填后统一算一次
        self._fill_form_from_params(preset["params"])
        # 储能配置/模拟参数也一并回填，避免每次重试都要重填一遍
        try:
            if getattr(self, "ls_panel", None) is not None:
                self.ls_panel.apply_storage(preset.get("storage") or {})
        except Exception:
            pass
        self.on_calc()
        self._toast(f"已应用预设「{name}」并完成计算（含储能配置）", 4000)

    def on_apply_region(self):
        """按所选省份套用地区模板：回填参考电价与资源区推荐等效满发小时（可再微调）。"""
        province = self.region_combo.currentText()
        info = preset_store.province_profile(province)
        if info is None:
            self._toast("请先选择一个省份", 3000)
            return
        # 回填等效满发小时（夹到控件合法区间）
        lo, hi = self.hours.minimum(), self.hours.maximum()
        hours_val = max(lo, min(hi, int(info["hours"])))
        # 回填电价（若锁定电价则跳过，尊重用户的锁定）
        price_locked = (getattr(self, "chk_lock_price", None)
                        and self.chk_lock_price.isChecked())
        self.hours.blockSignals(True)
        try:
            self.hours.setValue(hours_val)
        finally:
            self.hours.blockSignals(False)
        msg = f"已套用「{province}」：等效小时 {hours_val}h（{info['zone_name']}）"
        if info.get("price") is not None:
            if price_locked:
                msg += f"；电价已锁定未覆盖（{self.price.value():.2f} 元/kWh）"
            else:
                self.price.blockSignals(True)
                try:
                    self.price.setValue(float(info["price"]))
                finally:
                    self.price.blockSignals(False)
                msg += f"；参考电价 {info['price']:.2f} 元/kWh"
        else:
            msg += "；未匹配到参考电价，请手动填写"
        self.on_calc()
        self._toast(msg, 6000)

    def on_manage_presets(self):
        """打开「管理预设」弹窗。"""
        dlg = PresetManagerDialog(self)
        dlg.exec()
        # 关闭后刷新主界面下拉框，并尽量保持原选中项（预设可能被改名/删除）
        self._reload_presets()

    def on_open_weather_dialog(self):
        """「数据 → 在线辐照数据…」：把原有在线辐照分组放进弹窗使用。

        weather_group 此前从左侧面板移除并隐藏挂到主窗口；这里把它临时装入
        弹窗，关闭后归还主窗口。这样控件对象与信号连接保持不变，逻辑零重复。
        """
        dlg = QDialog(self)
        dlg.setWindowTitle("在线辐照数据")
        dlg.setMinimumWidth(420)
        _set_dark_titlebar(dlg, self.dark_mode)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        group = self.weather_group
        original_parent = group.parent()
        lay.addWidget(group)
        group.show()

        tip = QLabel("选择省/市后点「获取当地数据」，自动填入等效满发小时与参考电价。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#94a3b8;font-size:11px;")
        lay.addWidget(tip)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        row.addWidget(btn_close)
        lay.addLayout(row)

        dlg.exec()
        # 归还分组：放回主窗口并隐藏，供下次再次打开
        lay.removeWidget(group)
        group.setParent(original_parent or self)
        group.hide()

    def on_open_history_dialog(self):
        """「数据 → 历史项目…」：把原有历史项目分组放进弹窗使用。

        打开时刷新一次列表；点击条目即加载并计算（原有行为不变），
        关闭弹窗后归还分组给主窗口并隐藏。
        """
        dlg = QDialog(self)
        dlg.setWindowTitle("历史项目")
        dlg.setMinimumSize(460, 520)
        _set_dark_titlebar(dlg, self.dark_mode)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        group = self.hist_group
        original_parent = group.parent()
        lay.addWidget(group)
        group.show()

        self.refresh_project_list()   # 打开时刷新，确保列表最新

        row = QHBoxLayout()
        row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        row.addWidget(btn_close)
        lay.addLayout(row)

        dlg.exec()
        lay.removeWidget(group)
        group.setParent(original_parent or self)
        group.hide()

    def on_montecarlo(self):
        """切到「风险模拟」标签页（自动按当前参数跑一次，无需另开弹窗）。"""
        try:
            errors = self._inline_validate(show=True)
            if errors:
                self._warn("参数有误",
                           "请先修正左侧红字提示的参数，再做风险模拟。")
                return
        except Exception:
            pass
        if hasattr(self, "view_tabs"):
            self.view_tabs.setCurrentIndex(2)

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
                self.result.setVisible(True)
                self._toast("参数有误，已就地标红", 3000)
                return

            # 统一走 calculator.compute_project（与报告导出、批量测算同一套逻辑）
            r = compute_project(p, peak_temp_c=self._local_temperature)
            gens, nets, cum = r["gens"], r["nets"], r["cum"]
            payback, irr = r["payback"], r["irr"]
            years_axis = list(range(1, p["years"] + 1))

            # 主计算的核心结论已由上方摘要卡片呈现；这里仍写入结果框（便于
            # 复制/无头测试读取），但默认隐藏，把纵向空间让给下方图表。
            lines = [
                f"项目：{p['name']}",
                f"首年发电量：{r['first_gen']:,.0f} kWh",
                f"{p['years']} 年总发电量：{r['total_gen']:,.0f} kWh",
                f"首年净收益：{r['first_net']:,.0f} 元",
                "静态回收期：无法回收" if payback is None else f"静态回收期：{payback:.2f} 年",
                "IRR：无法计算" if irr is None else f"IRR：{irr * 100:.2f}%",
                ("NPV：—" if r.get("npv") is None
                 else f"NPV：{r['npv']:,.0f} 元"),
                ("动态回收期：无法回收" if r.get("dynamic_payback") is None
                 else f"动态回收期：{r['dynamic_payback']:.2f} 年"),
                ("LCOE：—" if r.get("lcoe") is None
                 else f"LCOE：{r['lcoe']:.4f} 元/kWh"),
                f"末年累计现金流：{r['final_cum']:,.0f} 元",
            ]
            self.result.setPlainText("\n".join(lines))
            self.result.setVisible(False)

            # 更新摘要卡片（突出核心指标）
            self.metric_irr.setText("—" if irr is None else f"{irr * 100:.2f}%")
            self.metric_payback.setText("无法回收" if payback is None else f"{payback:.2f} 年")
            self.metric_gen.setText(f"{r['first_gen']:,.0f} kWh")
            self.metric_net.setText(f"{r['first_net']:,.0f} 元")
            # 环保/绿证：首年减排 CO₂（客观量）与绿证收益（受开关 & 单价影响）
            env = environmental_benefit(r["first_gen"])
            cert = green_cert_summary(
                r["first_gen"], self.cert_price.value(),
                self.chk_green_cert.isChecked())
            self.metric_co2.setText(f"{env['co2_ton']:,.1f} 吨")
            self.metric_cert.setText(f"{cert['revenue']:,.0f} 元")
            # 次要指标：NPV / 动态回收期 / LCOE（折现率随 params 的 discount_rate）
            rate_pct = f"{(r.get('discount_rate') or 0) * 100:.1f}%"
            npv_txt = (f"{r['npv']:,.0f} 元" if r.get("npv") is not None else "—")
            dpb = r.get("dynamic_payback")
            dpb_txt = f"{dpb:.2f} 年" if dpb is not None else "无法回收"
            lcoe_txt = (f"{r['lcoe']:.4f} 元/kWh"
                        if r.get("lcoe") is not None else "—")
            self.lbl_extra_metrics.setText(
                f"NPV（折现 {rate_pct}）：{npv_txt}　·　"
                f"动态回收期：{dpb_txt}　·　LCOE：{lcoe_txt}")
            self._update_irr_badge(r["irr_pct"])
            # 缓存本次结果摘要，供“复制摘要”与二维码使用
            self._last_summary = {
                "name": p["name"], "first_gen": r["first_gen"],
                "total_gen": r["total_gen"], "first_net": r["first_net"],
                "payback": payback, "irr_pct": r["irr_pct"],
                "years": p["years"], "capacity": p["capacity"],
                "total_net": r["total_net"],
                "co2_ton": env["co2_ton"], "cert_revenue": cert["revenue"],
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
            # 同步刷新「逐年明细表」，保证表格与图表、摘要来自同一次计算
            self._refresh_detail_table(p, r)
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


class PresetManagerDialog(QDialog):
    """本地预设库管理弹窗：新增 / 覆盖 / 重命名 / 删除 / 恢复默认。

    所有操作即时写回 presets.json；关闭时主界面会刷新下拉框。
    参数只保存「装机容量…测算年限」九项（不含项目名称）。
    """

    def __init__(self, owner: "MainWindow"):
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("管理预设")
        self.setMinimumWidth(460)
        _set_dark_titlebar(self, getattr(owner, "dark_mode", False))

        self.presets: list[dict] = owner._load_presets()

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        tip = QLabel("预设在本地 presets.json 中维护；保存的参数不含项目名称。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#94a3b8;font-size:11px;")
        root.addWidget(tip)

        # 预设名称列表
        self.list = QListWidget()
        self.list.setMinimumHeight(200)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.itemDoubleClicked.connect(lambda *_: self._rename())
        root.addWidget(self.list, 1)

        # 按钮区（一行主操作 + 一行维护操作，避免过宽）
        row1 = QHBoxLayout()
        self.btn_save_new = QPushButton("保存当前为新预设")
        self.btn_save_new.clicked.connect(self._save_new)
        self.btn_overwrite = QPushButton("用当前参数覆盖")
        self.btn_overwrite.clicked.connect(self._overwrite)
        row1.addWidget(self.btn_save_new)
        row1.addWidget(self.btn_overwrite)
        root.addLayout(row1)

        row2 = QHBoxLayout()
        self.btn_rename = QPushButton("重命名")
        self.btn_rename.clicked.connect(self._rename)
        self.btn_delete = QPushButton("删除")
        self.btn_delete.clicked.connect(self._delete)
        self.btn_restore = QPushButton("恢复默认预设")
        self.btn_restore.clicked.connect(self._restore_defaults)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.accept)
        row2.addWidget(self.btn_rename)
        row2.addWidget(self.btn_delete)
        row2.addWidget(self.btn_restore)
        row2.addStretch(1)
        row2.addWidget(self.btn_close)
        root.addLayout(row2)

        self._refresh_list()

    # ---- 内部工具 ----
    def _refresh_list(self, select_name: str | None = None):
        keep = select_name or self._current_name()
        self.list.blockSignals(True)
        self.list.clear()
        for p in self.presets:
            self.list.addItem(p["name"])
        self.list.blockSignals(False)
        if keep:
            items = self.list.findItems(keep, Qt.MatchExactly)
            if items:
                self.list.setCurrentItem(items[0])
        if self.list.currentRow() < 0 and self.list.count() > 0:
            self.list.setCurrentRow(0)

    def _current_name(self) -> str | None:
        it = self.list.currentItem()
        return it.text() if it else None

    def _persist(self) -> bool:
        """写回磁盘；成功返回 True。失败时 owner._save_presets 已提示。"""
        return self.owner._save_presets(self.presets)

    def _current_params(self) -> dict:
        """取主界面当前参数中「预设允许保存的九项」并做安全归一化（不含 name）。"""
        cur = self.owner.collect()   # 已把投资统一换算成「元」
        raw = {k: cur[k] for k in preset_store.PRESET_KEYS if k in cur}
        return preset_store.sanitize_params(raw)

    def _current_storage(self) -> dict:
        """取光储页当前储能配置与模拟参数（随预设一起保存，避免每次重填）。"""
        try:
            if getattr(self.owner, "ls_panel", None) is not None:
                return preset_store.sanitize_storage(
                    self.owner.ls_panel.collect_storage())
        except Exception:
            pass
        return preset_store.sanitize_storage({})

    # ---- 操作 a) 保存当前为新预设 ----
    def _save_new(self):
        name, ok = QInputDialog.getText(self, "保存为新预设", "预设名称：")
        if not ok:
            return
        name = (name or "").strip()
        if not name:
            self._warn("名称不能为空", "请输入一个非空的预设名称。")
            return
        exists = any(p["name"] == name for p in self.presets)
        if exists:
            ans = QMessageBox.question(
                self, "预设已存在",
                f"已存在名为「{name}」的预设，是否覆盖？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            for p in self.presets:
                if p["name"] == name:
                    p["params"] = self._current_params()
                    p["storage"] = self._current_storage()
                    break
        else:
            self.presets.append(
                {"name": name, "params": self._current_params(),
                 "storage": self._current_storage()})
        if self._persist():
            self._refresh_list(name)
            self._toast(f"已保存预设「{name}」")

    # ---- 操作 b) 用当前参数覆盖选中预设 ----
    def _overwrite(self):
        name = self._current_name()
        if not name:
            self._warn("未选择预设", "请先在列表中选择一个预设。")
            return
        ans = QMessageBox.question(
            self, "确认覆盖",
            f"用当前界面参数覆盖预设「{name}」？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        for p in self.presets:
            if p["name"] == name:
                p["params"] = self._current_params()
                p["storage"] = self._current_storage()
                break
        if self._persist():
            self._refresh_list(name)
            self._toast(f"已用当前参数覆盖「{name}」")

    # ---- 操作 c) 重命名选中预设 ----
    def _rename(self):
        name = self._current_name()
        if not name:
            self._warn("未选择预设", "请先在列表中选择一个预设。")
            return
        new_name, ok = QInputDialog.getText(
            self, "重命名预设", "新的预设名称：", QLineEdit.Normal, name)
        if not ok:
            return
        new_name = (new_name or "").strip()
        if not new_name:
            self._warn("名称不能为空", "预设名称不能为空。")
            return
        if new_name == name:
            return
        if any(p["name"] == new_name for p in self.presets):
            self._warn("名称重复", f"已存在名为「{new_name}」的预设，请换一个名称。")
            return
        for p in self.presets:
            if p["name"] == name:
                p["name"] = new_name
                break
        if self._persist():
            self._refresh_list(new_name)
            self._toast(f"已将「{name}」重命名为「{new_name}」")

    # ---- 操作 d) 删除选中预设 ----
    def _delete(self):
        name = self._current_name()
        if not name:
            self._warn("未选择预设", "请先在列表中选择一个预设。")
            return
        ans = QMessageBox.question(
            self, "确认删除",
            f"确定删除预设「{name}」吗？此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        self.presets = [p for p in self.presets if p["name"] != name]
        if self._persist():
            self._refresh_list()
            self._toast(f"已删除预设「{name}」")

    # ---- 操作 e) 恢复默认预设 ----
    def _restore_defaults(self):
        ans = QMessageBox.question(
            self, "恢复默认预设",
            "将重新写入两个内置默认预设（户用光伏典型场景 / 工商业典型场景），"
            "当前自定义预设会被清空，是否继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        self.presets = preset_store.defaults()
        if self._persist():
            self._refresh_list(self.presets[0]["name"] if self.presets else None)
            self._toast("已恢复默认预设")

    def _toast(self, msg: str):
        try:
            self.owner._toast(msg, 2500)
        except Exception:
            pass

    def _warn(self, title: str, text: str):
        QMessageBox.warning(self, title, text)


class MonteCarloWorker(QThread):
    """后台线程：执行蒙特卡洛模拟，避免 500+ 次计算卡住 UI。

    复用 montecarlo.run_simulation（其内部调用 calculator.compute_project），
    通过信号回传进度与最终统计结果。
    """
    progress = Signal(int, int)     # done, total
    finished_ok = Signal(dict)      # 统计结果
    failed = Signal(str)

    def __init__(self, params, price_pct, hours_pct, invest_pct, opex_pct,
                 n, threshold, dist, seed=None, parent=None,
                 scenario_overrides=None, corr_irradiance_temp=0.0):
        super().__init__(parent)
        self.params = params
        self.price_pct = price_pct
        self.hours_pct = hours_pct
        self.invest_pct = invest_pct
        self.opex_pct = opex_pct
        self.n = n
        self.threshold = threshold
        self.dist = dist
        self.seed = seed
        self.scenario_overrides = dict(scenario_overrides or {})
        self.corr_irradiance_temp = max(0.0, min(1.0,
                                                float(corr_irradiance_temp)))
        self._cancel = False

    def cancel(self):
        """请求取消：run_simulation 会在下一轮检查并提前结束。"""
        self._cancel = True

    def run(self):
        try:
            base = dict(self.params)
            if self.scenario_overrides:
                base.update(self.scenario_overrides)
            res = montecarlo.run_simulation(
                base, self.price_pct, self.hours_pct, self.invest_pct,
                self.opex_pct, self.n, self.threshold, self.dist,
                seed=self.seed,
                progress_cb=lambda done, total: self.progress.emit(done, total),
                cancel_cb=lambda: self._cancel,
                corr_irradiance_temp=self.corr_irradiance_temp)
            res["scenario_overrides"] = dict(self.scenario_overrides)
            self.finished_ok.emit(res)
        except Exception as e:
            self.failed.emit(str(e))


class MonteCarloPanel(QWidget):
    """蒙特卡洛风控沙盘面板（内嵌于「风险模拟」标签页）。

    随机扰动参数，统计 IRR 分布与达标/亏损概率；图表置顶，
    情景对比 / 敏感性排序 / 分布统计 / 口径说明均可折叠。
    安全约束：不修改主界面参数，不写历史数据库，纯只读模拟。
    """

    def __init__(self, owner: "MainWindow", parent=None):
        super().__init__(parent)
        self.owner = owner
        self.dark = bool(getattr(owner, "dark_mode", False))
        self._worker = None
        self._threads = []
        self._last_result = None
        self._scenarios = []
        self._scen_idx = 0
        self._scen_results = {}
        self._finished = False
        self._compare_mode = False
        self._auto_sig = None
        self._auto_ran = False
        self._params = owner.collect()

        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(12)

        # ---- 左栏：参数 + 按钮 ----
        left = QVBoxLayout()
        left.setSpacing(8)
        form_box = QGroupBox("模拟参数")
        form = QFormLayout(form_box)
        form.setLabelAlignment(Qt.AlignRight)
        form.setContentsMargins(8, 8, 8, 8)
        form.setSpacing(6)
        self.sp_price = self._spin(0, 60, 10, 1, " %")
        self.sp_hours = self._spin(0, 60, 8, 1, " %")
        self.sp_invest = self._spin(0, 60, 5, 1, " %")
        self.sp_opex = self._spin(0, 60, 5, 1, " %")
        self.sp_n = self._spin(100, 2000, 500, 0, " 次")
        self.sp_thr = self._spin(0, 60, 6, 1, " %")
        self.cmb_dist = QComboBox()
        for key, label in montecarlo.DISTRIBUTIONS.items():
            self.cmb_dist.addItem(label, key)
        self.sp_seed = self._spin(0, 999999, montecarlo.DEFAULT_SEED, 0, "")
        self.sp_seed.setToolTip("固定种子时结果可复现；改种子可观察不同样本")
        self.sp_corr = self._spin(0.0, 1.0, 0.6, 2, "")
        self.sp_corr.setToolTip(
            "辐照与温度负相关强度 0–1：越晒越热，温度损失抵消部分发电增益；"
            "0=完全独立抽样")
        self.sp_price.setToolTip("电价波动幅度，0–60%")
        self.sp_hours.setToolTip("等效小时波动幅度，0–60%")
        self.sp_invest.setToolTip("总投资波动幅度，0–60%")
        self.sp_opex.setToolTip("运维成本波动幅度，0–60%")
        self.sp_n.setToolTip("模拟次数 100–2000；2000 次约 1 秒")
        form.addRow("电价波动", self.sp_price)
        form.addRow("小时波动", self.sp_hours)
        form.addRow("投资波动", self.sp_invest)
        form.addRow("运维波动", self.sp_opex)
        form.addRow("模拟次数", self.sp_n)
        form.addRow("不达标阈值", self.sp_thr)
        form.addRow("波动分布", self.cmb_dist)
        form.addRow("随机种子", self.sp_seed)
        form.addRow("辐照温升相关", self.sp_corr)
        left.addWidget(form_box)

        self.btn_run = QPushButton("重新模拟")
        self.btn_run.setObjectName("btnCalc")
        self.btn_run.clicked.connect(lambda: self.start(auto=False))
        left.addWidget(self.btn_run)
        self.btn_cancel = QPushButton("取消模拟")
        self.btn_cancel.setObjectName("btnCopy")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._on_cancel)
        left.addWidget(self.btn_cancel)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        left.addWidget(self.progress)
        self.chk_compare = QCheckBox("同时对比：降本 10% / 提电价 5%")
        self.chk_compare.setChecked(True)
        self.chk_compare.setToolTip(
            "勾选后在主结果之外，再分别跑「投资-10%」「电价+5%」两个情景，"
            "对比 P50 与达标概率的变化")
        left.addWidget(self.chk_compare)
        self.btn_export = QPushButton("导出结果 CSV")
        self.btn_export.setObjectName("btnCopy")
        self.btn_export.clicked.connect(self._export_csv)
        left.addWidget(self.btn_export)
        self.btn_save_png = QPushButton("保存直方图 PNG")
        self.btn_save_png.setObjectName("btnCopy")
        self.btn_save_png.clicked.connect(self._save_png)
        left.addWidget(self.btn_save_png)
        left.addStretch(1)

        left_wrap = QWidget()
        left_wrap.setLayout(left)
        mc_left_scroll = QScrollArea()
        mc_left_scroll.setWidget(left_wrap)
        mc_left_scroll.setWidgetResizable(True)
        # 不出现横向滚动条（内容约 235px，装得下）
        mc_left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        mc_left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        mc_left_scroll.setFrameShape(QFrame.NoFrame)
        # 本页左栏内容约 235px：给到 340 既舒适，又把剩余宽度留给图表
        mc_left_scroll.setFixedWidth(340)
        root.addWidget(mc_left_scroll)

        # ---- 右栏：图表 → 情景对比 / 归因 / 统计 / 口径（均可折叠） ----
        right = QVBoxLayout()
        right.setSpacing(6)

        # 同光储页：手动边距替代 tight_layout，避免警告与布局抖动
        self.fig = Figure(figsize=(7, 4.4))
        self.ax_top = self.fig.add_subplot(211)
        self.ax_bot = self.fig.add_subplot(212)
        self.fig.subplots_adjust(left=0.10, right=0.98, top=0.94,
                                 bottom=0.12, hspace=0.42)
        self.canvas = FigureCanvasQTAgg(self.fig)
        # 同光储页：垂直 Ignored，避免切页时按图表高度撑大窗口
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.canvas.setMinimumHeight(200)
        right.addWidget(self.canvas, stretch=1)

        self.lbl_compare_mc = QLabel("")
        self.lbl_compare_mc.setWordWrap(True)
        self.lbl_compare_mc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_compare_mc.setStyleSheet(
            "font-size:12px;padding:6px 8px;border-radius:6px;"
            "background:rgba(37,99,235,0.08);")
        self._add_collapsible(right, "mc_compare",
                              "情景对比：当前方案 / 降本 10% / 提电价 5%",
                              self.lbl_compare_mc, expanded=True)

        self.lbl_tornado = QLabel("")
        self.lbl_tornado.setWordWrap(True)
        self.lbl_tornado.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._add_collapsible(right, "mc_tornado",
                              "单因素敏感度扫描（非全局敏感度）",
                              self.lbl_tornado, expanded=False)

        self.lbl_summary = QLabel("切换到本页将自动按当前参数模拟一次…")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._add_collapsible(right, "mc_summary",
                              "分布统计（P10/P50/P90 与概率）",
                              self.lbl_summary, expanded=False)

        self.lbl_method = QLabel(self._method_text())
        self.lbl_method.setWordWrap(True)
        self.lbl_method.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_method.setStyleSheet("font-size:11px;color:#94a3b8;")
        self._add_collapsible(right, "mc_method", "采样口径与可复现性",
                              self.lbl_method, expanded=False)

        root.addLayout(right, 1)
        self._draw_placeholder()

    # ---------------- 小工具 ----------------
    @staticmethod
    def _spin(lo, hi, val, decimals, suffix):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(decimals)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setSingleStep(1)
        return s

    def _add_collapsible(self, layout, key, title, body,
                         expanded: bool = False):
        return _add_collapsible_group(self, layout, key, title, body, expanded)

    @staticmethod
    def _method_text() -> str:
        """采样口径说明：分布怎么取、是否截断、随机种子是否固定。"""
        return ("【采样口径】三角分布：以基准值为峰值、±幅度为上下限；"
                "均匀分布：在上下限间等概率取值。采样值限定在 "
                "基准×(1±幅度) 区间内，不做额外统计截断（仅对参数做保正下限）。\n"
                "【可复现】随机种子固定时，同样参数与设置多次运行结果完全一致；"
                "改种子可换一批样本。想让结果稳定对比，请保持种子不变。\n"
                "【相关性】辐照与温度设负相关：越晒越热，温度损失会抵消"
                "一部分发电增益，避免独立抽样过于乐观。")

    @staticmethod
    def _is_running(thread) -> bool:
        """安全判断线程是否仍在运行；对象已被删除时返回 False。"""
        try:
            return bool(thread is not None and thread.isRunning())
        except RuntimeError:
            return False

    def _current_sig(self):
        p = self.owner.collect()
        return (tuple(sorted(p.items())),
                self.sp_price.value(), self.sp_hours.value(),
                self.sp_invest.value(), self.sp_opex.value(),
                int(self.sp_n.value()), self.sp_thr.value(),
                self.cmb_dist.currentData(), int(self.sp_seed.value()),
                float(self.sp_corr.value()))

    def can_auto_run(self) -> bool:
        if self._is_running(self._worker):
            return False
        return (not self._auto_ran) or (self._current_sig() != self._auto_sig)

    # ---------------- 运行 ----------------
    def start(self, auto: bool = False):
        """启动模拟（当前方案 + 可选两个对比情景，串行执行）。"""
        if self._is_running(self._worker):
            return
        try:
            self._params = self.owner.collect()
        except Exception:
            pass
        n = int(self.sp_n.value())
        thr = float(self.sp_thr.value())
        dist = self.cmb_dist.currentData() or "triangular"
        seed = int(self.sp_seed.value())
        self._auto_sig = self._current_sig()
        self._auto_ran = True
        self.btn_run.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.lbl_summary.setText("正在模拟，请稍候…")
        self.lbl_tornado.setText("")
        self.lbl_compare_mc.setText("")

        # 每个情景在构建时就把自己的随机种子定下来（基准 seed + 序号），
        # 避免运行期用索引推导导致两个情景撞同一 seed。
        def _seed_for(no):
            return None if seed is None else seed + no

        scenarios = [("当前方案", dict(self._params), {}, _seed_for(0))]
        self._compare_mode = bool(self.chk_compare.isChecked())
        if self._compare_mode:
            base = dict(self._params)
            inv = float(base.get("investment", 0.0) or 0.0)
            pr = float(base.get("price", 0.0) or 0.0)
            scenarios.append(("降本 10%", dict(base),
                              {"investment": inv * 0.9}, _seed_for(1)))
            scenarios.append(("提电价 5%", dict(base),
                              {"price": pr * 1.05}, _seed_for(2)))

        self._scenarios = scenarios
        self._scen_idx = 0
        self._scen_results = {}
        self._finished = False
        self._scen_n = n
        self._scen_thr = thr
        self._scen_dist = dist
        self._scen_seed = seed
        self._scen_corr = float(self.sp_corr.value())
        self._run_next_scenario()

    def _run_next_scenario(self):
        if self._scen_idx >= len(self._scenarios):
            self._finish_all_scenarios()
            return
        label, params, overrides, seed_i = self._scenarios[self._scen_idx]
        self.lbl_summary.setText(
            f"正在模拟（{self._scen_idx + 1}/{len(self._scenarios)}）："
            f"{label}，请稍候…")
        self._worker = MonteCarloWorker(
            params,
            float(self.sp_price.value()), float(self.sp_hours.value()),
            float(self.sp_invest.value()), float(self.sp_opex.value()),
            self._scen_n, self._scen_thr, self._scen_dist, seed=seed_i,
            scenario_overrides=overrides,
            corr_irradiance_temp=getattr(self, "_scen_corr", 0.0))
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_scenario_done)
        self._worker.failed.connect(self._on_failed)
        # 保留线程引用，避免旧线程未退出就被 GC
        if not hasattr(self, "_threads"):
            self._threads = []
        self._threads.append(self._worker)
        self._worker.start()

    def _on_scenario_done(self, res: dict):
        if self._scen_idx >= len(self._scenarios):
            self._finish_all_scenarios()
            return
        label = self._scenarios[self._scen_idx][0]
        self._scen_results[label] = res
        self._scen_idx += 1
        self._run_next_scenario()

    def _finish_all_scenarios(self):
        # 幂等：取消与迟到回调都可能走到这里，只渲染一次
        if getattr(self, "_finished", False):
            return
        self._finished = True
        base_label = self._scenarios[0][0]
        base = self._scen_results.get(base_label) or {}
        self._last_result = base
        self.btn_run.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        if base:
            self._present_result(base)
        self._render_scenario_compare()
        # 释放早已结束的旧线程（保留当前 _worker，避免它被删）
        old = [th for th in getattr(self, "_threads", [])
               if th is not self._worker and not self._is_running(th)]
        for th in old:
            try:
                th.deleteLater()
            except Exception:
                pass
        self._threads = [th for th in getattr(self, "_threads", [])
                         if th is self._worker or self._is_running(th)]

    def _render_scenario_compare(self):
        if not getattr(self, "_compare_mode", False):
            self.lbl_compare_mc.setText("")
            return
        if len(self._scen_results) < 2:
            self.lbl_compare_mc.setText("")
            return
        base = self._scen_results.get("当前方案")
        parts = []
        for label, _p, _o, _s in self._scenarios:
            r = self._scen_results.get(label)
            if not r or r.get("p50") is None:
                continue
            if label == "当前方案" or not base or base.get("p50") is None:
                parts.append(f"{label}：P50 {r['p50']:.1f}% · "
                             f"达标 {r['prob_reach'] * 100:.0f}% · "
                             f"P10 {r['p10']:.1f}%")
            else:
                d50 = r["p50"] - base["p50"]
                dr = (r["prob_reach"] - base["prob_reach"]) * 100
                parts.append(f"{label}：P50 {r['p50']:.1f}%（{d50:+.1f}pt）· "
                             f"达标 {r['prob_reach'] * 100:.0f}%（{dr:+.0f}pt）")
        self.lbl_compare_mc.setText("【情景对比】" + "\n".join(parts))

    def _on_cancel(self):
        if self._is_running(self._worker):
            self._worker.cancel()
            self._scen_idx = len(getattr(self, "_scenarios", []))
            self.btn_cancel.setEnabled(False)
            self.lbl_summary.setText("正在取消…")

    def refresh_theme(self):
        self.dark = bool(getattr(self.owner, "dark_mode", False))
        if self._last_result is not None and self._last_result.get("n_valid"):
            self._draw_result_charts(self._last_result)
        else:
            self._draw_placeholder()

    def _on_progress(self, done, total):
        if total > 0:
            self.progress.setValue(int(done / total * 100))

    def _on_failed(self, msg):
        self.btn_run.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setVisible(False)
        self.lbl_summary.setText(f"模拟失败：{msg}")
        try:
            applog.get_logger().error("风险模拟失败：%s", msg)
        except Exception:
            pass

    def _present_result(self, res: dict):
        def pct(v):
            return "—" if v is None else f"{v:.2f}%"

        n_valid = res["n_valid"]
        n_skip = res["n_skipped"]
        thr = res["threshold"]
        seed = res.get("seed")
        seed_txt = (f"随机种子 {seed}（可复现）" if seed is not None
                    else "随机种子 未固定（不可复现）")
        if res.get("cancelled"):
            seed_txt = (f"⚠ 已取消（完成 {res.get('n_done', 0)}/"
                        f"{res['n_requested']} 次）· " + seed_txt)
        if n_valid == 0:
            if res.get("cancelled"):
                self.lbl_summary.setText(
                    f"已取消：完成 {res.get('n_done', 0)}/{res['n_requested']} 次，"
                    "无可用结果。可点「重新模拟」再跑一次。")
            else:
                self.lbl_summary.setText(
                    f"全部 {res['n_requested']} 个样本都无法算出 IRR"
                    "（可能收益为负或参数极端），请缩小波动幅度后重试。")
            self.lbl_tornado.setText("")
            self._draw_placeholder()
            return
        summary = (f"有效样本 {n_valid} 个"
                   + (f"（跳过 {n_skip} 个无解/异常样本）" if n_skip else "")
                   + f"　·　{seed_txt}\n"
                   f"P10 {pct(res['p10'])}　P50 {pct(res['p50'])}　"
                   f"P90 {pct(res['p90'])}　均值 {pct(res['mean'])}\n"
                   f"达标概率（IRR ≥ {thr:.1f}%）{res['prob_reach'] * 100:.1f}%"
                   f"　·　亏损概率（IRR < 0）{res['prob_loss'] * 100:.1f}%"
                   f"　·　不达标概率（IRR < {thr:.1f}%）"
                   f"{res['prob_fail'] * 100:.1f}%")
        self.lbl_summary.setText(summary)
        self._render_tornado_text(res)
        self._draw_result_charts(res)

    def _render_tornado_text(self, res: dict):
        sens = res.get("sensitivity") or {}
        rows = sens.get("rows") or []
        base = sens.get("base_irr")
        if not rows:
            self.lbl_tornado.setText("")
            return
        parts = [f"{i}. {r['label']} {r['low']:.1f}%～{r['high']:.1f}%"
                 f"（摆动 {r['swing']:.2f}pt）"
                 for i, r in enumerate(rows, 1)]
        head = (f"单因素敏感度扫描（基准 IRR {base:.2f}%）：各因素单独 ±幅度，影响最大 → 最小"
                if base is not None else "单因素敏感度扫描（非全局敏感度）：")
        self.lbl_tornado.setText(head + "\n" + "　".join(parts))

    def _style_ax(self, ax, c):
        for sp in ax.spines.values():
            sp.set_color(c["spine"])
        ax.tick_params(colors=c["text"], labelsize=9)
        ax.xaxis.label.set_color(c["label"])
        ax.yaxis.label.set_color(c["label"])
        ax.title.set_color(c["title"])
        ax.set_axisbelow(True)

    def _draw_result_charts(self, res: dict):
        """一次画好上下两图：上=龙卷风（敏感度排序），下=IRR 分布直方图。"""
        from charts import _palette
        c = _palette(self.dark)
        self.fig.set_facecolor(c["bg"])

        a = self.ax_top
        a.clear(); a.set_facecolor(c["bg"])
        sens = res.get("sensitivity") or {}
        rows = sens.get("rows") or []
        base = sens.get("base_irr")
        if rows:
            rows_plot = list(reversed(rows))
            labels = [r["label"] for r in rows_plot]
            ypos = list(range(len(rows_plot)))
            max_swing = max((r["swing"] for r in rows_plot), default=0.0) or 1.0
            for y, r in zip(ypos, rows_plot):
                ratio = (r["swing"] / max_swing) if max_swing else 0.0
                color = ("#1d4ed8" if ratio >= 0.66
                         else ("#3b82f6" if ratio >= 0.33 else "#93c5fd"))
                a.plot([r["low"], r["high"]], [y, y], color=color,
                       linewidth=5 + 6 * ratio, solid_capstyle="round",
                       alpha=0.9)
                a.text(r["low"], y - 0.26, f"{r['low']:.1f}", ha="center",
                       va="top", fontsize=7, color=c["text"])
                a.text(r["high"], y - 0.26, f"{r['high']:.1f}", ha="center",
                       va="top", fontsize=7, color=c["text"])
                a.text(max(r["low"], r["high"]), y, f"  {r['swing']:.2f}pt",
                       ha="left", va="center", fontsize=7, color=c["text"])
            a.set_yticks(ypos)
            a.set_yticklabels(labels)
            if base is not None:
                a.axvline(base, color="#ef4444", linestyle="--",
                          linewidth=1.2, label=f"基准 {base:.1f}%")
                leg = a.legend(loc="lower right", fontsize=8, framealpha=0.8)
                if leg is not None:
                    leg.get_frame().set_facecolor(c["bg"])
                    leg.get_frame().set_edgecolor(c["spine"])
                    for t in leg.get_texts():
                        t.set_color(c["text"])
            a.set_xlabel("IRR (%)")
            a.set_title("单因素敏感度扫描（各因素单独 ±幅度 → IRR 区间）", fontsize=10)
            a.grid(axis="x", color=c["grid"], linewidth=0.8)
            self._style_ax(a, c)

        b = self.ax_bot
        b.clear(); b.set_facecolor(c["bg"])
        vals = res["irr_pcts"]
        b.hist(vals, bins=min(40, max(10, res["n_valid"] // 10)),
               color=c["bar"], edgecolor=c["bg"], alpha=0.9)
        for key, color, label in (
                ("p10", "#f59e0b", f"P10 {res['p10']:.1f}%"),
                ("p50", c["line"], f"P50 {res['p50']:.1f}%"),
                ("p90", "#10b981", f"P90 {res['p90']:.1f}%")):
            v = res.get(key)
            if v is not None:
                b.axvline(v, color=color, linestyle="--", linewidth=1.4,
                          label=label)
        b.axvline(res["threshold"], color="#ef4444", linestyle=":",
                  linewidth=1.2, label=f"阈值 {res['threshold']:.1f}%")
        b.set_xlabel("IRR (%)")
        b.set_ylabel("频数")
        b.set_title("IRR 分布直方图", fontsize=10)
        b.grid(axis="y", color=c["grid"], linewidth=0.8)
        self._style_ax(b, c)
        leg = b.legend(loc="upper right", fontsize=7, framealpha=0.8, ncol=2)
        if leg is not None:
            leg.get_frame().set_facecolor(c["bg"])
            leg.get_frame().set_edgecolor(c["spine"])
            for t in leg.get_texts():
                t.set_color(c["text"])
        self.canvas.draw()

    def _draw_placeholder(self):
        from charts import _palette
        c = _palette(self.dark)
        self.fig.set_facecolor(c["bg"])
        for ax in (self.ax_top, self.ax_bot):
            ax.clear()
            ax.set_facecolor(c["bg"])
            ax.set_xticks([]); ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_visible(False)
        self.ax_top.text(0.5, 0.5, "等待模拟…", transform=self.ax_top.transAxes,
                         ha="center", va="center", color=c["text"],
                         fontsize=13, alpha=0.85)
        self.canvas.draw()

    def _export_csv(self):
        """导出统计、敏感性排序与逐样本 IRR。"""
        if not self._last_result or not self._last_result.get("n_valid"):
            QMessageBox.information(self, "暂无结果", "请先完成一次模拟再导出。")
            return
        from PySide6.QtWidgets import QFileDialog
        import csv
        res = self._last_result
        path, _ = QFileDialog.getSaveFileName(
            self, "导出风险模拟结果", "风险模拟结果.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["指标", "值"])
                w.writerow(["有效样本", res["n_valid"]])
                w.writerow(["跳过样本", res["n_skipped"]])
                for key, lab in (("p10", "P10 IRR(%)"), ("p50", "P50 IRR(%)"),
                                 ("p90", "P90 IRR(%)"), ("mean", "均值 IRR(%)")):
                    w.writerow([lab, "" if res[key] is None
                                else round(res[key], 2)])
                w.writerow(["不达标阈值(%)", res["threshold"]])
                w.writerow(["达标概率(%)", round(res["prob_reach"] * 100, 2)])
                w.writerow(["亏损概率(%)", round(res["prob_loss"] * 100, 2)])
                w.writerow(["不达标概率(%)", round(res["prob_fail"] * 100, 2)])
                w.writerow(["随机种子",
                            "" if res.get("seed") is None else res["seed"]])
                w.writerow(["分布", res.get("dist", "")])
                if res.get("cancelled"):
                    w.writerow(["是否取消", "是"])
                sens = res.get("sensitivity") or {}
                rows = sens.get("rows") or []
                if rows:
                    w.writerow([])
                    w.writerow(["单因素敏感度扫描", "因素", "IRR低(%)",
                                "IRR高(%)", "摆动(pt)"])
                    for i, r in enumerate(rows, 1):
                        w.writerow([i, r["label"], round(r["low"], 2),
                                    round(r["high"], 2), round(r["swing"], 2)])
                w.writerow([])
                w.writerow(["样本序号", "IRR(%)"])
                for i, v in enumerate(res["irr_pcts"], start=1):
                    w.writerow([i, round(v, 4)])
            self.owner._toast(f"已导出：{path}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def _save_png(self):
        if self._last_result is None:
            QMessageBox.information(self, "暂无结果", "请先完成一次模拟再保存图片。")
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "保存直方图", "IRR分布.png", "PNG (*.png)")
        if not path:
            return
        try:
            self.fig.savefig(path, dpi=130)
            self.owner._toast(f"图片已保存：{path}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))

class LoadStoragePanel(QWidget):
    """「光储模拟」页：负荷曲线 + 光伏 + 储能的逐小时能量流与年收益测算。

    默认只读测算：不改主界面参数、不写数据库。唯一例外是用户主动点
    「应用收益」并确认后，把光储综合年收益折算为等效综合电价写回上网电价
    （仍不写历史库）。有联网逐时气象时走 12 个月典型日的季节口径，
    否则退回「典型日 × 365」。
    """

    def __init__(self, owner: "MainWindow", parent=None):
        super().__init__(parent)
        self.owner = owner
        self.dark = bool(getattr(owner, "dark_mode", False))
        self._auto_ran = False
        self._day_result = None
        self._hourly_weather = None
        self._weather_months: list = []
        self._months_result = None
        self._waterfall = None
        self._strategies = None

        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(12)

        # ---------- 左栏：参数（高级项折叠，保证常用项一屏可见） ----------
        left = QVBoxLayout()
        left.setSpacing(6)

        # 负荷
        load_box = QGroupBox("负荷")
        lf = QFormLayout(load_box)
        lf.setContentsMargins(8, 8, 8, 8)
        lf.setSpacing(5)
        self.cmb_profile = QComboBox()
        self.cmb_profile.addItems(list(load_storage.LOAD_PROFILES.keys()))
        self.sp_daily = self._spin(1, 1e6, 240, 0, " kWh/日")
        self.sp_daily.setToolTip("日用电量（典型日平均）；用于把负荷形状归一化")
        self.sp_scale = self._spin(0.1, 5.0, 1.00, 2, " ×")
        self.sp_scale.setToolTip(
            "整体缩放负荷形状（1.0 = 原始模板；1.1 = 全天同比放大 10%）")
        lf.addRow("负荷模板", self.cmb_profile)
        lf.addRow("日用电量", self.sp_daily)
        lf.addRow("整体缩放", self.sp_scale)
        self.edit_load = QLineEdit()
        self.edit_load.setPlaceholderText(
            "微调如 18=1.5,19=1.3；或粘贴 24 点(小时)/96 点(15分钟)负荷数据")
        self.edit_load.setToolTip(
            "两种用法：① 少量编辑：格式「小时=系数」，多个用逗号分隔；"
            "② 粘贴完整负荷数据：24 个(小时级) 或 96 个(15 分钟级) 逗号分隔数值，"
            "96 点会自动按每 4 点聚合成 1 小时。留空表示用上方模板。")
        lf.addRow("小时微调", self.edit_load)
        left.addWidget(load_box)

        # 分时电价（高级参数，默认收起）
        tou_box, tf, _ = self._foldable_group(left, "分时电价")
        self.sp_peak = self._spin(0, 10, 1.20, 3, " 元")
        self.sp_flat = self._spin(0, 10, 0.70, 3, " 元")
        self.sp_valley = self._spin(0, 10, 0.35, 3, " 元")
        self.sp_feedin = self._spin(0, 10, 0.35, 3, " 元")
        self.edit_peak_h = QLineEdit("8,9,10,11,17,18,19,20")
        self.edit_valley_h = QLineEdit("0,1,2,3,4,5,23")
        tf.addRow("峰电价", self.sp_peak)
        tf.addRow("平电价", self.sp_flat)
        tf.addRow("谷电价", self.sp_valley)
        tf.addRow("上网电价", self.sp_feedin)
        tf.addRow("峰时段", self.edit_peak_h)
        tf.addRow("谷时段", self.edit_valley_h)

        # 储能
        batt_box = QGroupBox("储能")
        bf = QFormLayout(batt_box)
        bf.setContentsMargins(8, 8, 8, 8)
        bf.setSpacing(5)
        self.chk_batt = QCheckBox("启用储能")
        self.chk_batt.setChecked(True)
        self.sp_batt_cap = self._spin(0, 100000, 100, 0, " kWh")
        self.sp_batt_pw = self._spin(0, 50000, 50, 0, " kW")
        self.sp_eff_c = self._spin(0.5, 1.0, 0.95, 2, "")
        self.sp_eff_d = self._spin(0.5, 1.0, 0.95, 2, "")
        self.sp_soc_min = self._spin(0, 1, 0.10, 2, "")
        self.sp_soc_max = self._spin(0, 1, 0.90, 2, "")
        self.sp_batt_cap.setToolTip("储能容量，建议 0–100000 kWh（0 表示不配储能）")
        self.sp_batt_pw.setToolTip("储能功率，建议 0–50000 kW；通常为 0.5–1C 容量")
        self.sp_eff_c.setToolTip("充电效率 0.50–1.00（不含 %，0.95 即 95%）")
        self.sp_eff_d.setToolTip("放电效率 0.50–1.00（不含 %，0.95 即 95%）")
        self.sp_soc_min.setToolTip("SOC 下限 0–1；须小于 SOC 上限（常用 0.10）")
        self.sp_soc_max.setToolTip("SOC 上限 0–1；须大于 SOC 下限（常用 0.90）")
        bf.addRow("", self.chk_batt)
        bf.addRow("容量", self.sp_batt_cap)
        bf.addRow("功率", self.sp_batt_pw)
        bf.addRow("充电效率", self.sp_eff_c)
        bf.addRow("放电效率", self.sp_eff_d)
        bf.addRow("SOC 下限", self.sp_soc_min)
        bf.addRow("SOC 上限", self.sp_soc_max)
        self.lbl_batt_err = QLabel("")
        self.lbl_batt_err.setWordWrap(True)
        self.lbl_batt_err.setStyleSheet("color:#ef4444;font-size:11px;")
        self.lbl_batt_err.setVisible(False)
        bf.addRow("", self.lbl_batt_err)
        # 口径提示（软提示，不阻断计算）：容配比极端 / 峰谷价差过小 / 电池偏大 / 等效小时越界
        self.lbl_advisory = QLabel("")
        self.lbl_advisory.setWordWrap(True)
        self.lbl_advisory.setStyleSheet("color:#b45309;font-size:11px;")
        self.lbl_advisory.setVisible(False)
        bf.addRow("", self.lbl_advisory)
        self.sp_batt_cost = self._spin(0, 10000,
                                       load_storage.DEFAULT_BATT_COST_PER_KWH,
                                       0, " 元/kWh")
        self.sp_batt_cycles = self._spin(100, 20000,
                                         load_storage.DEFAULT_BATT_CYCLES,
                                         0, " 次")
        bf.addRow("电池单价", self.sp_batt_cost)
        bf.addRow("循环寿命", self.sp_batt_cycles)
        left.addWidget(batt_box)

        # 系统与逆变器（高级参数，默认收起）
        sys_box, sf, _ = self._foldable_group(left, "系统与逆变器")
        self.sp_inv_kw = self._spin(0, 50000, 45, 0, " kW")
        self.sp_inv_kw.setToolTip(
            "逆变器额定交流功率；留 0 表示不做限发削峰。"
            "容配比 = 组件容量 ÷ 逆变器功率，常见 1.1–1.4")
        self.lbl_dcac = QLabel("—")
        self.lbl_dcac.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_dcac.setToolTip(
            "容配比 = 组件铭牌容量 ÷ 逆变器额定功率；常见 1.1–1.4。\n"
            "注意：这是按铭牌算的比值；实际出力受辐照与温度折损影响，\n"
            "所以容配比 >1 也不一定真的发生削峰（限发看损失拆解里的数值）。")
        self.sp_noct = self._spin(30, 60, solar_model.DEFAULT_NOCT_C, 0, " ℃")
        self.sp_noct.setToolTip("组件标称工作温度 NOCT，常见 42–48℃")
        self.sp_temp_coeff = self._spin(-1.0, 0.0,
                                        solar_model.DEFAULT_TEMP_COEFF_PCT,
                                        2, " %/℃")
        self.sp_temp_coeff.setToolTip("组件功率温度系数，单晶常见 -0.30 ~ -0.45 %/℃")
        self.sp_soiling = self._spin(0, 10, 2.0, 1, " %")
        self.sp_soiling.setToolTip("灰尘/污染遮挡损失比例，常见 1–5%")
        self.sp_month = self._spin(1, 12, 1, 0, " 月")
        self.sp_month.setToolTip(
            "在下图查看该月典型日的 24h 曲线（需先获取联网气象数据）")
        self.sp_month.valueChanged.connect(lambda *_: self._redraw_chart_view())
        sf.addRow("逆变器功率", self.sp_inv_kw)
        sf.addRow("容配比", self.lbl_dcac)
        sf.addRow("组件 NOCT", self.sp_noct)
        sf.addRow("温度系数", self.sp_temp_coeff)
        sf.addRow("灰尘损失", self.sp_soiling)
        sf.addRow("查看月份", self.sp_month)

        # 按钮：两行两列（竖排会白占约 70px 纵向空间）
        self.btn_run = QPushButton("重新测算")
        self.btn_run.setObjectName("btnCalc")
        self.btn_run.clicked.connect(self.run)
        self.btn_apply = QPushButton("应用收益")
        self.btn_apply.setToolTip(
            "把光储综合年收益折算为等效综合电价，写回主界面上网电价（会先确认）")
        self.btn_apply.clicked.connect(self._apply_income)
        self.btn_export = QPushButton("导出明细 CSV")
        self.btn_export.setObjectName("btnCopy")
        self.btn_export.clicked.connect(self._export_csv)
        self.btn_save_png = QPushButton("保存曲线 PNG")
        self.btn_save_png.setObjectName("btnCopy")
        self.btn_save_png.clicked.connect(self._save_png)
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(self.btn_run)
        row1.addWidget(self.btn_apply)
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(self.btn_export)
        row2.addWidget(self.btn_save_png)
        left.addLayout(row1)
        left.addLayout(row2)
        left.addStretch(1)

        left_wrap = QWidget()
        left_wrap.setLayout(left)
        left_scroll = QScrollArea()
        left_scroll.setWidget(left_wrap)
        left_scroll.setWidgetResizable(True)
        # 不出现横向滚动条（内容约 240px，装得下）
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setFrameShape(QFrame.NoFrame)
        # 本页左栏内容约 240px：给到 340 既舒适，又把剩余宽度留给图表
        left_scroll.setFixedWidth(340)
        left_scroll.setMinimumHeight(0)
        root.addWidget(left_scroll)

        # ---------- 右栏：图表 → 结论文字（均可折叠） ----------
        right = QVBoxLayout()
        right.setSpacing(6)

        sel_row = QHBoxLayout()
        sel_row.addWidget(QLabel("图表"))
        self.cmb_chart = QComboBox()
        self.cmb_chart.addItem("24h 曲线 / 季节曲线", "curves")
        self.cmb_chart.addItem("系统损失拆解（瀑布）", "loss")
        self.cmb_chart.currentIndexChanged.connect(
            lambda *_: self._redraw_chart_view())
        sel_row.addWidget(self.cmb_chart, 1)
        right.addLayout(sel_row)

        # 不用 tight_layout：小尺寸下它会失败并打印警告；
        # 手动边距即可，布局需求也更稳定（不会撑高窗口）。
        self.fig = Figure(figsize=(7, 4.2))
        self.ax = self.fig.add_subplot(211)
        self.ax_b = self.fig.add_subplot(212)
        self.fig.subplots_adjust(left=0.09, right=0.98, top=0.94,
                                 bottom=0.12, hspace=0.42)
        self.ax_b2 = self.ax_b.twinx()
        self.canvas = FigureCanvasQTAgg(self.fig)
        # 垂直方向 Ignored：图表只负责"可拉伸"，不把自身 sizeHint 传给布局。
        # 否则切到本页时 QTabWidget 会按图表高度撑大整个窗口（787 -> 842）。
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        # 160 是双图（功率+储能）仍可读的下限，只作为兜底而非撑高依据
        self.canvas.setMinimumHeight(160)
        right.addWidget(self.canvas, stretch=1)

        self.lbl_compare = QLabel("")
        self.lbl_compare.setWordWrap(True)
        self.lbl_compare.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_compare.setStyleSheet(
            "font-size:12px;padding:6px 8px;border-radius:6px;"
            "background:rgba(37,99,235,0.08);")
        # 默认收起：展开时图表会被压缩（160 -> ~120px），
        # 需要看结论时点标题即可；这样默认视图以图表为主。
        self._add_collapsible(right, "compare", "核心结论：纯光伏 vs 加储能",
                              self.lbl_compare, expanded=False)

        self.tbl_strategies = QTableWidget()
        self.tbl_strategies.setObjectName("strategyTable")
        self.tbl_strategies.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_strategies.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_strategies.setAlternatingRowColors(True)
        self.tbl_strategies.verticalHeader().setVisible(False)
        self.tbl_strategies.horizontalHeader().setStretchLastSection(True)
        self.tbl_strategies.setMinimumHeight(72)
        self.tbl_strategies.setMaximumHeight(150)
        self._add_collapsible(right, "strategies",
                              "三策略对比（纯光伏 / 谷充峰放 / 余电优先）",
                              self.tbl_strategies, expanded=False)

        self.lbl_summary = QLabel("切换到本页将自动按当前光伏参数测算一次…")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._add_collapsible(right, "summary", "年化能量流与收益明细",
                              self.lbl_summary, expanded=False)

        self.lbl_batt_eco = QLabel("")
        self.lbl_batt_eco.setWordWrap(True)
        self.lbl_batt_eco.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._add_collapsible(right, "batt_eco", "储能经济性（回本与衰减）",
                              self.lbl_batt_eco, expanded=False)

        self.lbl_method = QLabel(self._method_text())
        self.lbl_method.setWordWrap(True)
        self.lbl_method.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_method.setStyleSheet("font-size:11px;color:#94a3b8;")
        self._add_collapsible(right, "method", "计算口径与储能策略",
                              self.lbl_method, expanded=False)

        root.addLayout(right, 1)
        self._draw_placeholder()

        # 容配比随参数实时刷新（不依赖点「重新测算」）
        self.sp_inv_kw.valueChanged.connect(lambda *_: self._refresh_dcac())
        try:
            self.owner.capacity.valueChanged.connect(
                lambda *_: self._refresh_dcac())
        except Exception:
            pass
        self._refresh_dcac()

    # ---------------- 小工具 ----------------
    def _foldable_group(self, parent_layout, title: str,
                        default_open: bool = False):
        """加入一个可折叠参数分组，返回 (box, form, sync)。

        QGroupBox 的 checkable 只禁用子控件、不收起高度，
        所以用「标题按钮 + 独立内容容器」实现真正的折叠。
        """
        box = QGroupBox(title)
        outer = QVBoxLayout(box)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(4)
        btn = QToolButton()
        btn.setCheckable(True)
        btn.setChecked(default_open)
        btn.setAutoRaise(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        btn.setStyleSheet(
            "QToolButton{border:none;color:#94a3b8;font-size:11px;padding:1px;}")
        outer.addWidget(btn)
        body = QWidget()
        form = QFormLayout(body)
        form.setContentsMargins(0, 2, 0, 0)
        form.setSpacing(5)
        outer.addWidget(body)

        def _sync(*_a):
            on = btn.isChecked()
            body.setVisible(on)
            arrow = "▾ " if on else "▸ "
            act = "收起" if on else "展开"
            btn.setText(f"{arrow}{act}{title}")

        btn.clicked.connect(_sync)
        parent_layout.addWidget(box)
        _sync()
        return box, form, _sync

    def _add_collapsible(self, layout, key: str, title: str, body,
                         expanded: bool = False) -> QToolButton:
        """面板内部调用：委托模块级 _add_collapsible_group 实现。"""
        return _add_collapsible_group(self, layout, key, title, body, expanded)

    @staticmethod
    def _spin(lo, hi, val, decimals, suffix):
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(decimals)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setSingleStep(0.01 if decimals >= 2 else 1)
        return s

    @staticmethod
    def _method_text() -> str:
        """返回「计算口径 + 储能策略」说明文字（静态规则，供面板展示）。"""
        return ("【计算口径】有联网逐时气象时按 12 个月典型日加权成全年，"
                "否则按典型日 24h × 365；均不含逐年衰减与运维成本，"
                "为“首年”测算结果。\n"
                "【如何进主界面】光储收益不会直接并入主界面“年净收益”；"
                "请点「应用收益」，按“综合年收益 ÷ 首年发电量”折算为"
                "等效上网电价回填，主界面 IRR 才随之体现。\n"
                "【储能策略】谷时段只用网电充到 SOC 上限（低买）；"
                "峰时段只放电补负荷、不充电；平时段仅接受光伏余电充电。"
                "任意时段光伏余电都优先给电池充电，受功率/SOC/效率约束。\n"
                "【经济性】储能收益按循环寿命估可用年限与静态回本；"
                "未计电池衰减与更换成本，结果偏乐观，仅供前期参考。")

    def _parse_hours(self, text: str, default: list) -> list:
        """把「8,9,10」解析成小时列表；非法项忽略，全部非法则回退默认。"""
        try:
            parts = [int(x.strip()) for x in
                     str(text).replace("，", ",").split(",") if x.strip() != ""]
            out = sorted({h for h in parts if 0 <= h <= 23})
            return out if out else list(default)
        except Exception:
            return list(default)

    def _parse_hour_tweaks(self, text: str) -> dict:
        """解析「18=1.5,19=1.3」形式的小时微调；非法项忽略。"""
        out = {}
        for seg in str(text or "").replace("，", ",").split(","):
            seg = seg.strip()
            if not seg or "=" not in seg:
                continue
            h, _, v = seg.partition("=")
            try:
                hi = int(h.strip())
                fi = float(v.strip())
            except (TypeError, ValueError):
                continue
            if 0 <= hi <= 23 and fi > 0:
                out[hi] = fi
        return out

    def _get_load_curve(self):
        """返回 (24h 负荷 kWh 曲线, 日用电量)。

        优先级：完整 24 点自定义 > 96 点(15 分钟)自定义(自动聚合) > 模板(含整体缩放 + 小时微调)。
        """
        daily = float(self.sp_daily.value())
        txt = (self.edit_load.text() or "").strip()
        if txt and "=" not in txt:
            try:
                vals = [float(x) for x in txt.replace("，", ",").split(",")
                        if x.strip() != ""]
                if len(vals) == 24:
                    return vals, sum(vals)
                if len(vals) == 96:
                    # 15 分钟级数据：每 4 个点聚合为 1 小时（求和即该小时电量）
                    hourly = [sum(vals[i:i + 4]) for i in range(0, 96, 4)]
                    return hourly, sum(hourly)
            except Exception:
                pass
        profile = list(load_storage.LOAD_PROFILES.get(
            self.cmb_profile.currentText(),
            load_storage.LOAD_PROFILES["工商业双峰"]))
        profile = load_storage.scale_profile(profile,
                                            float(self.sp_scale.value()))
        for h, factor in self._parse_hour_tweaks(txt).items():
            profile = load_storage.blend_profile(profile, h, factor)
        return load_storage.normalize_load_profile(profile, daily), daily

    def _collect_tou(self) -> dict:
        return {
            "peak_price": float(self.sp_peak.value()),
            "flat_price": float(self.sp_flat.value()),
            "valley_price": float(self.sp_valley.value()),
            "feedin_price": float(self.sp_feedin.value()),
            "peak_hours": self._parse_hours(
                self.edit_peak_h.text(), load_storage.DEFAULT_TOU["peak_hours"]),
            "valley_hours": self._parse_hours(
                self.edit_valley_h.text(), load_storage.DEFAULT_TOU["valley_hours"]),
        }

    # ---------------- 预设用：储能配置存取 ----------------
    def collect_storage(self) -> dict:
        """导出本页全部储能与模拟参数，供预设库保存。"""
        return {
            "batt_enabled": self.chk_batt.isChecked(),
            "batt_cap": float(self.sp_batt_cap.value()),
            "batt_pw": float(self.sp_batt_pw.value()),
            "eff_c": float(self.sp_eff_c.value()),
            "eff_d": float(self.sp_eff_d.value()),
            "soc_min": float(self.sp_soc_min.value()),
            "soc_max": float(self.sp_soc_max.value()),
            "batt_cost": float(self.sp_batt_cost.value()),
            "batt_cycles": float(self.sp_batt_cycles.value()),
            "daily_kwh": float(self.sp_daily.value()),
            "load_profile": self.cmb_profile.currentText(),
            "load_custom": (self.edit_load.text() or ""),
            "load_scale": float(self.sp_scale.value()),
            **self._collect_tou(),
        }

    def apply_storage(self, st: dict):
        """把预设里的储能/模拟参数回填到本页控件（屏蔽信号避免反复触发）。"""
        if not isinstance(st, dict) or not st:
            return
        st = preset_store.sanitize_storage(st)
        spins = [
            (self.sp_batt_cap, "batt_cap"), (self.sp_batt_pw, "batt_pw"),
            (self.sp_eff_c, "eff_c"), (self.sp_eff_d, "eff_d"),
            (self.sp_soc_min, "soc_min"), (self.sp_soc_max, "soc_max"),
            (self.sp_batt_cost, "batt_cost"),
            (self.sp_batt_cycles, "batt_cycles"),
            (self.sp_daily, "daily_kwh"), (self.sp_scale, "load_scale"),
            (self.sp_peak, "peak_price"), (self.sp_flat, "flat_price"),
            (self.sp_valley, "valley_price"), (self.sp_feedin, "feedin_price"),
        ]
        widgets = [s for s, _ in spins] + [
            self.chk_batt, self.cmb_profile, self.edit_peak_h,
            self.edit_valley_h, self.edit_load]
        for wd in widgets:
            wd.blockSignals(True)
        try:
            for spin, key in spins:
                try:
                    spin.setValue(float(st[key]))
                except (KeyError, TypeError, ValueError):
                    pass
            self.chk_batt.setChecked(bool(st.get("batt_enabled", True)))
            prof = st.get("load_profile")
            if prof in load_storage.LOAD_PROFILES:
                self.cmb_profile.setCurrentText(prof)
            self.edit_peak_h.setText(",".join(str(h) for h in st["peak_hours"]))
            self.edit_valley_h.setText(",".join(str(h) for h in st["valley_hours"]))
            self.edit_load.setText(st.get("load_custom") or "")
        finally:
            for wd in widgets:
                wd.blockSignals(False)
        self._auto_ran = False

    # ---------------- 气象 ----------------
    def set_hourly_weather(self, profile):
        """接收联网逐时气象档案（12 个月典型日）；None 时退回典型日模型。"""
        self._hourly_weather = profile or None
        self._weather_months = list((profile or {}).get("months") or [])

    def _season_months(self) -> list:
        return list(self._weather_months or [])

    # ---------------- 校验 ----------------
    def _validate_storage(self) -> list:
        """校验储能参数范围与冲突，越界控件标红 + 行内红字；返回错误列表。"""
        errs = []
        cap = float(self.sp_batt_cap.value())
        pw = float(self.sp_batt_pw.value())
        ec = float(self.sp_eff_c.value())
        ed = float(self.sp_eff_d.value())
        smin = float(self.sp_soc_min.value())
        smax = float(self.sp_soc_max.value())
        bad = set()
        if self.chk_batt.isChecked():
            if not (0.5 <= ec <= 1.0):
                errs.append("充电效率需在 0.50–1.00"); bad.add("ec")
            if not (0.5 <= ed <= 1.0):
                errs.append("放电效率需在 0.50–1.00"); bad.add("ed")
            if not (0.0 <= smin <= 1.0):
                errs.append("SOC 下限需在 0–1"); bad.add("smin")
            if not (0.0 <= smax <= 1.0):
                errs.append("SOC 上限需在 0–1"); bad.add("smax")
            if smin >= smax:
                errs.append("SOC 下限必须小于 SOC 上限")
                bad.update(("smin", "smax"))
            if cap > 0 and pw > 0 and pw > cap:
                errs.append(
                    f"功率 {pw:.0f} kW 大于容量 {cap:.0f} kWh（倍率 >1C），请确认")
                bad.add("pw")
        red = "border:1px solid #ef4444;border-radius:3px;"
        widgets = {"cap": self.sp_batt_cap, "pw": self.sp_batt_pw,
                   "ec": self.sp_eff_c, "ed": self.sp_eff_d,
                   "smin": self.sp_soc_min, "smax": self.sp_soc_max}
        for key, wd in widgets.items():
            wd.setStyleSheet(red if key in bad else "")
        if errs:
            self.lbl_batt_err.setText("；".join(errs))
            self.lbl_batt_err.setVisible(True)
        else:
            self.lbl_batt_err.setVisible(False)
        return errs

    def _collect_advisories(self) -> list:
        """收集「口径提示」（不阻断计算，仅提醒可能失真/不合理的输入组合）。"""
        adv = []
        try:
            p = self.owner.collect()
        except Exception:
            return adv
        cap = float(p.get("capacity") or 0.0)
        inv = float(self.sp_inv_kw.value())
        # 1) 容配比极端
        ratio = solar_model.dc_ac_ratio(cap, inv)
        if ratio is not None and (ratio > 2.0 or ratio < 0.6):
            adv.append(f"容配比 {ratio:.2f} 偏离常见区间（1.0–1.6），限发或逆变器浪费可能较大，请复核")
        # 2) 峰谷价差过小（储能套利意义不大）
        if self.chk_batt.isChecked():
            peak = float(self.sp_peak.value())
            valley = float(self.sp_valley.value())
            if peak - valley < 0.2:
                adv.append(f"峰谷价差仅 {peak - valley:.2f} 元/kWh，储能套利空间很小，收益可能被高估")
            # 3) 电池容量严重超出日负荷
            daily = float(self.sp_daily.value())
            batt = float(self.sp_batt_cap.value())
            if daily > 0 and batt > daily * 3:
                adv.append(f"电池容量 {batt:.0f} kWh 已超日用电量 {daily:.0f} kWh 的 3 倍，配置可能偏大")
        # 4) 等效小时偏离资源区常见范围（主参数）
        hours = float(p.get("hours") or 0.0)
        if hours and not (900 <= hours <= 1800):
            adv.append(f"等效满发小时 {hours:.0f}h 超出常见资源区范围（900–1800h），请核对是否为本地区年值")
        return adv

    def _refresh_dcac(self):
        """刷新容配比显示（DC/AC = 组件容量 ÷ 逆变器额定功率）。"""
        try:
            cap = float(self.owner.collect().get("capacity") or 0.0)
        except Exception:
            cap = 0.0
        inv = float(self.sp_inv_kw.value())
        ratio = solar_model.dc_ac_ratio(cap, inv)
        if ratio is None:
            self.lbl_dcac.setText("—（未设逆变器功率）")
            self.lbl_dcac.setStyleSheet("font-size:11px;color:#94a3b8;")
            return
        if ratio > 1.6:
            color, tip = "#f59e0b", "偏高，限发会明显增加"
        elif ratio < 1.0:
            color, tip = "#f59e0b", "偏低，逆变器容量有浪费"
        else:
            color, tip = "#10b981", "区间合理"
        self.lbl_dcac.setText(f"{ratio:.2f}（{tip}）")
        self.lbl_dcac.setStyleSheet(f"font-size:11px;color:{color};")
        yr = getattr(self, "_months_result", None)
        if yr and yr.get("source") == "months":
            try:
                clip = float(yr.get("clip_kwh") or 0.0)
                pct = float(yr.get("clipping_ratio") or 0.0) * 100
                self.lbl_dcac.setToolTip(
                    f"容配比 {ratio:.2f}（铭牌容量 ÷ 逆变器功率）\n"
                    f"实测年发电 {yr.get('pv_year_kwh', 0):,.0f} kWh，"
                    f"其中限发 {clip:,.0f} kWh（{pct:.2f}%）\n"
                    "铭牌比值 >1 不一定真削峰：实际出力受辐照与温度折损限制")
            except Exception:
                pass

    # ---------------- 主流程 ----------------
    def maybe_auto_run(self):
        if not self._auto_ran:
            self._auto_ran = True
            self.run()

    def run(self):
        """按当前参数执行一次光储模拟（同步，计算量很小）。"""
        try:
            errs = self._validate_storage()
            if errs:
                self.lbl_summary.setText("储能参数有误：" + "；".join(errs))
                return
            # 口径提示（软提示，不阻断）
            try:
                advisories = self._collect_advisories()
            except Exception:
                advisories = []
            if advisories:
                self.lbl_advisory.setText("⚠ 口径提示：" + "；".join(advisories))
                self.lbl_advisory.setVisible(True)
            else:
                self.lbl_advisory.setVisible(False)
            p = self.owner.collect()
            load, daily = self._get_load_curve()
            tou = self._collect_tou()
            price = load_storage.hourly_price_curve(tou)
            enabled = self.chk_batt.isChecked()
            inv_kw = float(self.sp_inv_kw.value())
            noct = float(self.sp_noct.value())
            tcoef = float(self.sp_temp_coeff.value())
            soiling = float(self.sp_soiling.value()) / 100.0
            cap_b = float(self.sp_batt_cap.value())
            pw_b = float(self.sp_batt_pw.value())
            ec = float(self.sp_eff_c.value())
            ed = float(self.sp_eff_d.value())
            smin = float(self.sp_soc_min.value())
            smax = float(self.sp_soc_max.value())
            profile = load_storage.LOAD_PROFILES.get(
                self.cmb_profile.currentText(),
                load_storage.LOAD_PROFILES["工商业双峰"])
            months = self._season_months()

            if months:
                yr = load_storage.simulate_months(
                    months, daily, profile, cap_b, pw_b, ec, ed, smin, smax,
                    enabled, tou, float(p["capacity"]), noct, tcoef,
                    inv_kw, soiling, "tou", float(p["pr"]))
                yr0 = load_storage.simulate_months(
                    months, daily, profile, cap_b, pw_b, ec, ed, smin, smax,
                    False, tou, float(p["capacity"]), noct, tcoef,
                    inv_kw, soiling, "tou", float(p["pr"]))
                self._day_result = yr["months_detail"][0]["day"]
                self._months_result = yr
                pv_daily = yr["pv_year_kwh"] / 365.0
            else:
                pv = load_storage.solar_daily_curve(
                    float(p["capacity"]), float(p["hours"]), float(p["pr"]))
                # 连续 365 天模拟并结转 SOC（此前是「每天满电起算 ×365」，
                # 实测会高估储能年套利收益约 25%）。_day_result 仍取第 1 天供画曲线。
                day = load_storage.simulate_day(
                    load, pv, price, cap_b, pw_b, ec, ed, smin, smax,
                    enabled, tou)
                self._day_result = day
                self._months_result = None
                yr = load_storage.annualize_days(
                    load, pv, price, cap_b, pw_b, ec, ed, smin, smax,
                    enabled, tou, "tou")
                yr0 = load_storage.annualize_days(
                    load, pv, price, cap_b, pw_b, ec, ed, smin, smax,
                    False, tou, "tou")
                pv_daily = sum(pv)

            batt_income = yr["arbitrage"] - yr0["arbitrage"]
            eco = load_storage.battery_economics(
                cap_b, yr["discharge"], batt_income,
                float(self.sp_batt_cost.value()),
                float(self.sp_batt_cycles.value()))
            self._render_summary(yr, daily, pv_daily, enabled)
            self._render_batt_eco(batt_income, eco, enabled)
            self._batt_income = batt_income
            self._eco = eco

            # 系统损失拆解（与实算对账：末值应等于 yr['pv_year_kwh']）
            theory = yr.get("theoretical_kwh")
            if theory is None or theory <= 0:
                theory = (float(p["capacity"]) * float(p["hours"])
                          * float(p["pr"]))
            tf = 1.0
            if months and theory > 0:
                tf = max(0.0, 1.0 - float(yr.get("temp_loss_kwh") or 0.0) / theory)
            # PR 作为「系统效率」一项扣减（1-PR），灰尘用用户输入值；
            # 线损/逆变器/失配/可用率已含在 PR 内，对账模式下不再重复扣。
            self._waterfall = solar_model.loss_waterfall(
                theory, temp_factor=tf,
                clipping_ratio=float(yr.get("clipping_ratio") or 0.0),
                losses={"pr": max(0.0, 1.0 - float(p["pr"])),
                        "soiling": max(0.0, min(1.0, soiling))},
                system_loss=True)

            # 核心对比（纯光伏 vs 加储能）
            if months:
                self._compare = self._compare_from_months(
                    months, p, daily, tou, profile, cap_b, pw_b, ec, ed,
                    smin, smax, noct, tcoef, inv_kw, soiling)
            else:
                pv = load_storage.solar_daily_curve(
                    float(p["capacity"]), float(p["hours"]), float(p["pr"]))
                self._compare = load_storage.compare_pv_vs_storage(
                    p, load, pv, price, tou, cap_b, pw_b, ec, ed, smin, smax,
                    float(self.sp_batt_cost.value()),
                    float(self.sp_batt_cycles.value()))
            self._render_compare(self._compare, enabled)

            # 三策略并排对比
            try:
                if months:
                    months_cmp = months
                else:
                    # 回退：把典型日发电量反推成等效辐照，并复制 12 个月
                    cap0 = max(1e-9, float(p["capacity"]))
                    pv0 = load_storage.solar_daily_curve(
                        float(p["capacity"]), float(p["hours"]),
                        float(p["pr"]))
                    irr0 = [v / cap0 * 1000.0 for v in pv0]
                    months_cmp = [
                        {"month": m, "label": f"{m}月",
                         "irradiance": list(irr0),
                         "temp": [25.0] * 24, "wind": [0.0] * 24}
                        for m in range(1, 13)]
                self._strategies = load_storage.compare_strategies(
                    p, months_cmp, daily, profile, tou, cap_b, pw_b, ec, ed,
                    smin, smax, float(p["capacity"]), noct, tcoef, inv_kw,
                    soiling, float(self.sp_batt_cost.value()),
                    float(self.sp_batt_cycles.value()), float(p["pr"]))
                self._render_strategy_table()
            except Exception:
                self._strategies = None

            if months:
                self._draw_season_curves(yr)
            else:
                self._draw_curves(self._day_result)
            self._refresh_dcac()
        except Exception as e:
            self.lbl_summary.setText(f"测算失败：{e}")
            try:
                applog.log_exception(None, "光储模拟失败")
            except Exception:
                pass

    def _compare_from_months(self, months, p, daily, tou, profile, cap_b,
                             pw_b, ec, ed, smin, smax, noct, tcoef,
                             inv_kw, soiling):
        """季节口径下的「纯光伏 vs 加储能」对比（复用统一 IRR 入口）。"""
        y_pv = load_storage.simulate_months(
            months, daily, profile, cap_b, pw_b, ec, ed, smin, smax, False,
            tou, float(p["capacity"]), noct, tcoef, inv_kw, soiling, "tou",
            float(p["pr"]))
        y_bt = load_storage.simulate_months(
            months, daily, profile, cap_b, pw_b, ec, ed, smin, smax, True,
            tou, float(p["capacity"]), noct, tcoef, inv_kw, soiling, "tou",
            float(p["pr"]))
        return load_storage._compare_payload(
            p, y_pv, y_bt, cap_b * float(self.sp_batt_cost.value()))

    # ---------------- 渲染 ----------------
    def _render_summary(self, yr, daily, pv_daily, enabled):
        f = lambda v: f"{v:,.0f}"
        src = ("季节/逐时气象（联网）" if yr.get("source") == "months"
               else "典型日 × 365（未联网）")
        txt = (
            f"口径：{src}\n"
            f"日负荷 {daily:,.0f} kWh · 日均光伏 {pv_daily:,.0f} kWh"
            + ("" if enabled else "（储能未启用）") + "\n"
            f"— 年化 —  自发自用 {f(yr['self_use'])} kWh · "
            f"余电上网 {f(yr['export'])} kWh · "
            f"电网购电 {f(yr['grid_import'])} kWh\n"
            f"储能充 {f(yr['charge'])} / 放 {f(yr['discharge'])} kWh · "
            f"充放损耗 {f(yr['loss'])} kWh\n"
            f"年电费节省 {f(yr['saving'])} 元 · "
            f"上网收益 {f(yr['feedin_income'])} 元 · "
            f"综合套利收益 {f(yr['arbitrage'])} 元")
        if yr.get("source") == "months":
            txt += (f"\n年发电 {f(yr.get('pv_year_kwh', 0))} kWh · "
                    f"温度损失 {f(yr.get('temp_loss_kwh', 0))} kWh · "
                    f"限发 {f(yr.get('clip_kwh', 0))} kWh"
                    f"（{(yr.get('clipping_ratio') or 0) * 100:.2f}%）")
            # 温度折损快速提示：全年辐照加权折损%，并给出最热月均温（夏季折损更高）
            theory = float(yr.get("theoretical_kwh") or 0.0)
            tloss = float(yr.get("temp_loss_kwh") or 0.0)
            details = yr.get("months_detail") or []
            hot = max(details, key=lambda d: d.get("avg_temp") or -99) if details else None
            parts = []
            if theory > 0:
                parts.append(f"全年温度折损约 {tloss / theory * 100:.1f}%")
            if hot is not None:
                parts.append(f"最热月 {hot.get('label', '')} 均温 "
                             f"{hot.get('avg_temp', 0):.1f}℃（夏季折损更高）")
            if parts:
                txt += "\n— 温度折损 —  " + "；".join(parts)
        self.lbl_summary.setText(txt)

    def _render_batt_eco(self, batt_income, eco, enabled):
        if not enabled:
            self.lbl_batt_eco.setText("储能未启用：本页仅为光伏自用/上网测算。")
            return
        f = lambda v: f"{v:,.0f}"
        inv = eco.get("investment", 0.0)
        cyc = eco.get("annual_cycles")
        life = eco.get("life_years")
        pb = eco.get("payback_years")
        cyc_txt = "—" if not cyc else f"{cyc:,.0f} 次/年"
        life_txt = "—（年放电量为 0）" if not life else f"{life:,.1f} 年"
        pb_txt = "无法回本" if not pb else f"{pb:,.1f} 年"
        head = (f"首年储能收益 {f(batt_income)} 元  ·  "
                f"电池投资 {f(inv)} 元  ·  年等效循环 {cyc_txt}\n"
                f"电池可用年限 {life_txt}  ·  储能静态回本 {pb_txt}")
        tail = "（未计电池衰减与更换成本，收益偏乐观，仅供前期参考）"
        self.lbl_batt_eco.setText(head + "\n" + tail)

    def _render_compare(self, cmp, enabled):
        f = lambda v: f"{v:,.0f}"
        gain = cmp["income_gain"]
        pv_irr, bt_irr = cmp["pv_irr_pct"], cmp["batt_irr_pct"]
        irr_txt = ("IRR 无法对比" if (pv_irr is None or bt_irr is None)
                   else f"IRR {pv_irr:.1f}% → {bt_irr:.1f}%"
                        f"（{cmp['irr_gain_pt']:+.1f} pt）")
        pb = cmp["extra_payback_years"]
        pb_txt = "无法回本" if pb is None else f"{pb:,.1f} 年"
        arrow = "↑" if gain > 0 else ("↓" if gain < 0 else "→")
        head = (f"【纯光伏 vs 加储能】年综合收益 {f(cmp['pv_income'])} → "
                f"{f(cmp['batt_income'])} 元（{arrow}{f(abs(gain))} 元/年）")
        body = (f"　{irr_txt}　·　多花电池投资 {f(cmp['extra_investment'])} 元，"
                f"靠收益增量回本 {pb_txt}")
        extra = (f"余电上网 {f(cmp['pv_export'])} → {f(cmp['batt_export'])} kWh/年"
                 f"（自用 {f(cmp['pv_self_use'])} → {f(cmp['batt_self_use'])}）")
        warn = ""
        if pv_irr is not None and bt_irr is not None and cmp["irr_gain_pt"] < 0:
            warn = ("\n⚠ 加储能提高了绝对收益，但投资增幅更大，"
                    "整体 IRR 反而下降——是否加储能取决于你的目标收益率。")
        txt = head + "\n" + body + "\n" + extra + warn
        if not enabled:
            txt = ("【未启用储能】下方对比按“加储能为参照”计算，"
                   "勾选「启用储能」可查看实际差异。\n" + txt)
        self.lbl_compare.setText(txt)

    def _render_strategy_table(self):
        """渲染三策略并排对比（用表格而非等宽长文本，避免撑宽窗口）。"""
        rows = getattr(self, "_strategies", None) or []
        t = getattr(self, "tbl_strategies", None)
        if t is None:
            return
        if not rows:
            t.setRowCount(0)
            return
        headers = ["方案", "年收益(元)", "较纯光伏", "上网(kWh)",
                   "循环/年", "投资(元)", "回本(年)", "IRR"]
        base = rows[0]
        t.setColumnCount(len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            pb = "无法回本" if not r.get("payback") else f"{r['payback']:.1f}"
            irr = "—" if r.get("irr_pct") is None else f"{r['irr_pct']:.1f}%"
            delta = "—" if r is base else f"{r['income'] - base['income']:+,.0f}"
            cells = [r["label"], f"{r['income']:,.0f}", delta,
                     f"{r['export']:,.0f}", f"{r['cycles']:,.0f}",
                     f"{r['invest']:,.0f}", pb, irr]
            for j, val in enumerate(cells):
                item = QTableWidgetItem(str(val))
                item.setTextAlignment(Qt.AlignVCenter | (
                    Qt.AlignLeft if j == 0 else Qt.AlignRight))
                t.setItem(i, j, item)
        t.resizeColumnsToContents()
        for j in range(t.columnCount()):
            if t.columnWidth(j) > 150:
                t.setColumnWidth(j, 150)
        t.resizeRowsToContents()
        self._apply_strategy_table_theme()

    def _apply_strategy_table_theme(self):
        """让三策略对比表跟随深浅主题。"""
        t = getattr(self, "tbl_strategies", None)
        if t is None:
            return
        dark = bool(getattr(self.owner, "dark_mode", False))
        bg = "#252526" if dark else "#ffffff"
        fg = "#e8e8e8" if dark else "#1e293b"
        border = "#3c3c3c" if dark else "#e5e7eb"
        head_bg = "#2a2a2a" if dark else "#f1f5f9"
        head_fg = "#c8c8c8" if dark else "#475569"
        t.setStyleSheet(
            f"QTableWidget{{background:{bg};color:{fg};"
            f"gridline-color:{border};border:1px solid {border};"
            f"border-radius:4px;}}"
            f"QHeaderView::section{{background:{head_bg};color:{head_fg};"
            f"border:none;padding:4px 6px;font-weight:600;}}"
            f"QTableWidget::item{{padding:3px 6px;}}")

    # ---------------- 图表 ----------------
    def _draw_placeholder(self):
        from charts import _palette
        c = _palette(self.dark)
        self.fig.set_facecolor(c["bg"])
        for ax in (self.ax, self.ax_b, self.ax_b2):
            ax.clear()
            ax.set_facecolor(c["bg"])
            ax.set_xticks([]); ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_visible(False)
        self.ax.text(0.5, 0.5, "等待测算…", transform=self.ax.transAxes,
                     ha="center", va="center", color=c["text"], fontsize=13,
                     alpha=0.85)
        self.canvas.draw()

    def refresh_theme(self):
        self.dark = bool(getattr(self.owner, "dark_mode", False))
        self._redraw_chart_view()
        self._apply_strategy_table_theme()

    def _redraw_chart_view(self):
        mode = "curves"
        try:
            mode = self.cmb_chart.currentData() or "curves"
        except Exception:
            pass
        if mode == "loss" and self._waterfall:
            self._draw_loss_panel(self._waterfall)
            return
        months = self._season_months()
        if months and self._months_result:
            self._draw_season_curves(self._months_result)
        elif self._day_result is not None:
            self._draw_curves(self._day_result)
        else:
            self._draw_placeholder()

    def _style_ax(self, ax, c):
        for sp in ax.spines.values():
            sp.set_color(c["spine"])
        ax.tick_params(colors=c["text"], labelsize=9)
        ax.xaxis.label.set_color(c["label"])
        ax.yaxis.label.set_color(c["label"])
        ax.title.set_color(c["title"])
        ax.set_axisbelow(True)

    def _draw_loss_panel(self, wf):
        """画系统损失拆解瀑布图（理论发电 → 各项扣减 → 实际可用）。"""
        from charts import _palette
        c = _palette(self.dark)
        self.fig.set_facecolor(c["bg"])
        for ax in (self.ax, self.ax_b, self.ax_b2):
            ax.clear(); ax.set_facecolor(c["bg"])
        self.ax_b2.set_visible(False)
        a, b = self.ax, self.ax_b

        steps = wf.get("steps") or []
        labels = ["理论发电"] + [s["label"] for s in steps] + ["实际可用"]
        start = wf.get("initial_kwh", 0.0)
        remain = start
        bottoms, heights, colors = [0.0], [start], ["#60a5fa"]
        for s in steps:
            remain -= s["loss_kwh"]
            bottoms.append(remain)
            heights.append(s["loss_kwh"])
            colors.append("#f87171")
        bottoms.append(0.0)
        heights.append(max(0.0, remain))
        colors.append("#10b981")
        xs = list(range(len(labels)))
        a.bar(xs, heights, bottom=bottoms, color=colors,
              edgecolor=c["bg"], alpha=0.9, width=0.65)
        for x, (bt, ht) in enumerate(zip(bottoms, heights)):
            a.text(x, bt + ht * 1.02 + start * 0.004,
                   f"{ht:,.0f}" if ht > 0 else "0",
                   ha="center", va="bottom", fontsize=7, color=c["text"])
        a.set_xticks(xs)
        a.set_xticklabels(labels, rotation=30, ha="right", fontsize=8)
        a.set_ylabel("电量 (kWh)")
        a.set_title(f"系统损失拆解：{start:,.0f} → {max(0.0, remain):,.0f} kWh"
                    f"（总损失 {wf.get('total_loss_pct', 0) * 100:.1f}%）",
                    fontsize=10)
        a.grid(axis="y", color=c["grid"], linewidth=0.8)
        self._style_ax(a, c)

        if steps:
            order = sorted(steps, key=lambda s: s["loss_kwh"], reverse=True)
            names = [s["label"] for s in order]
            pcts = [s["pct"] * 100 for s in order]
            ypos = list(range(len(names)))
            b.barh(ypos, pcts, color="#f87171", alpha=0.85)
            b.set_yticks(ypos)
            b.set_yticklabels(names, fontsize=9)
            b.invert_yaxis()
            b.set_xlabel("损失比例 (%)")
            b.set_title("各项损失占比（按损失电量排序）", fontsize=10)
            b.grid(axis="x", color=c["grid"], linewidth=0.8)
            self._style_ax(b, c)
            for y, pv in zip(ypos, pcts):
                b.text(pv, y, f" {pv:.1f}%", va="center", fontsize=8,
                       color=c["text"])
        self.canvas.draw()

    def _draw_season_curves(self, yr):
        """季节口径：上=逐月日均光伏与月收益，下=所选月典型日功率流。"""
        from charts import _palette
        c = _palette(self.dark)
        self.fig.set_facecolor(c["bg"])
        months = yr.get("months_detail") or []
        self.ax_b2.set_visible(False)
        a, b = self.ax, self.ax_b
        a.clear(); a.set_facecolor(c["bg"])
        b.clear(); b.set_facecolor(c["bg"])

        if months:
            labels = [m["label"] for m in months]
            pvd = [m["pv_daily"] for m in months]
            arb = [m["annual"]["arbitrage"] / 1000.0 for m in months]
            xs = list(range(len(months)))
            a.bar(xs, pvd, color="#fbbf24", alpha=0.75, width=0.6,
                  label="日均光伏 (kWh)")
            a.set_xticks(xs)
            a.set_xticklabels(labels, fontsize=8)
            a.set_ylabel("日均光伏 (kWh)")
            a.set_title("12 个月典型日：日均光伏出力与月收益", fontsize=10)
            a.grid(axis="y", color=c["grid"], linewidth=0.8)
            self._style_ax(a, c)
            a2 = a.twinx()
            a2.plot(xs, arb, color=c["line"], marker="o", linewidth=1.8,
                    label="月综合收益 (千元)")
            a2.set_ylabel("月收益 (千元)")
            a2.tick_params(colors=c["text"], labelsize=9)
            a2.yaxis.label.set_color(c["label"])
            for sp in a2.spines.values():
                sp.set_color(c["spine"])
            h1, l1 = a.get_legend_handles_labels()
            h2, l2 = a2.get_legend_handles_labels()
            leg = a.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=8)
            if leg is not None:
                leg.get_frame().set_facecolor(c["bg"])
                leg.get_frame().set_edgecolor(c["spine"])
                for t in leg.get_texts():
                    t.set_color(c["text"])

        pick = months[0] if months else None
        try:
            idx = max(0, min(len(months) - 1, int(self.sp_month.value()) - 1))
            pick = months[idx] if months else None
        except Exception:
            pass
        if pick:
            traj = pick["day"]["traj"]
            hours = list(range(24))
            b.fill_between(hours, traj["pv"], color="#fbbf24", alpha=0.55,
                           label="光伏")
            b.plot(hours, traj["load"], color=c["line"], linewidth=1.8,
                   label="负荷")
            b.bar(hours, traj["grid_import"], color="#94a3b8", alpha=0.5,
                  width=0.7, label="购电")
            b.set_xticks(range(0, 24, 2))
            b.set_xlim(-0.5, 23.5)
            b.set_xlabel("小时")
            b.set_ylabel("功率 (kWh)")
            b.set_title(f"{pick['label']}典型日：功率流", fontsize=10)
            b.grid(axis="y", color=c["grid"], linewidth=0.8)
            self._style_ax(b, c)
            leg = b.legend(loc="upper left", fontsize=8, ncol=3)
            if leg is not None:
                leg.get_frame().set_facecolor(c["bg"])
                leg.get_frame().set_edgecolor(c["spine"])
                for t in leg.get_texts():
                    t.set_color(c["text"])
        self.canvas.draw()

    def _draw_curves(self, day):
        """典型日口径：上=功率流，下=储能充放 + SOC。"""
        from charts import _palette
        c = _palette(self.dark)
        traj = day["traj"]
        hours = list(range(24))
        pv, load = traj["pv"], traj["load"]
        grid, export = traj["grid_import"], traj["export"]
        chg, dis = traj["batt_charge"], traj["batt_discharge"]
        soc = traj["soc"]
        self.fig.set_facecolor(c["bg"])
        a = self.ax
        a.clear(); a.set_facecolor(c["bg"])
        a.fill_between(hours, pv, color="#fbbf24", alpha=0.55, label="光伏出力")
        a.plot(hours, load, color=c["line"], linewidth=2.0, label="负荷")
        a.bar(hours, grid, color="#94a3b8", alpha=0.55, width=0.7, label="电网购电")
        a.plot(hours, export, color="#f87171", linewidth=1.2, linestyle=":",
               label="余电上网")
        a.set_ylabel("功率 (kWh)")
        a.set_title("24h 功率流：负荷 / 光伏 / 购电 / 上网", fontsize=10)
        a.set_xticks(range(0, 24, 2))
        a.set_xlim(-0.5, 23.5)
        a.grid(axis="y", color=c["grid"], linewidth=0.8)
        self._style_ax(a, c)
        leg = a.legend(loc="upper left", fontsize=8, framealpha=0.85, ncol=2)
        if leg is not None:
            leg.get_frame().set_facecolor(c["bg"])
            leg.get_frame().set_edgecolor(c["spine"])
            for t in leg.get_texts():
                t.set_color(c["text"])

        b = self.ax_b
        b.clear(); b.set_facecolor(c["bg"])
        b.bar(hours, chg, color="#38bdf8", alpha=0.75, width=0.7, label="充电")
        b.bar(hours, [-v for v in dis], color="#10b981", alpha=0.75, width=0.7,
              label="放电")
        b.axhline(0, color=c["zero"], linewidth=0.8)
        b.set_xlabel("小时")
        b.set_ylabel("充放电 (kWh)")
        b.set_title("24h 储能充放电与 SOC", fontsize=10)
        b.set_xticks(range(0, 24, 2))
        b.set_xlim(-0.5, 23.5)
        b.grid(axis="y", color=c["grid"], linewidth=0.8)
        self._style_ax(b, c)
        self.ax_b2.set_visible(True)
        b2 = self.ax_b2
        b2.clear(); b2.set_facecolor(c["bg"])
        b2.plot(hours, [s * 100 for s in soc], color="#a855f7",
                linewidth=1.6, linestyle="--", label="SOC(%)")
        b2.set_ylabel("SOC (%)")
        b2.set_ylim(0, 105)
        b2.tick_params(colors=c["text"], labelsize=9)
        b2.yaxis.label.set_color(c["label"])
        for sp in b2.spines.values():
            sp.set_color(c["spine"])
        l1, lab1 = b.get_legend_handles_labels()
        l2, lab2 = b2.get_legend_handles_labels()
        leg2 = b.legend(l1 + l2, lab1 + lab2, loc="upper left", fontsize=8,
                        framealpha=0.85, ncol=3)
        if leg2 is not None:
            leg2.get_frame().set_facecolor(c["bg"])
            leg2.get_frame().set_edgecolor(c["spine"])
            for t in leg2.get_texts():
                t.set_color(c["text"])
        self.canvas.draw()

    # ---------------- 应用收益 / 导出 ----------------
    def _apply_income(self):
        """把光储综合年收益折算为「等效综合电价」写回主界面上网电价。"""
        if self._day_result is None:
            self.owner._toast("请先完成一次光储测算，再应用收益", 3000)
            return
        if (getattr(self.owner, "chk_lock_price", None) is not None
                and self.owner.chk_lock_price.isChecked()):
            self.owner._toast("上网电价已锁定，请先解除锁定再应用收益", 3000)
            return
        if self._months_result:
            yr = self._months_result
        else:
            yr = load_storage.annualize(self._day_result)
        p = self.owner.collect()
        first_gen = float(p["capacity"]) * float(p["hours"]) * float(p["pr"])
        if first_gen <= 0:
            self.owner._toast("首年发电量为 0，无法折算等效电价", 3000)
            return
        equiv = round(yr["arbitrage"] / first_gen, 2)
        cap = float(self.owner.price.maximum())
        cur = float(self.owner.price.value())
        if equiv > cap:
            self.owner._toast(
                f"等效电价 {equiv:.2f} 元/kWh 超出可填上限 {cap:.2f}，未应用；"
                f"请手动到主界面调整上网电价", 5000)
            return
        ok = QMessageBox.question(
            self, "确认应用收益",
            f"将把主界面上网电价由 {cur:.2f} 元/kWh 改为 {equiv:.2f} 元/kWh。\n"
            f"该值 = 光储综合年收益 {yr['arbitrage']:,.0f} 元 ÷ 首年发电量 "
            f"{first_gen:,.0f} kWh，作为“等效综合电价”回填。\n是否继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ok != QMessageBox.Yes:
            return
        self.owner.price.blockSignals(True)
        try:
            self.owner.price.setValue(
                max(float(self.owner.price.minimum()), equiv))
        finally:
            self.owner.price.blockSignals(False)
        self.owner.on_calc()
        self.owner._toast(
            f"已应用等效综合电价 {equiv:.2f} 元/kWh（综合年收益 "
            f"{yr['arbitrage']:,.0f} 元）", 5000)

    def _export_csv(self):
        """导出 24h 能量流明细 + 年化汇总（含储能经济性）为 CSV。"""
        if self._day_result is None:
            QMessageBox.information(self, "暂无结果", "请先完成一次测算再导出。")
            return
        from PySide6.QtWidgets import QFileDialog
        import csv
        path, _ = QFileDialog.getSaveFileName(
            self, "导出光储明细", "光储模拟明细.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            day = self._day_result
            traj = day["traj"]
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["小时", "负荷(kWh)", "光伏(kWh)", "自发自用(kWh)",
                            "储能充电(kWh)", "储能放电(kWh)", "电网购电(kWh)",
                            "余电上网(kWh)", "SOC(%)"])
                for h in range(24):
                    w.writerow([
                        h, round(traj["load"][h], 3), round(traj["pv"][h], 3),
                        round(traj["pv_self_use"][h], 3),
                        round(traj["batt_charge"][h], 3),
                        round(traj["batt_discharge"][h], 3),
                        round(traj["grid_import"][h], 3),
                        round(traj["export"][h], 3),
                        round(traj["soc"][h] * 100, 2)])
                w.writerow([])
                w.writerow(["年化汇总", "值"])
                yr = (self._months_result
                      if self._months_result else load_storage.annualize(day))
                w.writerow(["口径", "季节/逐时" if self._months_result
                            else "典型日×365"])
                for k, lab in (("self_use", "自发自用(kWh)"),
                               ("export", "余电上网(kWh)"),
                               ("grid_import", "电网购电(kWh)"),
                               ("charge", "储能充电(kWh)"),
                               ("discharge", "储能放电(kWh)"),
                               ("loss", "充放损耗(kWh)"),
                               ("saving", "年电费节省(元)"),
                               ("feedin_income", "上网收益(元)"),
                               ("arbitrage", "综合套利收益(元)")):
                    w.writerow([lab, round(float(yr.get(k, 0.0)), 1)])
                if self._months_result:
                    w.writerow(["年发电(kWh)",
                                round(float(yr.get("pv_year_kwh", 0)), 1)])
                    w.writerow(["温度损失(kWh)",
                                round(float(yr.get("temp_loss_kwh", 0)), 1)])
                    w.writerow(["限发(kWh)",
                                round(float(yr.get("clip_kwh", 0)), 1)])
                eco = getattr(self, "_eco", None)
                batt_income = getattr(self, "_batt_income", None)
                if eco and self.chk_batt.isChecked():
                    w.writerow(["首年储能收益(元)",
                                round(batt_income or 0.0, 1)])
                    w.writerow(["电池投资(元)",
                                round(eco.get("investment", 0.0), 1)])
                    w.writerow(["年等效循环(次)",
                                round(eco.get("annual_cycles") or 0.0, 1)])
                    life = eco.get("life_years")
                    w.writerow(["电池可用年限(年)",
                                "—" if life is None else round(life, 1)])
                    pb = eco.get("payback_years")
                    w.writerow(["储能静态回本(年)",
                                "无法回本" if pb is None else round(pb, 1)])
            self.owner._toast(f"已导出：{path}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def _save_png(self):
        """把当前 24h 曲线图保存为 PNG。"""
        if self._day_result is None:
            QMessageBox.information(self, "暂无结果", "请先完成一次测算再保存图片。")
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "保存曲线图", "光储24h曲线.png", "PNG (*.png)")
        if not path:
            return
        try:
            self.fig.savefig(path, dpi=130)
            self.owner._toast(f"图片已保存：{path}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))

def main():
    app = QApplication(sys.argv)
    # 工程日志：与 projects.db / draft.json 同级，便于排查崩溃与联网问题
    _log = None
    try:
        applog.setup_logging(Path(DB_PATH).parent / "app.log")
        _log = applog.get_logger()
        applog.install_excepthook(_log)
        _log.info("启动 v%s", APP_VERSION)
    except Exception:
        _log = None
    try:
        w = MainWindow()
        w.show()
        _rc = app.exec()
        if _log:
            _log.info("正常退出")
    except Exception:
        try:
            applog.log_exception(_log, "主循环异常")
        except Exception:
            pass
        raise
    sys.exit(_rc)


if __name__ == "__main__":
    main()
