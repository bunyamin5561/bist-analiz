"""Teknik indikatörler ve sistem özellikleri (araştırma ve uygulama ortak kaynağı)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def rsi(s: pd.Series, n: int) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def pine_ema(s: pd.Series, n: int) -> pd.Series:
    """Pine ta.ema: ilk n değerin SMA'sı ile başlar."""
    out = pd.Series(np.nan, index=s.index)
    v = s.dropna()
    if len(v) < n:
        return out
    a, e = 2 / (n + 1), v.iloc[:n].mean()
    out[v.index[n - 1]] = e
    vals = v.values
    for k in range(n, len(v)):
        e = a * vals[k] + (1 - a) * e
        out[v.index[k]] = e
    return out


def alphatrend(df: pd.DataFrame, coeff=1.0, period=14):
    h, l, c, v = df.high.values, df.low.values, df.close.values, df.volume.fillna(0).values
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.c_[h - l, np.abs(h - pc), np.abs(l - pc)], axis=1)
    tr[0] = np.nan
    a = pd.Series(tr).rolling(period).mean().values
    tp = (h + l + c) / 3
    ch = np.r_[np.nan, np.diff(tp)]
    mf = tp * v
    pos = pd.Series(np.where(ch > 0, mf, 0)).rolling(period).sum().values
    neg = pd.Series(np.where(ch < 0, mf, 0)).rolling(period).sum().values
    with np.errstate(divide="ignore", invalid="ignore"):
        mfi = np.where(neg == 0, 100, 100 - 100 / (1 + pos / neg))
    at = np.full(len(c), np.nan)
    for i in range(len(c)):
        if np.isnan(a[i]):
            continue
        prev = 0 if i == 0 or np.isnan(at[i - 1]) else at[i - 1]
        up, dn = l[i] - a[i] * coeff, h[i] + a[i] * coeff
        at[i] = (prev if up < prev else up) if mfi[i] >= 50 else (prev if dn > prev else dn)
    at = pd.Series(at, index=df.index)
    at2 = at.shift(2)
    buy = (at > at2) & (at.shift() <= at2.shift())
    sell = (at < at2) & (at.shift() >= at2.shift())
    return at, buy, sell


def supertrend(df, n=10, mult=3.0):
    a = atr(df, n).values
    hl2 = ((df.high + df.low) / 2).values
    c = df.close.values
    up, dn = hl2 - mult * a, hl2 + mult * a
    fu, fd = up.copy(), dn.copy()
    trend = np.ones(len(c))
    for i in range(1, len(c)):
        if np.isnan(a[i]):
            continue
        fu[i] = max(up[i], fu[i - 1]) if c[i - 1] > fu[i - 1] and not np.isnan(fu[i - 1]) else up[i]
        fd[i] = min(dn[i], fd[i - 1]) if c[i - 1] < fd[i - 1] and not np.isnan(fd[i - 1]) else dn[i]
        trend[i] = 1 if c[i] > fd[i - 1] else -1 if c[i] < fu[i - 1] else trend[i - 1]
    return pd.Series(trend, index=df.index)


def adx(df, n=14):
    up, dn = df.high.diff(), -df.low.diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    pdi = 100 * pd.Series(pdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    mdi = 100 * pd.Series(mdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi)
    return dx.ewm(alpha=1 / n, adjust=False).mean(), pdi, mdi


def downtrend_break(high: np.ndarray, close: np.ndarray, k: int = 5):
    """Düşen trend çizgisi kırılımı.

    Çizgi: o ana kadar ONAYLANMIŞ (k mum sonra) son iki pivot tepeyi birleştirir; ikinci tepe birinciden alçaksa düşen trend.
    Kırılım: kapanış çizginin üstüne çıkar (önceki kapanış çizginin altındaydı). Geleceğe bakmaz.
    Dönüş: (kırılım bool dizisi, çizgi değeri dizisi)
    """
    n = len(close)
    brk = np.zeros(n, bool)
    line = np.full(n, np.nan)
    piv = []  # (indeks, değer) onaylı pivot tepeler
    for i in range(n):
        j = i - k  # i anında onaylanabilecek aday pivot
        if j >= k and high[j] == high[j - k: j + k + 1].max():
            piv.append((j, high[j]))
        if len(piv) >= 2:
            (i1, v1), (i2, v2) = piv[-2], piv[-1]
            if v2 < v1 and i2 > i1:
                slope = (v2 - v1) / (i2 - i1)
                line[i] = v2 + slope * (i - i2)
                prev = v2 + slope * (i - 1 - i2)
                if i - 1 > i2 and close[i] > line[i] and close[i - 1] <= prev:
                    brk[i] = True
    return brk, line


# ---------------- AlphaTrend (Pine ile birebir filtrelenmiş AL/SAT) ----------------
def at_prep(h, l, c, v, period):
    n = len(c)
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.c_[h - l, np.abs(h - pc), np.abs(l - pc)], axis=1)
    tr[0] = np.nan
    atr = pd.Series(tr).rolling(period).mean().values
    tp = (h + l + c) / 3
    ch = np.r_[np.nan, np.diff(tp)]
    mf = tp * v
    pos = pd.Series(np.where(ch > 0, mf, 0.0)).rolling(period).sum().values
    neg = pd.Series(np.where(ch < 0, mf, 0.0)).rolling(period).sum().values
    with np.errstate(divide="ignore", invalid="ignore"):
        mfi = np.where(neg == 0, 100.0, 100 - 100 / (1 + pos / neg))
    up = mfi >= 50
    up[:period] = False
    return atr, up


def at_signals(h, l, atr, up, coeff):
    """Filtrelenmiş AL (+1) / SAT (-1) dizisi."""
    n = len(h)
    at = np.full(n, np.nan)
    prev = 0.0
    for i in range(n):
        a = atr[i]
        if a != a:  # nan
            continue
        upT, dnT = l[i] - a * coeff, h[i] + a * coeff
        if up[i]:
            v = prev if upT < prev else upT
        else:
            v = prev if dnT > prev else dnT
        at[i] = v
        prev = v
    # Pine filtresi: AL ancak son HAM sinyal SAT ise gösterilir (ve tersi) — ilk sinyal karşı ham sinyal bekler
    # (Pine: barssince(buy[1]) için daha önce aynı yönde bir ham sinyal de olmalı)
    sig = np.zeros(n, np.int8)
    last_raw, seen_buy, seen_sell = 0, False, False
    for i in range(3, n):
        a0, a2, a1, a3 = at[i], at[i - 2], at[i - 1], at[i - 3]
        if a0 != a0 or a2 != a2 or a1 != a1 or a3 != a3:
            continue
        if a0 > a2 and a1 <= a3:
            if last_raw == -1 and seen_buy:
                sig[i] = 1
            last_raw, seen_buy = 1, True
        elif a0 < a2 and a1 >= a3:
            if last_raw == 1 and seen_sell:
                sig[i] = -1
            last_raw, seen_sell = -1, True
    return sig


def alphatrend_pine(h, l, c, v, coeff=1.0, period=14):
    """AlphaTrend çizgisi ve Pine ile birebir filtrelenmiş sinyal (+1 AL, -1 SAT)."""
    atr, up = at_prep(h, l, c, np.nan_to_num(v), period)
    sig = at_signals(h, l, atr, up, coeff)
    at = np.full(len(c), np.nan)
    prev = 0.0
    for i in range(len(c)):
        if atr[i] != atr[i]:
            continue
        uT, dT = l[i] - atr[i] * coeff, h[i] + atr[i] * coeff
        at[i] = (prev if uT < prev else uT) if up[i] else (prev if dT > prev else dT)
        prev = at[i]
    return at, sig


def features(df: pd.DataFrame, mkt: pd.DataFrame) -> pd.DataFrame:
    d = df.join(mkt, how="left").copy()
    c, h, l, v = d.close, d.high, d.low, d.volume.fillna(0)
    for n in (10, 20, 50, 100, 200):
        d[f"sma{n}"] = c.rolling(n).mean()
    d["ema20"] = c.ewm(span=20, adjust=False).mean()
    d["ema50"] = c.ewm(span=50, adjust=False).mean()
    d["atr"] = atr(d)
    d["natr"] = d.atr / c
    d["rsi2"], d["rsi14"] = rsi(c, 2), rsi(c, 14)
    sd = c.rolling(20).std(ddof=0)
    d["bb_lo"], d["bb_hi"] = d.sma20 - 2 * sd, d.sma20 + 2 * sd
    d["kc_lo"], d["kc_hi"] = d.ema20 - 1.5 * d.atr, d.ema20 + 1.5 * d.atr
    d["sqz"] = (d.bb_hi < d.kc_hi) & (d.bb_lo > d.kc_lo)
    d["sq_recent"] = d.sqz.rolling(10).max().astype(bool)
    d["vol20"] = v.rolling(20).mean()
    d["vratio"] = v / d.vol20
    for n in (20, 55, 120, 250):
        d[f"hh{n}"] = h.rolling(n).max().shift()
    d["ll10"], d["ll20"] = l.rolling(10).min().shift(), l.rolling(20).min().shift()
    d["near52"] = c / h.rolling(250).max()
    d["adx"], d["pdi"], d["mdi"] = adx(d)
    d["st"] = supertrend(d)
    d["st2"] = supertrend(d, 10, 2.0)
    d["atr10"], d["atr50"] = atr(d, 10), atr(d, 50)
    d["contract"] = (d.atr10 / d.atr50).shift() < 0.8          # dünkü volatilite daralması
    d["clv"] = (c - l) / (h - l).replace(0, np.nan)            # kapanışın gün içi aralıktaki yeri
    d["tl_break"], d["tl_line"] = downtrend_break(h.values, c.values, 5)
    # destekler: onaylı (5 mum sonra bilinen) pivot dipler
    k = 5
    is_lo = l == l.rolling(2 * k + 1, center=True).min()
    piv = l.where(is_lo)
    d["sup"] = piv.ffill().shift(k)                                   # son onaylı destek
    d["sup_prev"] = piv.dropna().shift(1).reindex(d.index).ffill().shift(k)  # ondan önceki destek
    d["sup_bounce"] = (l <= d.sup + 0.5 * d.atr) & (c > d.sup) & (c > c.shift())
    d["higher_low"] = d.sup > d.sup_prev
    # Pine'daki AlphaTrend (1, 14): filtrelenmiş AL/SAT ve çizgi
    d["at_line"], _sig = alphatrend_pine(h.values.astype(float), l.values.astype(float), c.values.astype(float), v.values.astype(float))
    d["atf_buy"], d["atf_sell"] = _sig == 1, _sig == -1
    d["st_flip_up"] = (d.st == 1) & (d.st.shift() == -1)
    # Ichimoku (geleceğe kaydırma yok: bulut bugün için 26 gün önce hesaplanan değer)
    tenkan = (h.rolling(9).max() + l.rolling(9).min()) / 2
    kijun = (h.rolling(26).max() + l.rolling(26).min()) / 2
    span_a = ((tenkan + kijun) / 2).shift(26)
    span_b = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    d["tenkan"], d["kijun"] = tenkan, kijun
    d["cloud_top"] = np.maximum(span_a, span_b)
    d["above_cloud"] = c > d.cloud_top
    d["tk_cross"] = (tenkan > kijun) & (tenkan.shift() <= kijun.shift())
    # MACD
    m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    d["macd_h"] = m - m.ewm(span=9, adjust=False).mean()
    # hacim akışı
    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
    d["obv_hi"] = obv >= obv.rolling(55).max()
    mfm = ((c - l) - (h - c)) / (h - l).replace(0, np.nan)
    d["cmf"] = (mfm * v).rolling(20).sum() / v.rolling(20).sum()
    # dar gün / iç mum
    rng = h - l
    d["nr7"] = rng == rng.rolling(7).min()
    d["inside"] = (h < h.shift()) & (l > l.shift())
    # endekse göre göreli güç (63 gün)
    d["rs63"] = c.pct_change(63) - d.xu100.pct_change(63)
    d["ret5"] = c.pct_change(5)
    # WaveTrend & AlphaTrend
    ap = (h + l + c) / 3
    esa = pine_ema(ap, 10)
    dd = pine_ema((ap - esa).abs(), 10)
    d["wt1"] = pine_ema((ap - esa) / (0.015 * dd), 21)
    d["wt2"] = d.wt1.rolling(4).mean()
    d["at"], d["at_buy"], d["at_sell"] = alphatrend(d)
    d["trend"] = (c > d.sma200) & (d.sma50 > d.sma200)
    return d
