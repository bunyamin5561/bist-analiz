"""Çarpan (emsal) değerlemesi."""
from __future__ import annotations

from statistics import median

from ..statements import FinancialPeriod


def market_multiples(p: FinancialPeriod, price: float) -> dict[str, float | None]:
    """TTM dönem ve hisse fiyatından piyasa çarpanları."""
    mcap = price * p.shares_outstanding
    ev = mcap + p.net_debt

    def div(a: float, b: float) -> float | None:
        return None if b <= 0 else a / b

    return {
        "piyasa_degeri": mcap,
        "firma_degeri": ev,
        "fk": div(mcap, p.net_income),
        "pd_dd": div(mcap, p.equity),
        "fd_favok": div(ev, p.ebitda),
        "fd_satis": div(ev, p.revenue),
    }


def peer_implied_price(
    target: FinancialPeriod,
    peer_multiples: list[dict[str, float | None]],
) -> dict[str, float | None]:
    """Emsal medyan çarpanlarıyla hedef şirketin hisse başı ima edilen değeri."""
    def med(key: str) -> float | None:
        vals = [m[key] for m in peer_multiples if m.get(key) is not None]
        return median(vals) if vals else None

    shares = target.shares_outstanding
    out: dict[str, float | None] = {}

    fk = med("fk")
    out["fk"] = fk * target.net_income / shares if fk and target.net_income > 0 else None

    pddd = med("pd_dd")
    out["pd_dd"] = pddd * target.equity / shares if pddd and target.equity > 0 else None

    fdf = med("fd_favok")
    out["fd_favok"] = (fdf * target.ebitda - target.net_debt) / shares if fdf and target.ebitda > 0 else None

    return out
