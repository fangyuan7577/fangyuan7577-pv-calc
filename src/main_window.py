import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFormLayout, QDoubleSpinBox,
    QLineEdit, QPushButton, QVBoxLayout, QHBoxLayout, QTextEdit,
    QGroupBox, QSizePolicy, QListWidget, QListWidgetItem, QMessageBox,
    QFileDialog, QSplitter, QMenuBar, QStatusBar,
)
from PySide6.QtCore import Qt

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from calculator import (
    yearly_generation, yearly_net_income, static_payback,
    calculate_irr, cumulative_cashflow,
)
from validators import validate_inputs
from font_setup import setup_chinese_font
from charts import draw_generation_chart, draw_cashflow_chart
from storage import (
    save_project, list_projects, load_project, delete_project, DB_PATH,
)
from report_generator import export_csv, export_html


class MainWindow(QMainWindow):
    def __init__(self, db_path: Path | str | None = None):
        super().__init__()
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.setWindowTitle("光伏项目收益测算器 v1.0")
        self.resize(1300, 850)

        setup_chinese_font()
        self._setup_style()
        self._setup_menubar()

        # 使用 QSplitter 支持拖拽调整左右比例
        splitter = QSplitter(Qt.Horizontal)
        self.setCentralWidget(splitter)

        # ---------- 左侧：表单 + 按钮 + 历史列表 ----------
        left_widget = QWidget()
        left = QVBoxLayout(left_widget)
        left.setContentsMargins(10, 10, 10, 10)

        form_group = QGroupBox("项目参数")
        self.form = QFormLayout(form_group)
        self.form.setLabelAlignment(Qt.AlignRight)
        self.form.setSpacing(8)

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

        left.addWidget(form_group)

        # 计算按钮（加入 QSS 强调）
        calc_row = QHBoxLayout()
        self.btn_calc = QPushButton("立即计算")
        self.btn_calc.setObjectName("btnCalc")
        self.btn_calc.clicked.connect(self.on_calc)
        self.btn_reset = QPushButton("恢复默认")
        self.btn_reset.clicked.connect(self.on_reset)
        calc_row.addWidget(self.btn_calc)
        calc_row.addWidget(self.btn_reset)
        left.addLayout(calc_row)

        # 历史记录
        hist_group = QGroupBox("历史项目")
        hist_layout = QVBoxLayout(hist_group)
        self.hist_list = QListWidget()
        hist_layout.addWidget(self.hist_list)
        
        hist_btn_row = QHBoxLayout()
        self.btn_save = QPushButton("保存")
        self.btn_save.clicked.connect(self.on_save)
        self.btn_load = QPushButton("加载")
        self.btn_load.clicked.connect(self.on_load)
        self.btn_delete = QPushButton("删除")
        self.btn_delete.clicked.connect(self.on_delete)
        hist_btn_row.addWidget(self.btn_save)
        hist_btn_row.addWidget(self.btn_load)
        hist_btn_row.addWidget(self.btn_delete)
        hist_layout.addLayout(hist_btn_row)
        left.addWidget(hist_group)

        # 导出
        export_row = QHBoxLayout()
        self.btn_csv = QPushButton("导出 CSV")
        self.btn_csv.clicked.connect(self.on_export_csv)
        self.btn_html = QPushButton("导出 HTML")
        self.btn_html.clicked.connect(self.on_export_html)
        export_row.addWidget(self.btn_csv)
        export_row.addWidget(self.btn_html)
        left.addLayout(export_row)

        # ---------- 右侧：结果文本 + 图表 ----------
        right_widget = QWidget()
        right = QVBoxLayout(right_widget)
        right.setContentsMargins(10, 10, 10, 10)

        self.result = QTextEdit()
        self.result.setReadOnly(True)
        self.result.setMaximumHeight(180)
        self.result.setPlainText("填写参数后，数据将自动更新。")
        right.addWidget(self.result)

        self.fig = Figure(figsize=(8, 5), tight_layout=True)
        self.ax1 = self.fig.add_subplot(121)
        self.ax2 = self.fig.add_subplot(122)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right.addWidget(self.canvas, stretch=1)

        # 把左右加入 Splitter
        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setSizes([380, 920])  # 默认左右比例
        splitter.setCollapsible(0, False)

        # 状态栏
        self.statusBar().showMessage("就绪")

        # 绑定实时计算信号（除了 name 以外，改数字就自动算）
        for spin in [self.capacity, self.hours, self.pr, self.d1, self.d2,
                     self.price, self.investment, self.opex, self.years]:
            spin.valueChanged.connect(self.on_calc)

        self.refresh_project_list()

    def _setup_style(self):
        qss_path = Path(__file__).parent / "style.qss"
        if qss_path.exists():
            self.setStyleSheet(qss_path.read_text(encoding="utf-8"))

    def _setup_menubar(self):
        menubar = self.menuBar()
        file_menu = menubar.addMenu("文件")
        export_csv_action = file_menu.addAction("导出 CSV")
        export_csv_action.triggered.connect(self.on_export_csv)
        export_html_action = file_menu.addAction("导出 HTML")
        export_html_action.triggered.connect(self.on_export_html)
        file_menu.addSeparator()
        exit_action = file_menu.addAction("退出")
        exit_action.triggered.connect(self.close)

        help_menu = menubar.addMenu("帮助")
        about_action = help_menu.addAction("关于")
        about_action.triggered.connect(self._show_about)

    def _show_about(self):
        QMessageBox.about(
            self, "关于",
            "光伏项目收益测算器 v1.0\n\n"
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

    def on_reset(self):
        self.apply(dict(name="示例项目", capacity=50, hours=1200, pr=0.80,
                        d1=2, d2=0.55, price=0.5, investment=100000,
                        opex=2000, years=25))
        self.statusBar().showMessage("已恢复默认参数", 3000)

    def on_calc(self):
        # 实时计算时，如果用户正在拖拽滚动条，避免频繁重绘可以加防抖，
        # 这里直接计算，PySide6 的性能应对这点数据绰绰有余。
        p = self.collect()
        self._clear_red_borders()
        errors = validate_inputs(p)
        
        if errors:
            self._mark_red_borders(errors)
            self.result.setPlainText(
                "输入错误：\n" + "\n".join(f"- {m}" for m in errors.values()))
            return

        try:
            gens = yearly_generation(p["capacity"], p["hours"], p["pr"],
                                     p["d1"], p["d2"], p["years"])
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

            self.ax1.clear()
            self.ax2.clear()
            draw_generation_chart(self.ax1, years_axis, gens)
            draw_cashflow_chart(self.ax2, years_axis, cum)
            self.canvas.draw()
        except ValueError as e:
            self.result.setPlainText(f"计算失败：{e}")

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