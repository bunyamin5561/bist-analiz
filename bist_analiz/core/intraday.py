"""Saatlik mumlar: gruplama ve günlük bilgiyle (önceki gün) birleştirme — araştırma ve uygulama ortak."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import features


def aggregate(df: pd.DataFrame, n: int) -> pd.DataFrame:
    """Her işlem gününün başından n saatlik gruplar (grafikteki 2s/3s/4s ile aynı)."""
    if n == 1:
        return df
    day = df.index.normalize()
    k = df.groupby(day).cumcount() // n
    g = df.groupby([day, k])
    out = pd.DataFrame({"open": g.open.first(), "high": g.high.max(), "low": g.low.min(), "close": g.close.last(),
                        "volume": g.volume.sum()})
    out.index = g.apply(lambda x: x.index[0]).values
    return out.sort_index()


def days_since_daily_event(event: pd.Series, bar_index: pd.DatetimeIndex) -> np.ndarray:
    """Her saatlik mum için, mumun gününden ÖNCE gerçekleşen son günlük olaydan bu yana geçen takvim günü (yoksa nan)."""
    days = bar_index.normalize()
    ev = np.sort(event.index[event.fillna(False).values.astype(bool)].values)
    out = np.full(len(days), np.nan)
    if not len(ev):
        return out
    pos = np.searchsorted(ev, days.values, side="left") - 1
    ok = pos >= 0
    out[ok] = (days.values[ok] - ev[pos[ok]]) / np.timedelta64(1, "D")
    return out


def wt_dip_event(daily: pd.DataFrame, level: float = -40) -> pd.Series:
    """Günlük WaveTrend dipten dönüş: wt1, wt2'yi yukarı keser ve wt1 < level."""
    return (daily.wt1 > daily.wt2) & (daily.wt1.shift() <= daily.wt2.shift()) & (daily.wt1 < level)


def intraday_features(raw: pd.DataFrame, n: int, daily: pd.DataFrame) -> pd.DataFrame:
    """raw: saatlik OHLCV (İstanbul saati). daily: günlük özellikler (xu100, mkt_up, rs63, liq_ok sütunları).

    Piyasa rejimi, göreli güç ve likidite her mumda BİR ÖNCEKİ GÜNÜN değerinden alınır (geleceğe bakmaz).
    """
    bars = aggregate(raw, n)
    dates = bars.index.normalize()
    prev = daily.shift(1)
    mkt = pd.DataFrame({"xu100": prev.xu100.reindex(dates).values,
                        "mkt_up": prev.mkt_up.reindex(dates).fillna(False).values.astype(bool)}, index=bars.index)
    d = features(bars[["close", "high", "low", "volume"]].astype(float), mkt)
    d["rs63"] = prev.rs63.reindex(dates).values
    if "liq_ok" in daily:
        d["liq_ok"] = prev.liq_ok.reindex(dates).fillna(False).values.astype(bool)
    return d
