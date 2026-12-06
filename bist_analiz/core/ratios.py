"""Finansal rasyolar. Girdi olarak TTM (yıllıklandırılmış) dönem beklenir."""
from __future__ import annotations

from .statements import FinancialPeriod


def _div(a: float, b: float) -> float | None:
    return None if b == 0 else a / b


def compute_ratios(p: FinancialPeriod, prev: FinancialPeriod | None = None) -> dict[str, float | None]:
    """Likidite, borçluluk, kârlılık ve verimlilik rasyoları.

    `prev` verilirse ortalama özkaynak/aktif ile ROE/ROA hesaplanır.
    """
    avg_equity = (p.equity + prev.equity) / 2 if prev else p.equity
    avg_assets = (p.total_assets + prev.total_assets) / 2 if prev else p.total_assets
    invested_capital = p.equity + p.net_debt

    return {
        # Likidite
        "cari_oran": _div(p.current_assets, p.current_liabilities),
        "asit_test": _div(p.current_assets - p.inventory, p.current_liabilities),
        "nakit_oran": _div(p.cash, p.current_liabilities),
        # Borçluluk
        "net_borc_favok": _div(p.net_debt, p.ebitda),
        "borc_ozkaynak": _div(p.total_debt, p.equity),
        "kaldirac": _div(p.total_liabilities, p.total_assets),
        # Kârlılık
        "brut_marj": _div(p.gross_profit, p.revenue),
        "favok_marji": _div(p.ebitda, p.revenue),
        "net_marj": _div(p.net_income, p.revenue),
        "roe": _div(p.net_income, avg_equity),
        "roa": _div(p.net_income, avg_assets),
        "roic": _div(p.ebit, invested_capital),  # vergi öncesi
        # TMS 29 etkisi: parasal kazanç hariç net kâr marjı
        "net_marj_parasal_haric": _div(p.net_income - p.monetary_gain_loss, p.revenue),
        # Verimlilik (gün)
        "alacak_gun": _div(p.receivables * 365, p.revenue),
        "stok_gun": _div(p.inventory * 365, p.revenue - p.gross_profit),
        # Nakit kalitesi
        "fcf_marji": _div(p.free_cash_flow, p.revenue),
        "nakit_donusum": _div(p.operating_cash_flow, p.net_income),
    }


def piotroski_f_score(cur: FinancialPeriod, prev: FinancialPeriod) -> int:
    """Piotroski F-Score (0-9). İki ardışık yıllık (TTM) dönem gerekir."""
    roa_cur = _div(cur.net_income, cur.total_assets) or 0
    roa_prev = _div(prev.net_income, prev.total_assets) or 0
    lev_cur = _div(cur.long_term_debt, cur.total_assets) or 0
    lev_prev = _div(prev.long_term_debt, prev.total_assets) or 0
    cr_cur = _div(cur.current_assets, cur.current_liabilities) or 0
    cr_prev = _div(prev.current_assets, prev.current_liabilities) or 0
    gm_cur = _div(cur.gross_profit, cur.revenue) or 0
    gm_prev = _div(prev.gross_profit, prev.revenue) or 0
    at_cur = _div(cur.revenue, cur.total_assets) or 0
    at_prev = _div(prev.revenue, prev.total_assets) or 0

    checks = [
        cur.net_income > 0,
        cur.operating_cash_flow > 0,
        roa_cur > roa_prev,
        cur.operating_cash_flow > cur.net_income,
        lev_cur < lev_prev,
        cr_cur > cr_prev,
        cur.shares_outstanding <= prev.shares_outstanding,
        gm_cur > gm_prev,
        at_cur > at_prev,
    ]
    return sum(checks)
