from bist_analiz.core.score import grade, score_company
from bist_analiz.core.statements import FinancialPeriod


def _q(i, **kw):
    base = dict(revenue=100, gross_profit=30, ebit=20, depreciation=5, net_income=15, cash=50, receivables=20,
                inventory=10, current_assets=100, total_assets=300, current_liabilities=50, short_term_debt=10,
                long_term_debt=20, total_liabilities=120, equity=180, operating_cash_flow=18, capex=5,
                shares_outstanding=100, finance_expense=2, finance_income=1, other_operating_net=1, fx_position=-5)
    base.update(kw)
    y, k = 2024 + i // 4, i % 4 + 1
    return FinancialPeriod(ticker="TEST", period=f"{y}Q{k}", **base)


def test_score_bounds_and_missing():
    per = [_q(i) for i in range(12)]
    r = score_company(per, price=5.0, sector="Sanayi", med={"fk": 8, "fd_favok": 6, "fd_satis": 1, "favok_marji": 0.2})
    assert 0 <= r["score"] <= 100
    assert r["avail"] == 90 and r["missing"] == 10           # D4, F1, F2, F3 veri yok
    assert {c["code"] for c in r["criteria"] if c["score"] is None} == {"D4", "F1", "F2", "F3"}
    assert len(r["criteria"]) == 25                     # tanımda A5+B4+C5+D4+E3+F4 = 25 alt kriter
    assert all(c["score"] is None or 0 <= c["score"] <= c["max"] for c in r["criteria"])
    assert sum(g["max"] for g in r["groups"]) == 100


def test_loss_maker_gets_zero_on_earnings_criteria():
    per = [_q(i, net_income=-5) for i in range(8)]
    r = score_company(per, price=5.0, sector="", med={})
    by = {c["code"]: c["score"] for c in r["criteria"]}
    assert by["A1"] == 0 and by["B1"] == 0 and by["B3"] == 0 and by["B4"] == 0


def test_grade_bands():
    assert grade(95) == "Çok güçlü" and grade(80) == "Güçlü" and grade(69.9) == "Orta" and grade(10) == "Riskli"
