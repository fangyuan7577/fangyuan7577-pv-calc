import csv
import pytest
from report_generator import export_csv, export_html

BASE = dict(name="测试项目", capacity=50, hours=1200, pr=0.8,
            d1=2, d2=0.55, price=0.5,
            investment=100000, opex=2000, years=25)


def test_csv_created(tmp_path):
    out = export_csv(BASE, tmp_path / "r.csv")
    assert out.exists() and out.stat().st_size > 0


def test_csv_has_bom(tmp_path):
    out = export_csv(BASE, tmp_path / "r.csv")
    raw = out.read_bytes()
    assert raw[:3] == b"\xef\xbb\xbf", "缺 UTF-8 BOM，Excel 打开中文会乱码"


def test_csv_contains_key_metrics(tmp_path):
    out = export_csv(BASE, tmp_path / "r.csv")
    text = out.read_text(encoding="utf-8-sig")
    assert "首年发电量" in text
    assert "48000" in text or "48,000" in text or "48000.0" in text
    assert "静态回收期" in text
    assert "IRR" in text


def test_html_created_and_escaped(tmp_path):
    p = {**BASE, "name": "<script>alert(1)</script>"}
    out = export_html(p, tmp_path / "r.html")
    text = out.read_text(encoding="utf-8")
    assert out.exists()
    assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;" in text


def test_html_contains_metrics(tmp_path):
    out = export_html(BASE, tmp_path / "r.html")
    text = out.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in text
    assert "48,000" in text
    assert "逐年明细" in text
    assert text.count("<tr>") >= 25


def test_export_creates_parent_dir(tmp_path):
    nested = tmp_path / "a" / "b" / "r.csv"
    out = export_csv(BASE, nested)
    assert out.exists()


def test_export_matches_calculator(tmp_path):
    from calculator import yearly_generation
    gens = yearly_generation(BASE["capacity"], BASE["hours"], BASE["pr"],
                             BASE["d1"], BASE["d2"], BASE["years"])
    out = export_csv(BASE, tmp_path / "r.csv")
    rows = list(csv.reader(out.open(encoding="utf-8-sig")))
    first_gen_row = [r for r in rows if r and r[0] == "1"][0]
    assert float(first_gen_row[1]) == pytest.approx(round(gens[0], 2))