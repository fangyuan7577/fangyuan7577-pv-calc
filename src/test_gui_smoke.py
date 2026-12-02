import pytest
from PySide6.QtWidgets import QApplication
from main_window import MainWindow


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path):
    return MainWindow(db_path=tmp_path / "smoke.db")


def test_default_calculation(win):
    win.on_calc()
    text = win.result.toPlainText()
    assert "48,000" in text, f"首年发电量错误：{text}"
    assert "22,000" in text, f"首年净收益错误：{text}"
    assert "无法" not in text, f"默认参数不应出现无法回收/无法计算：{text}"


def test_invalid_input_shows_error(win):
    win.investment.setValue(0)
    p = win.collect()
    p["investment"] = 0
    from validators import validate_inputs
    errors = validate_inputs(p)
    assert "investment" in errors


def test_gui_calls_calculator_not_inline():
    import inspect
    import main_window
    src = inspect.getsource(main_window)
    forbidden = ["capacity * hours", "capacity * eq_hours",
                 "price * ", "** (n - 2)", "cumsum"]
    for f in forbidden:
        assert f not in src, f"UI 层出现公式片段：{f}"