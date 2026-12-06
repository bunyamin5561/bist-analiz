"""Sinyal sistemi: temel girişler, filtreler, çıkış kuralları ve işlem simülasyonu.

Araştırma (research/) ve uygulama (grafik, backtest, tarayıcı) bu dosyayı ortak kullanır.
Varsayım: sinyal günlük kapanışta oluşur, işlem kapanış seansında kapanış fiyatından yapılır.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

COST = 0.003  # alış+satış toplam: komisyon + kayma


BASES = {
    "K55": lambda d: (d.close > d.hh55) & (d.vratio > 1.5),
    "K120": lambda d: (d.close > d.hh120) & (d.vratio > 1.5),
    "K20h2": lambda d: (d.close > d.hh20) & (d.vratio > 2.0),
    "SQZ": lambda d: d.sq_recent & ~d.sqz & (d.close > d.kc_hi),
    "STflip": lambda d: d.st_flip_up,
    "PB20": lambda d: d.trend & (d.low <= d.ema20) & (d.close > d.ema20) & (d.close > d.close.shift()),
    "TK": lambda d: d.tk_cross & d.above_cloud,
    "MACDx": lambda d: (d.macd_h > 0) & (d.macd_h.shift() <= 0),
    "TLB": lambda d: d.tl_break,
    "SUPB": lambda d: d.sup_bounce,
    "HLB": lambda d: d.sup_bounce & d.higher_low,
    "ATF": lambda d: d.atf_buy,
}
BASE_NAMES = {"K55": "55g zirve kırılımı + hacim≥1,5x", "K120": "120g zirve kırılımı + hacim≥1,5x",
              "K20h2": "20g zirve kırılımı + hacim≥2x", "SQZ": "Squeeze (BB-Keltner) kırılımı",
              "STflip": "Supertrend yukarı döndü", "PB20": "Trendde EMA20'ye geri çekilip yukarı kapanış",
              "TK": "Ichimoku TK kesişimi bulut üstünde", "MACDx": "MACD histogram pozitife döndü",
              "TLB": "Düşen trend çizgisi yukarı kırıldı",
              "SUPB": "Destekten dönüş (dibe 0,5 ATR yakın, yükselişle kapanış)",
              "HLB": "Yükselen dipten (yükselen destek) dönüş",
              "ATF": "AlphaTrend (1, 14) AL sinyali"}
FILTERS = {
    "sma200": ("Fiyat>200g ort.", lambda d: d.close > d.sma200),
    "mkt": ("BIST100>50g ort.", lambda d: d.mkt_up),
    "rs": ("Göreli güç (63g) > 0", lambda d: d.rs63 > 0),
    "rs10": ("Göreli güç (63g) > %10", lambda d: d.rs63 > 0.10),
    "adx": ("ADX>25 ve +DI>-DI", lambda d: (d.adx > 25) & (d.pdi > d.mdi)),
    "cmf": ("CMF>0,05", lambda d: d.cmf > 0.05),
    "obv": ("OBV 55g zirvede", lambda d: d.obv_hi),
    "cloud": ("Ichimoku bulutu üstünde", lambda d: d.above_cloud),
    "lowvol": ("Volatilite düşük (ATR/fiyat<%4)", lambda d: d.natr < 0.04),
    "st": ("Supertrend yukarı", lambda d: d.st == 1),
    "near52": ("52H zirveye %10 yakın", lambda d: d.near52 > 0.90),
    "notext": ("Aşırı uzamamış (fiyat<EMA20+3ATR)", lambda d: d.close < d.ema20 + 3 * d.atr),
    "contract": ("Önceki gün volatilite daralmış (ATR10/ATR50<0,8)", lambda d: d.contract),
    "strong": ("Güçlü kapanış (gün içi aralığın üst %30'u)", lambda d: d.clv >= 0.7),
    "vol": ("Hacim ≥ 1,5 × 20 mum ortalaması", lambda d: d.vratio >= 1.5),
    "rsi50": ("RSI(14) 50'nin üstünde", lambda d: d.rsi14 > 50),
    "near_at": ("Kapanış AlphaTrend çizgisine ≤ 1,5 ATR yakın", lambda d: (d.close - d.at_line) <= 1.5 * d.atr),
    "wtdip5": ("Günlük WaveTrend −40 altından yukarı kesti (son 5 gün)", lambda d: d.wtdip_days <= 5),
}


@dataclass(frozen=True)
class Exit:
    stop: float | None = 2.0      # giriş - k*ATR
    target: float | None = None   # giriş + k*ATR
    trail: float | None = None    # en yüksek - k*ATR (Chandelier)
    be: float | None = None       # +k*ATR olunca stop başabaşa
    hold: int = 60
    signal: str | None = None     # 'st' supertrend dönüşü, 'ema20' altı kapanış, 'at' AlphaTrend SAT

    def label(self):
        p = []
        if self.stop: p.append(f"stop {self.stop}ATR")
        if self.target: p.append(f"hedef {self.target}ATR")
        if self.trail: p.append(f"iz süren {self.trail}ATR")
        if self.be: p.append(f"+{self.be}ATR'de başabaş")
        if self.signal and self.signal.startswith("col:"): p.append(self.signal[4:] + " olunca")
        elif self.signal: p.append({"st": "Supertrend(10,3) dönerse", "st2": "Supertrend(10,2) dönerse", "ema20": "EMA20 altı kapanışta",
                                  "at": "AlphaTrend SAT'ta", "kijun": "Kijun altı kapanışta", "atf": "AlphaTrend SAT'ta"}[self.signal])
        p.append(f"en çok {self.hold} gün")
        return ", ".join(p)


def exits() -> list[Exit]:
    X = []
    for st in (1.5, 2.0, 3.0):
        for tg in (3.0, 4.0, 6.0):
            X.append(Exit(stop=st, target=tg, hold=40))
    for st in (2.0, 3.0):
        for tr in (2.0, 3.0, 4.0):
            X.append(Exit(stop=st, trail=tr, hold=120))
            X.append(Exit(stop=st, trail=tr, be=1.5, hold=120))
    X.append(Exit(stop=2.0, signal="st", hold=120))
    X.append(Exit(stop=1.5, signal="st", hold=120))
    X.append(Exit(stop=3.0, signal="st", hold=120))
    X.append(Exit(stop=2.0, signal="st2", hold=120))
    X.append(Exit(stop=2.0, signal="kijun", hold=120))
    X.append(Exit(stop=2.0, trail=5.0, hold=120))
    X.append(Exit(stop=2.0, signal="st", trail=5.0, hold=120))
    X.append(Exit(stop=2.0, signal="ema20", hold=60))
    X.append(Exit(stop=3.0, target=6.0, trail=3.0, hold=80))
    return X


def _exit_signal(d: pd.DataFrame, x: Exit):
    if x.signal and x.signal.startswith("col:"):  # özellik tablosundaki herhangi bir bool sütun
        return d[x.signal[4:]].fillna(False).values.astype(bool)
    if x.signal == "st":
        return (d.st == -1).values
    if x.signal == "ema20":
        return (d.close < d.ema20).values
    if x.signal == "at":
        return d.at_sell.values
    if x.signal == "st2":
        return (d.st2 == -1).values
    if x.signal == "kijun":
        return (d.close < d.kijun).values
    if x.signal == "atf":
        return d.atf_sell.values
    return None


def simulate(d: pd.DataFrame, ent: np.ndarray, x: Exit, detail: bool = False) -> list:
    """İşlem simülasyonu. Pozisyon açıkken yeni giriş yok.

    detail=False: (giriş i, çıkış j, net getiri, neden) demetleri (araştırma için hızlı).
    detail=True : sözlükler; günlük stop yolu ve hâlâ açık pozisyon (open=True) dahil (uygulama için).
    """
    c, h, l, a = d.close.values, d.high.values, d.low.values, d.atr.values
    sig = _exit_signal(d, x)
    n, out = len(c), []
    idx = np.flatnonzero(ent)
    k = 0
    while k < len(idx):
        i = idx[k]
        if np.isnan(a[i]) or (i >= n - 1 and not detail):
            k += 1
            continue
        e, A = c[i], a[i]
        stop = e - x.stop * A if x.stop else -np.inf
        tgt = e + x.target * A if x.target else np.inf
        hi = e
        px, why, j = None, "süre", i
        path = [stop]
        for j in range(i + 1, min(n, i + 1 + x.hold)):
            if l[j] <= stop:
                px, why = (stop if h[j] >= stop else (h[j] + l[j]) / 2), "stop"
                break
            if h[j] >= tgt:
                px, why = tgt, "hedef"
                break
            if sig is not None and sig[j]:
                px, why = c[j], "sinyal"
                break
            hi = max(hi, h[j])
            if x.trail:
                stop = max(stop, hi - x.trail * A)
            if x.be and hi >= e + x.be * A:
                stop = max(stop, e * 1.003)
            path.append(stop)
        is_open = px is None and j == n - 1 and (j - i) < x.hold
        if px is None:
            px = c[j]
        if not detail:
            out.append((i, j, px / e - 1 - COST, why))
        else:
            out.append({"i": int(i), "j": int(j), "entry": float(e), "exit": float(px), "ret": float(px / e - 1 - COST),
                        "why": "açık" if is_open else why, "open": bool(is_open), "atr": float(A),
                        "stop0": float(e - x.stop * A) if x.stop else None,
                        "target": float(tgt) if x.target else None,
                        "stop_now": float(stop) if np.isfinite(stop) else None,
                        "stop_path": [float(v) if np.isfinite(v) else None for v in path],
                        "days_left": int(x.hold - (j - i)) if is_open else 0})
        while k < len(idx) and idx[k] <= j:
            k += 1
    return out


def run_trades(d: pd.DataFrame, ent: np.ndarray, x: Exit) -> list[tuple]:
    """(giriş indeksi, çıkış indeksi, net getiri, neden) listesi — araştırmada kullanılan hızlı yol."""
    return simulate(d, ent, x)


def summarize(rets: np.ndarray) -> dict:
    if len(rets) == 0:
        return {"n": 0, "win": 0, "avg": 0, "pf": 0, "aw": 0, "al": 0, "med": 0, "avg_cap": 0, "pf_cap": 0}
    w, lo = rets[rets > 0], rets[rets <= 0]
    capped = np.minimum(rets, 0.5)  # aykırı dev kazançların etkisini sınırla
    wc = capped[capped > 0]
    return {"n": len(rets), "win": len(w) / len(rets), "avg": float(rets.mean()),
            "med": float(np.median(rets)), "avg_cap": float(capped.mean()),
            "pf_cap": float(wc.sum() / -lo.sum()) if lo.sum() < 0 else 9.99,
            "pf": float(w.sum() / -lo.sum()) if lo.sum() < 0 else 9.99,
            "aw": float(w.mean()) if len(w) else 0, "al": float(lo.mean()) if len(lo) else 0}


@dataclass(frozen=True)
class SystemSpec:
    name: str
    base: str
    filters: tuple = ()
    exit: Exit = field(default_factory=Exit)
    description: str = ""
    rule_names: tuple = ()   # periyoda uygun okunur adlar (boşsa varsayılan adlar)
    exit_text: str = ""      # çıkış kuralının okunur hali (boşsa Exit.label())

    def entry_mask(self, d: pd.DataFrame) -> np.ndarray:
        m = BASES[self.base](d).fillna(False).values
        for f in self.filters:
            m = m & FILTERS[f][1](d).fillna(False).values
        return m

    def condition_values(self, d: pd.DataFrame, i: int = -1) -> list[bool]:
        """Belirli bir gün için her giriş şartının sağlanıp sağlanmadığı (temel + filtreler)."""
        vals = [bool(BASES[self.base](d).fillna(False).iloc[i])]
        vals += [bool(FILTERS[f][1](d).fillna(False).iloc[i]) for f in self.filters]
        return vals

    def entry_rules(self) -> list[str]:
        if self.rule_names:
            return list(self.rule_names)
        return [BASE_NAMES[self.base]] + [FILTERS[f][0] for f in self.filters]
