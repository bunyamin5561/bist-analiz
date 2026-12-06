"""CSV'den finansal dönem içe aktarma.

Beklenen biçim: her satır bir dönem; sütunlar `ticker, period` ve FinancialPeriod alan adları.
Eksik sütunlar 0 kabul edilir. `cumulative=True` ise KAP'taki gibi yıl içi kümülatif veri çeyreklere ayrılır.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..core.statements import NUMERIC_FIELDS, FinancialPeriod, decumulate


def load_csv(path: Path | str, cumulative: bool = False) -> list[FinancialPeriod]:
    df = pd.read_csv(path)
    missing = {"ticker", "period"} - set(df.columns)
    if missing:
        raise ValueError(f"CSV'de zorunlu sütun eksik: {sorted(missing)}")
    unknown = set(df.columns) - {"ticker", "period", *NUMERIC_FIELDS}
    if unknown:
        raise ValueError(f"Tanınmayan sütunlar: {sorted(unknown)}")

    periods: list[FinancialPeriod] = []
    for row in df.fillna(0).to_dict("records"):
        values = {k: float(row.get(k, 0.0)) for k in NUMERIC_FIELDS}
        periods.append(FinancialPeriod(ticker=str(row["ticker"]), period=str(row["period"]), **values))

    if not cumulative:
        return periods
    by_ticker: dict[str, list[FinancialPeriod]] = {}
    for p in periods:
        by_ticker.setdefault(p.ticker, []).append(p)
    return [q for ps in by_ticker.values() for q in decumulate(ps)]
