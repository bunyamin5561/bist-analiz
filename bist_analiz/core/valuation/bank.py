"""Banka değerlemesi: banka nakit akışı FCFF ile ölçülmez, özkaynak bazlı modeller kullanılır."""
from __future__ import annotations


def justified_pb(roe: float, cost_of_equity: float, growth: float) -> float:
    """Gordon büyüme tabanlı hak edilen PD/DD = (ROE - g) / (Ke - g)."""
    if cost_of_equity <= growth:
        raise ValueError("Özkaynak maliyeti büyümeden büyük olmalı")
    return (roe - growth) / (cost_of_equity - growth)


def residual_income(
    book_value: float,
    roe_path: list[float],
    cost_of_equity: float,
    terminal_growth: float,
    payout: float,
    shares: float,
) -> float:
    """Kalıntı gelir modeli: değer = defter değeri + PV(ROE - Ke) * BV. Hisse başı döner."""
    if cost_of_equity <= terminal_growth:
        raise ValueError("Özkaynak maliyeti terminal büyümeden büyük olmalı")
    bv = book_value
    pv = 0.0
    ri = 0.0
    for t, roe in enumerate(roe_path, start=1):
        ri = (roe - cost_of_equity) * bv
        pv += ri / (1 + cost_of_equity) ** t
        bv += roe * bv * (1 - payout)
    terminal = ri * (1 + terminal_growth) / (cost_of_equity - terminal_growth)
    pv += terminal / (1 + cost_of_equity) ** len(roe_path)
    return (book_value + pv) / shares
