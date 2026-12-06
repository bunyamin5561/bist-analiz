from pathlib import Path

import pytest

from bist_analiz.core.forecast import Assumptions, forecast, scenario
from bist_analiz.core.ratios import compute_ratios, piotroski_f_score
from bist_analiz.core.statements import FinancialPeriod, decumulate, ttm
from bist_analiz.core.valuation.bank import justified_pb, residual_income
from bist_analiz.core.valuation.dcf import dcf, sensitivity, wacc
from bist_analiz.core.valuation.multiples import market_multiples, peer_implied_price
from bist_analiz.data.csv_import import load_csv
from bist_analiz.data.db import Database

SAMPLE = Path(__file__).parent.parent / "sample_data" / "ornek_sirket.csv"


def q(period, **kw):
    return FinancialPeriod(ticker="T", period=period, **kw)


def test_ttm_sums_flows_and_takes_latest_balance():
    ps = [q(f"2025Q{i}", revenue=100 * i, equity=10 * i) for i in range(1, 5)]
    t = ttm(ps)
    assert t.revenue == 1000
    assert t.equity == 40
    assert t.period == "2025Q4-TTM"


def test_ttm_needs_four_quarters():
    with pytest.raises(ValueError):
        ttm([q("2025Q1"), q("2025Q2")])


def test_decumulate():
    cum = [q("2025Q1", revenue=100), q("2025Q2", revenue=250), q("2025Q3", revenue=400)]
    assert [p.revenue for p in decumulate(cum)] == [100, 150, 150]


def test_decumulate_rejects_gap():
    with pytest.raises(ValueError):
        decumulate([q("2025Q1", revenue=1), q("2025Q3", revenue=3)])


def test_ratios():
    p = q("2025Q4", revenue=1000, gross_profit=300, ebit=100, depreciation=50, net_income=60,
          cash=100, short_term_debt=200, long_term_debt=200, current_assets=500,
          current_liabilities=250, equity=600, total_assets=1200, inventory=100)
    r = compute_ratios(p)
    assert r["cari_oran"] == 2.0
    assert r["net_borc_favok"] == pytest.approx(300 / 150)
    assert r["roe"] == pytest.approx(0.1)
    assert r["brut_marj"] == pytest.approx(0.3)


def test_ratio_zero_division_returns_none():
    assert compute_ratios(q("2025Q4"))["cari_oran"] is None


def test_piotroski_range():
    a = q("2024Q4", revenue=900, gross_profit=200, net_income=50, total_assets=1000,
          operating_cash_flow=40, current_assets=400, current_liabilities=300,
          long_term_debt=300, shares_outstanding=100)
    b = q("2025Q4", revenue=1100, gross_profit=300, net_income=80, total_assets=1000,
          operating_cash_flow=120, current_assets=500, current_liabilities=300,
          long_term_debt=200, shares_outstanding=100)
    assert piotroski_f_score(b, a) == 9


def test_dcf_matches_hand_calculation():
    res = dcf([100, 100], discount_rate=0.10, terminal_growth=0.0, net_debt=50, shares=10)
    pv = 100 / 1.1 + 100 / 1.21
    tv = (100 / 0.10) / 1.21
    assert res.enterprise_value == pytest.approx(pv + tv)
    assert res.per_share == pytest.approx((pv + tv - 50) / 10)


def test_dcf_rejects_rate_below_growth():
    with pytest.raises(ValueError):
        dcf([100], 0.05, 0.05, 0, 1)


def test_sensitivity_marks_invalid_cells():
    table = sensitivity([100], [0.10, 0.20], [0.05, 0.15], 0, 1)
    assert table[0][1] is None
    assert table[1][1] is not None


def test_wacc():
    # Ke = 0.30 + 1.0 * 0.06 = 0.36; Kd net = 0.40 * 0.75 = 0.30; 50/50
    assert wacc(0.30, 0.06, 1.0, 0.40, 0.25, 500, 500) == pytest.approx(0.33)


def test_forecast_and_scenario():
    a = Assumptions(revenue_growth=[0.10, 0.10], ebit_margin=0.20, nwc_pct_revenue=0.0,
                    da_pct_revenue=0.0, capex_pct_revenue=0.0, tax_rate=0.25)
    fc = forecast(1000, 2025, a)
    assert fc[0].year == 2026
    assert fc[1].revenue == pytest.approx(1210)
    assert fc[0].fcff == pytest.approx(1100 * 0.20 * 0.75)
    assert scenario(a, "kotumser").ebit_margin == pytest.approx(0.17)


def test_multiples_and_peer_price():
    t = q("2025Q4", net_income=100, equity=1000, ebit=150, depreciation=50,
          revenue=2000, cash=100, short_term_debt=300, shares_outstanding=100)
    m = market_multiples(t, price=10)
    assert m["fk"] == pytest.approx(10)
    assert m["fd_favok"] == pytest.approx((1000 + 200) / 200)
    implied = peer_implied_price(t, [{"fk": 8, "pd_dd": 1, "fd_favok": 5}, {"fk": 12, "pd_dd": 1, "fd_favok": 7}])
    assert implied["fk"] == pytest.approx(10)
    assert implied["fd_favok"] == pytest.approx((6 * 200 - 200) / 100)


def test_bank_models():
    assert justified_pb(0.30, 0.30, 0.10) == pytest.approx(1.0)
    # ROE = Ke ise kalıntı gelir sıfır, değer = defter değeri
    assert residual_income(1000, [0.25] * 3, 0.25, 0.10, 0.3, 10) == pytest.approx(100)


def test_csv_to_db_roundtrip():
    db = Database(":memory:")
    for p in load_csv(SAMPLE):
        db.upsert_period(p)
    assert db.tickers() == ["ORNEK"]
    t = ttm(db.periods("ORNEK"))
    assert t.revenue == 1050 + 1100 + 1150 + 1200
    db.set_price("ORNEK", "2026-01-02", 12.5)
    assert db.latest_price("ORNEK") == 12.5
