"""İndirgenmiş nakit akışı (FCFF) değerlemesi."""
from __future__ import annotations

from dataclasses import dataclass


def wacc(
    risk_free: float,
    equity_risk_premium: float,
    beta: float,
    cost_of_debt: float,
    tax_rate: float,
    equity_value: float,
    debt_value: float,
) -> float:
    """CAPM ile özkaynak maliyeti, ağırlıklı ortalama sermaye maliyeti.

    TL değerlemede `risk_free` = TL tahvil getirisi; ülke riski ERP içinde ya da ayrıca eklenmeli.
    """
    cost_of_equity = risk_free + beta * equity_risk_premium
    total = equity_value + debt_value
    if total <= 0:
        raise ValueError("Özkaynak + borç pozitif olmalı")
    return (equity_value / total) * cost_of_equity + (debt_value / total) * cost_of_debt * (1 - tax_rate)


@dataclass(frozen=True)
class DcfResult:
    enterprise_value: float
    equity_value: float
    per_share: float
    pv_explicit: float
    pv_terminal: float

    @property
    def terminal_share(self) -> float:
        """Terminal değerin toplam FD içindeki payı. %75 üstü modelin varsayıma çok duyarlı olduğunu gösterir."""
        return self.pv_terminal / self.enterprise_value if self.enterprise_value else 0.0


def dcf(
    fcffs: list[float],
    discount_rate: float,
    terminal_growth: float,
    net_debt: float,
    shares: float,
    minority_interest: float = 0.0,
) -> DcfResult:
    if discount_rate <= terminal_growth:
        raise ValueError("İskonto oranı terminal büyümeden büyük olmalı")
    if not fcffs:
        raise ValueError("En az bir yıllık FCFF gerekli")
    if shares <= 0:
        raise ValueError("Hisse adedi pozitif olmalı")

    pv_explicit = sum(cf / (1 + discount_rate) ** t for t, cf in enumerate(fcffs, start=1))
    terminal = fcffs[-1] * (1 + terminal_growth) / (discount_rate - terminal_growth)
    pv_terminal = terminal / (1 + discount_rate) ** len(fcffs)
    ev = pv_explicit + pv_terminal
    equity = ev - net_debt - minority_interest
    return DcfResult(ev, equity, equity / shares, pv_explicit, pv_terminal)


def sensitivity(
    fcffs: list[float],
    rates: list[float],
    growths: list[float],
    net_debt: float,
    shares: float,
) -> list[list[float | None]]:
    """Hisse başı değer matrisi: satırlar iskonto oranı, sütunlar terminal büyüme."""
    table: list[list[float | None]] = []
    for r in rates:
        row: list[float | None] = []
        for g in growths:
            row.append(dcf(fcffs, r, g, net_debt, shares).per_share if r > g else None)
        table.append(row)
    return table
