
import pytest
from calculator import (
    first_year_generation, yearly_generation,
    yearly_net_income, static_payback, calculate_irr,
)
def test_first_year_generation():
    assert first_year_generation(50, 1200, 0.8) == pytest.approx(48000)
def test_year1_no_decay():
    gens = yearly_generation(50, 1200, 0.8, 2, 0.55, 3)
    assert gens[0] == pytest.approx(48000)
def test_year2_decay():
    gens = yearly_generation(50, 1200, 0.8, 2, 0.55, 3)
    assert gens[1] == pytest.approx(48000 * 0.98)
def test_year3_decay():
    gens = yearly_generation(50, 1200, 0.8, 2, 0.55, 3)
    assert gens[2] == pytest.approx(48000 * 0.98 * 0.9945)
def test_zero_decay_constant():
    gens = yearly_generation(50, 1200, 0.8, 0, 0, 25)
    assert len(gens) == 25
    assert all(g == pytest.approx(48000) for g in gens)
def test_negative_income_payback_none():
    assert static_payback(1000, [-100] * 25) is None
def test_payback_interpolation():
    # 投资100，年净收益[60,60,60]：第2年累计120≥100
    # 回收期 = 1 + (100-60)/60
    assert static_payback(100, [60, 60, 60]) == pytest.approx(1 + 40 / 60)
def test_irr_zero_investment():
    assert calculate_irr(0, [10] * 25) is None
def test_irr_known_value():
    # -100，一年后+110，IRR=10%
    assert calculate_irr(100, [110]) == pytest.approx(0.10, rel=1e-3)
def test_capacity_lower_bound():
    assert first_year_generation(0.5, 800, 0.6) == pytest.approx(240)
def test_capacity_upper_bound():
    assert first_year_generation(50000, 800, 0.6) == pytest.approx(24_000_000)
def test_invalid_inputs_raise():
    with pytest.raises(ValueError):
        first_year_generation(-1, 1200, 0.8)
    with pytest.raises(ValueError):
        first_year_generation(50, 1200, 1.5)
def test_cumulative_cashflow_start_negative():
    from calculator import cumulative_cashflow
    nets = [22000, 21500, 21000]
    cum = cumulative_cashflow(100000, nets)
    assert len(cum) == 3
    assert cum[0] == pytest.approx(-78000)   # 22000 - 100000
    assert cum[1] == pytest.approx(-56500)   # -78000 + 21500