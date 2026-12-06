"""Sürücü (driver) bazlı kâr ve serbest nakit akışı tahmini."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Assumptions:
    revenue_growth: list[float]  # yıllık nominal büyüme, her yıl için
    ebit_margin: float
    tax_rate: float = 0.25
    da_pct_revenue: float = 0.04  # amortisman / satış
    capex_pct_revenue: float = 0.05
    nwc_pct_revenue: float = 0.15  # net işletme sermayesi / satış


@dataclass(frozen=True)
class YearForecast:
    year: int
    revenue: float
    ebit: float
    nopat: float
    fcff: float  # firmaya serbest nakit akışı


SCENARIOS = {
    "kotumser": {"growth_shift": -0.10, "margin_shift": -0.03},
    "baz": {"growth_shift": 0.0, "margin_shift": 0.0},
    "iyimser": {"growth_shift": 0.10, "margin_shift": 0.03},
}


def forecast(base_revenue: float, base_year: int, a: Assumptions) -> list[YearForecast]:
    result: list[YearForecast] = []
    revenue = base_revenue
    nwc_prev = base_revenue * a.nwc_pct_revenue
    for i, g in enumerate(a.revenue_growth, start=1):
        revenue *= 1 + g
        ebit = revenue * a.ebit_margin
        nopat = ebit * (1 - a.tax_rate)
        da = revenue * a.da_pct_revenue
        capex = revenue * a.capex_pct_revenue
        nwc = revenue * a.nwc_pct_revenue
        fcff = nopat + da - capex - (nwc - nwc_prev)
        nwc_prev = nwc
        result.append(YearForecast(base_year + i, revenue, ebit, nopat, fcff))
    return result


def scenario(a: Assumptions, name: str) -> Assumptions:
    s = SCENARIOS[name]
    return Assumptions(
        revenue_growth=[g + s["growth_shift"] for g in a.revenue_growth],
        ebit_margin=a.ebit_margin + s["margin_shift"],
        tax_rate=a.tax_rate,
        da_pct_revenue=a.da_pct_revenue,
        capex_pct_revenue=a.capex_pct_revenue,
        nwc_pct_revenue=a.nwc_pct_revenue,
    )
