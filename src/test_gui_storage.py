import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from main_window import MainWindow
from storage import list_projects, load_project


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path):
    return MainWindow(db_path=tmp_path / "gui.db")


def test_save_button_persists(app, win, tmp_path):
    win.name.setText("GUI保存项目")
    win.capacity.setValue(80)
    win.on_save()
    rows = list_projects(db_path=tmp_path / "gui.db")
    assert len(rows) == 1
    assert rows[0]["name"] == "GUI保存项目"
    assert win.hist_list.count() == 1


def test_load_button_populates_form(app, win, tmp_path):
    win.name.setText("待加载")
    win.capacity.setValue(120)
    win.on_save()
    win.on_reset()
    assert win.name.text() == "示例项目"

    win.hist_list.setCurrentRow(0)
    win.on_load()
    assert win.name.text() == "待加载"
    assert win.capacity.value() == pytest.approx(120)


def test_delete_button_removes(app, win, tmp_path):
    win.on_save()
    assert win.hist_list.count() == 1
    win.hist_list.setCurrentRow(0)
    win.on_delete()
    assert win.hist_list.count() == 0
    assert list_projects(db_path=tmp_path / "gui.db") == []


def test_export_csv_to_writes_file(app, win, tmp_path):
    out = win.export_csv_to(tmp_path / "gui.csv")
    assert out.exists()
    assert out.read_bytes()[:3] == b"\xef\xbb\xbf"


def test_export_html_to_writes_file(app, win, tmp_path):
    out = win.export_html_to(tmp_path / "gui.html")
    text = out.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in text
    assert "48,000" in text


def test_gui_calls_storage_not_inline():
    """纪律测试：main_window 不得直接写 SQL"""
    import inspect
    import main_window
    src = inspect.getsource(main_window)
    forbidden = ["INSERT INTO", "SELECT ", "DELETE FROM", "sqlite3"]
    for f in forbidden:
        assert f not in src, f"UI 层出现 SQL 片段：{f}"