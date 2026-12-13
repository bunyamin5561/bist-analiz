from bist_analiz.core import dividends as M


def _annual():
    return {2023: M.Fin(1000, 300, 100), 2024: M.Fin(1500, 400, 150), 2025: M.Fin(2000, 500, 200)}


def test_future_amount_is_last_paid_times_growth():
    paid = {2024: 40.0, 2025: 60.0, 2026: 80.0}
    base = M.Fin(3000, 600, 250)  # son 4 çeyrek: satış ×1,5, brüt kâr ×1,2 (2025 yıllığa göre)
    r = M.future(paid, _annual(), base, "", 20261201, None)
    assert r["target_year"] == 2027 and r["model_total"] > 0
    g = (1.5 * 1.2) ** 0.5
    assert abs(r["growth"] - g) < 1e-9
    assert abs(r["final_total"] - 80.0 * g) < 1e-9


def test_future_growth_is_capped_and_gated():
    paid = {2024: 40.0, 2025: 60.0, 2026: 80.0}
    r = M.future(paid, _annual(), M.Fin(20000, 5000, 900), "", 20261201, None)
    assert r["growth"] == M.GROWTH_MAX and r["final_total"] == 80.0 * M.GROWTH_MAX
    # zarar (bu yıl da) → kâr modeli 0 → temettü beklenmez
    r = M.future(paid, _annual(), M.Fin(3000, 600, -50), "", 20261201, None, ytd_net=-10)
    assert r["final_total"] == 0 and r["growth"] is None
    # açıklanmış temettü esas
    r = M.future(paid, _annual(), M.Fin(3000, 600, 250), "", 20261201, 123.0)
    assert r["final_total"] == 123.0


def test_capital_adjustment():
    cap = M.Capital([M.CapitalEvent(20240101, "", 0, 0, 0, 100, 100), M.CapitalEvent(20250601, "", 100, 0, 0, 100, 200)])
    d = M.Dividend("01.05.2025", 20250501, None, 2.0, 200, 170, None, None, False)
    assert M.today_adjusted(d.gross, d, cap) == 1.0  # %100 bedelsiz sonrası hisse başı yarıya
    assert abs(d.net - 1.7) < 1e-9
