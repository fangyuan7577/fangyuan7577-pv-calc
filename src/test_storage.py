import pytest
from storage import (
    save_project, list_projects, load_project,
    delete_project, FIELDS,
)

BASE = dict(name="测试项目", capacity=50, hours=1200, pr=0.8,
            d1=2, d2=0.55, price=0.5,
            investment=100000, opex=2000, years=25)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "test.db"


def test_save_returns_id(db):
    pid = save_project(BASE, db_path=db)
    assert isinstance(pid, int) and pid > 0


def test_list_empty(db):
    assert list_projects(db_path=db) == []


def test_list_after_save(db):
    save_project(BASE, db_path=db)
    save_project({**BASE, "name": "第二个"}, db_path=db)
    rows = list_projects(db_path=db)
    assert len(rows) == 2
    assert rows[0]["name"] == "第二个"
    assert {"id", "name", "created_at"} <= set(rows[0])


def test_load_roundtrip(db):
    p = {**BASE, "capacity": 123.456, "years": 20}
    pid = save_project(p, db_path=db)
    loaded = load_project(pid, db_path=db)
    assert loaded is not None
    for f in FIELDS:
        if f == "name":
            assert loaded[f] == p[f]
        else:
            assert loaded[f] == pytest.approx(p[f])


def test_load_missing_returns_none(db):
    assert load_project(999, db_path=db) is None


def test_delete_existing(db):
    pid = save_project(BASE, db_path=db)
    assert delete_project(pid, db_path=db) is True
    assert load_project(pid, db_path=db) is None


def test_delete_missing_returns_false(db):
    assert delete_project(999, db_path=db) is False


def test_save_missing_field_raises(db):
    bad = {k: v for k, v in BASE.items() if k != "price"}
    with pytest.raises(ValueError, match="price"):
        save_project(bad, db_path=db)


def test_save_load_recalc_consistent(db):
    from calculator import (
        yearly_generation, yearly_net_income,
        cumulative_cashflow, static_payback,
    )
    pid = save_project(BASE, db_path=db)
    loaded = load_project(pid, db_path=db)
    assert loaded is not None, "load_project 返回 None，存储层有问题"

    g1 = yearly_generation(BASE["capacity"], BASE["hours"], BASE["pr"],
                           BASE["d1"], BASE["d2"], BASE["years"])
    g2 = yearly_generation(loaded["capacity"], loaded["hours"], loaded["pr"],
                           loaded["d1"], loaded["d2"], loaded["years"])
    assert g1 == pytest.approx(g2)

    n1 = yearly_net_income(g1, BASE["price"], BASE["opex"])
    n2 = yearly_net_income(g2, loaded["price"], loaded["opex"])
    assert n1 == pytest.approx(n2)

    c1 = cumulative_cashflow(BASE["investment"], n1)
    c2 = cumulative_cashflow(loaded["investment"], n2)
    assert c1 == pytest.approx(c2)

    assert (static_payback(BASE["investment"], n1)
            == pytest.approx(static_payback(loaded["investment"], n2)))


def test_default_db_path_frozen_uses_appdata(monkeypatch, tmp_path):
    """打包后(frozen) DB 必须写到 APPDATA，不能写临时解压目录"""
    import sys
    from storage import _default_db_path
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    p = _default_db_path()
    assert p == tmp_path / "光伏测算器" / "projects.db"
    assert p.parent.exists()