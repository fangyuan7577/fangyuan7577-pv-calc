
from validators import validate_inputs
BASE = dict(capacity=50, hours=1200, pr=0.8, d1=2, d2=0.55,
            price=0.5, investment=100000, opex=2000, years=25)
def test_valid_passes():
    assert validate_inputs(BASE) == {}
def test_capacity_too_low():
    p = {**BASE, "capacity": 0.3}
    assert "capacity" in validate_inputs(p)
def test_pr_out_of_range():
    p = {**BASE, "pr": 1.5}
    assert "pr" in validate_inputs(p)
def test_investment_zero():
    p = {**BASE, "investment": 0}
    assert "investment" in validate_inputs(p)
def test_years_out_of_range():
    p = {**BASE, "years": 0}
    assert "years" in validate_inputs(p)