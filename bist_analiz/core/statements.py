"""Normalize edilmiş finansal tablo şeması.

Tüm tutarlar aynı para biriminde ve aynı ölçekte (ör. bin TL) tutulur.
Gelir tablosu ve nakit akışı kalemleri dönemseldir (çeyrek); bilanço kalemleri dönem sonu bakiyesidir.
"""
from __future__ import annotations

from dataclasses import dataclass, fields


@dataclass(frozen=True)
class FinancialPeriod:
    ticker: str
    period: str  # "2025Q3" biçiminde

    # Gelir tablosu (dönemsel)
    revenue: float = 0.0
    gross_profit: float = 0.0
    ebit: float = 0.0  # esas faaliyet kârı
    depreciation: float = 0.0  # amortisman ve itfa
    net_income: float = 0.0  # ana ortaklık payı
    monetary_gain_loss: float = 0.0  # TMS 29 net parasal pozisyon kazancı/kaybı
    other_operating_net: float = 0.0  # diğer faaliyet gelirleri − giderleri (esas faaliyet kârının içinde)
    investment_income_net: float = 0.0  # yatırım faaliyetlerinden gelir − gider (esas faaliyet dışı)
    finance_income: float = 0.0  # esas faaliyet dışı finansal gelirler
    finance_expense: float = 0.0  # esas faaliyet dışı finansal giderler (pozitif sayı)
    export_sales: float = 0.0  # yurtdışı satışlar

    # Bilanço (dönem sonu)
    cash: float = 0.0
    receivables: float = 0.0
    inventory: float = 0.0
    current_assets: float = 0.0
    total_assets: float = 0.0
    current_liabilities: float = 0.0
    short_term_debt: float = 0.0
    long_term_debt: float = 0.0
    total_liabilities: float = 0.0
    equity: float = 0.0  # ana ortaklık özkaynakları

    # Nakit akışı (dönemsel)
    operating_cash_flow: float = 0.0
    capex: float = 0.0  # pozitif sayı olarak
    dividends_paid: float = 0.0  # ödenen temettü (pozitif sayı)
    capital_increase: float = 0.0  # bedelli sermaye artırımından giren nakit

    # Dipnot (dönem sonu): net yabancı para pozisyonu, korunma dahil (negatif = döviz açığı)
    fx_position: float = 0.0

    # Hisse adedi tutarlarla AYNI ölçekte olmalı (tutarlar milyon TL ise adet de milyon).
    # Böylece hisse başı değerler doğrudan TL çıkar.
    shares_outstanding: float = 0.0

    @property
    def ebitda(self) -> float:
        return self.ebit + self.depreciation

    @property
    def total_debt(self) -> float:
        return self.short_term_debt + self.long_term_debt

    @property
    def net_debt(self) -> float:
        return self.total_debt - self.cash

    @property
    def free_cash_flow(self) -> float:
        return self.operating_cash_flow - self.capex

    @property
    def year(self) -> int:
        return int(self.period[:4])

    @property
    def quarter(self) -> int:
        return int(self.period[-1])


FLOW_FIELDS = (
    "revenue", "gross_profit", "ebit", "depreciation", "net_income",
    "monetary_gain_loss", "operating_cash_flow", "capex",
    "other_operating_net", "investment_income_net", "finance_income", "finance_expense", "export_sales",
    "dividends_paid", "capital_increase",
)
NUMERIC_FIELDS = tuple(f.name for f in fields(FinancialPeriod) if f.name not in ("ticker", "period"))


def ttm(periods: list[FinancialPeriod]) -> FinancialPeriod:
    """Son 4 çeyreği yıllıklandırır (TTM).

    Akım kalemleri toplanır; bilanço kalemleri son çeyrekten alınır.
    `periods` çeyreklik (kümülatif olmayan) veri olmalıdır.
    """
    ordered = sorted(periods, key=lambda p: p.period)
    if len(ordered) < 4:
        raise ValueError(f"TTM için en az 4 çeyrek gerekli, {len(ordered)} var")
    last4 = ordered[-4:]
    latest = last4[-1]
    values = {name: getattr(latest, name) for name in NUMERIC_FIELDS}
    for name in FLOW_FIELDS:
        values[name] = sum(getattr(p, name) for p in last4)
    return FinancialPeriod(ticker=latest.ticker, period=f"{latest.period}-TTM", **values)


def decumulate(periods: list[FinancialPeriod]) -> list[FinancialPeriod]:
    """KAP tabloları yıl içinde kümülatiftir (Q2 = 6 aylık). Çeyreklik değere çevirir."""
    ordered = sorted(periods, key=lambda p: p.period)
    result: list[FinancialPeriod] = []
    prev: FinancialPeriod | None = None
    for p in ordered:
        if prev is not None and prev.year == p.year and prev.quarter == p.quarter - 1:
            values = {name: getattr(p, name) for name in NUMERIC_FIELDS}
            for name in FLOW_FIELDS:
                values[name] = getattr(p, name) - getattr(prev, name)
            result.append(FinancialPeriod(ticker=p.ticker, period=p.period, **values))
        elif p.quarter == 1:
            result.append(p)
        else:
            raise ValueError(f"{p.period} için önceki çeyrek eksik, kümülatif veri ayrıştırılamaz")
        prev = p
    return result
