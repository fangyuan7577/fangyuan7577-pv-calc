import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFormLayout, QDoubleSpinBox,
    QLineEdit, QPushButton, QVBoxLayout, QHBoxLayout, QTextEdit,
    QGroupBox, QSizePolicy, QListWidget, QListWidgetItem, QMessageBox,
    QFileDialog,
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
        self.setWindowTitle("光伏项目收益测算器 v0.6")
        self.resize(1300, 820)

        setup_chinese_font()

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        # ---------- 左侧：表单 + 按钮 + 历史列表 ----------
        left = QVBoxLayout()

        form_group = QGroupBox("项目参数")
        form = QFormLayout(form_group)
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(6)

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

        for label, w in [
            ("项目名称", self.name),
            ("装机容量", self.capacity),
            ("等效满发小时", self.hours),
            ("系统效率 PR", self.pr),
            ("首年衰减率", self.d1),
            ("后续年衰减率", self.d2),
            ("上网电价", self.price),
            ("总投资", self.investment),
            ("年运维成本", self.opex),
            ("测算年限", self.years),
        ]:
            form.addRow(label, w)
        left.addWidget(form_group)

        calc_row = QHBoxLayout()
        self.btn_calc = QPushButton("计算")
        self.btn_calc.clicked.connect(self.on_calc)
        self.btn_reset = QPushButton("复位")
        self.btn_reset.clicked.connect(self.on_reset)
        calc_row.addWidget(self.btn_calc)
        calc_row.addWidget(self.btn_reset)
        left.addLayout(calc_row)

        hist_group = QGroupBox("历史项目")
        hist_layout = QVBoxLayout(hist_group)
        self.hist_list = QListWidget()
        hist_layout.addWidget(self.hist_list)

        hist_row = QHBoxLayout()
        self.btn_save = QPushButton("保存")
        self.btn_save.clicked.connect(self.on_save)
        self.btn_load = QPushButton("加载")
        self.btn_load.clicked.connect(self.on_load)
        self.btn_delete = QPushButton("删除")
        self.btn_delete.clicked.connect(self.on_delete)
        hist_row.addWidget(self.btn_save)
        hist_row.addWidget(self.btn_load)
        hist_row.addWidget(self.btn_delete)
        hist_layout.addLayout(hist_row)
        left.addWidget(hist_group)

        export_row = QHBoxLayout()
        self.btn_csv = QPushButton("导出 CSV")
        self.btn_csv.clicked.connect(self.on_export_csv)
        self.btn_html = QPushButton("导出 HTML")
        self.btn_html.clicked.connect(self.on_export_html)
        export_row.addWidget(self.btn_csv)
        export_row.addWidget(self.btn_html)
        left.addLayout(export_row)
        left.addStretch()

        # ---------- 右侧：结果文本 + 图表 ----------
        right = QVBoxLayout()
        self.result = QTextEdit()
        self.result.setReadOnly(True)
        self.result.setMaximumHeight(170)
        self.result.setPlainText("填写参数后点击“计算”。")
        right.addWidget(self.result)

        self.fig = Figure(figsize=(8, 5), tight_layout=True)
        self.ax1 = self.fig.add_subplot(121)
        self.ax2 = self.fig.add_subplot(122)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right.addWidget(self.canvas, stretch=1)

        root.addLayout(left, stretch=0)
        root.addLayout(right, stretch=1)

        self.refresh_project_list()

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

    def apply(self, p: dict):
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

    def refresh_project_list(self):
        self.hist_list.clear()
        for row in list_projects(db_path=self.db_path):
            item = QListWidgetItem(f"[{row['id']}] {row['name']}  {row['created_at']}")
            item.setData(Qt.UserRole, row["id"])
            self.hist_list.addItem(item)

    def _selected_id(self) -> int | None:
        item = self.hist_list.currentItem()
        return item.data(Qt.UserRole) if item else None

    # ---------- 事件：计算 / 复位 ----------
    def on_reset(self):
        self.apply(dict(name="示例项目", capacity=50, hours=1200, pr=0.80,
                        d1=2, d2=0.55, price=0.5, investment=100000,
                        opex=2000, years=25))
        self.result.setPlainText("已复位。")
        self.ax1.clear()
        self.ax2.clear()
        self.canvas.draw()

    def on_calc(self):
        p = self.collect()
        errors = validate_inputs(p)
        if errors:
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

    # ---------- 事件：存储 ----------
    def on_save(self):
        p = self.collect()
        errors = validate_inputs(p)
        if errors:
            self.result.setPlainText(
                "输入错误：\n" + "\n".join(f"- {m}" for m in errors.values()))
            return
        try:
            pid = save_project(p, db_path=self.db_path)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self.refresh_project_list()
        self.result.setPlainText(f"已保存，项目 id = {pid}")

    def on_load(self):
        pid = self._selected_id()
        if pid is None:
            self.result.setPlainText("请先在历史列表选中一个项目。")
            return
        p = load_project(pid, db_path=self.db_path)
        if p is None:
            self.result.setPlainText(f"项目 {pid} 不存在。")
            return
        self.apply(p)
        self.result.setPlainText(f"已加载项目 {pid}：{p['name']}")

    def on_delete(self):
        pid = self._selected_id()
        if pid is None:
            self.result.setPlainText("请先在历史列表选中一个项目。")
            return
        ok = delete_project(pid, db_path=self.db_path)
        self.refresh_project_list()
        self.result.setPlainText(
            f"已删除项目 {pid}" if ok else f"项目 {pid} 不存在。")

    # ---------- 事件：导出 ----------
    def export_csv_to(self, path: str | Path) -> Path:
        return export_csv(self.collect(), path)

    def export_html_to(self, path: str | Path) -> Path:
        return export_html(self.collect(), path)

    def on_export_csv(self):
        p = self.collect()
        errors = validate_inputs(p)
        if errors:
            self.result.setPlainText(
                "输入错误：\n" + "\n".join(f"- {m}" for m in errors.values()))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 CSV", f"{p['name']}.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            out = self.export_csv_to(path)
            self.result.setPlainText(f"已导出：{out}")
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def on_export_html(self):
        p = self.collect()
        errors = validate_inputs(p)
        if errors:
            self.result.setPlainText(
                "输入错误：\n" + "\n".join(f"- {m}" for m in errors.values()))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 HTML", f"{p['name']}.html", "HTML (*.html)")
        if not path:
            return
        try:
            out = self.export_html_to(path)
            self.result.setPlainText(f"已导出：{out}")
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()