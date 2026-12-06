"""Seçilen sistemi tek bir hisse için canlı veriyle çalıştırır (grafik indikatörü ve backtest bunu kullanır)."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .indicators import features
from .intraday import days_since_daily_event, intraday_features, wt_dip_event
from .system import simulate, summarize
from .system_active import SYSTEMS

LIQUID_FILE = Path(__file__).resolve().parent.parent / "data" / "liquid200.json"
HISTORY_FILE = Path(__file__).resolve().parent.parent / "data" / "liquid_history.json"
_HIST = None


def liquid_mask(ticker: str, dates: pd.DatetimeIndex, in_uni_now: bool) -> np.ndarray:
    """Her gün o günkü likit 200'de miydi? Geçmiş: kayıtlı aralıklar; kayıttan sonrası: güncel liste."""
    global _HIST
    if _HIST is None:
        _HIST = json.loads(HISTORY_FILE.read_text(encoding="utf-8")) if HISTORY_FILE.exists() else {"date": None, "intervals": {}}
    m = np.zeros(len(dates), bool)
    for a, b in _HIST["intervals"].get(ticker, []):
        m |= (dates >= pd.Timestamp(a)) & (dates <= pd.Timestamp(b))
    if _HIST["date"]:
        m |= (dates > pd.Timestamp(_HIST["date"])) & in_uni_now
    else:
        m[:] = in_uni_now
    return m


def liquid_universe() -> dict:
    if not LIQUID_FILE.exists():
        return {"date": None, "tickers": []}
    return json.loads(LIQUID_FILE.read_text(encoding="utf-8"))


_XU = {"key": None, "s": None}


def xu100_series(db) -> pd.Series:
    """BIST 100 günlük serisi: gerçek değer (END_DEGER) varsa o, yoksa tüm hisselerde fiyat/endeks-bazlı fiyat medyanı."""
    key = db.conn.execute("SELECT MAX(date), COUNT(*) FROM price_history").fetchone()
    if _XU["key"] == key:
        return _XU["s"]
    exact = pd.read_sql_query("SELECT date, AVG(index_value) v FROM price_history WHERE index_value > 0 GROUP BY date", db.conn)
    proxy = pd.read_sql_query("SELECT date, close / index_rel AS v FROM price_history WHERE index_rel > 0 AND close > 5", db.conn)
    proxy = proxy.groupby("date").v.median()
    s = proxy.copy()
    if len(exact):
        ex = exact.set_index("date").v
        s.loc[ex.index] = ex
    s.index = pd.to_datetime(s.index)
    s = s.sort_index()
    _XU.update(key=key, s=s)
    return s


def frame(rows: list[dict], xu: pd.Series | None = None) -> pd.DataFrame:
    """Fiyat satırlarından günlük özellik tablosu. xu: ortak BIST 100 serisi (yoksa hissenin kendi alanlarından)."""
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df.date)
    df = df.set_index("date").sort_index()
    if xu is not None:
        xu = xu.reindex(df.index).ffill()
    elif "index_value" in df and df.index_value.notna().mean() > 0.9:
        xu = df.index_value.astype(float).ffill()
    else:
        xu = (df.close / df.index_rel.replace(0, np.nan)).astype(float).ffill()
    mkt = pd.DataFrame({"xu100": xu, "mkt_up": xu > xu.rolling(50).mean()})
    base = df[["close", "high", "low", "volume"]].astype(float)
    return features(base, mkt)


def _epoch(ts: pd.DatetimeIndex) -> list[int]:
    """Saatlik mum zamanı -> grafikle aynı sayı (İstanbul saatine kaydırılmış epoch saniye)."""
    return [int((t - pd.Timestamp("1970-01-01")).total_seconds()) for t in ts]


def run_system(ticker: str, rows: list[dict], sys_id: str = "daily", hourly: pd.DataFrame | None = None, xu: pd.Series | None = None) -> dict:
    """Sistemi hisse için çalıştırır. sys_id: 'daily' (günlük) | 'short' (2 saatlik; hourly = saatlik OHLCV gerekir)."""
    sysd = SYSTEMS[sys_id]
    spec = sysd["spec"]
    uni = liquid_universe()
    in_uni = ticker in set(uni["tickers"])
    out = {
        "system": {"id": sys_id, "tf": sysd["tf"], "name": spec.name, "description": spec.description,
                   "entry_rules": spec.entry_rules(), "exit_rules": spec.exit_text or spec.exit.label(), "research": sysd["research"]},
        "ticker": ticker, "liquid": in_uni, "liquid_date": uni["date"], "liquid_count": len(uni["tickers"]),
    }
    if len(rows) < 260:
        out.update(trades=[], stats=summarize(np.array([])), error="Yeterli fiyat geçmişi yok (en az ~1 yıl gerekli)")
        return out
    dd = frame(rows, xu)
    dd["liq_ok"] = liquid_mask(ticker, dd.index, in_uni)
    if sys_id == "daily":
        d = dd
        stamps = [x.strftime("%Y-%m-%d") for x in d.index]
    else:
        if hourly is None or len(hourly) < 300:
            out.update(trades=[], stats=summarize(np.array([])), error="Saatlik veri alınamadı")
            return out
        d = intraday_features(hourly, int(sysd["tf"][:-1]), dd[["xu100", "mkt_up", "rs63", "liq_ok"]])
        d["wtdip_days"] = days_since_daily_event(wt_dip_event(dd, -40), d.index)
        stamps = _epoch(d.index)
    ent = spec.entry_mask(d) & d.liq_ok.fillna(False).values.astype(bool)
    trades = simulate(d, ent, spec.exit, detail=True)
    for t in trades:
        t["entry_date"], t["exit_date"] = stamps[t["i"]], stamps[t["j"]]
        t["stop_dates"] = stamps[t["i"]: t["i"] + len(t["stop_path"])]
    closed = [t for t in trades if not t["open"]]
    rets = np.array([t["ret"] for t in closed])
    checks = [{"rule": name, "ok": bool(m)} for name, m in zip(spec.entry_rules(), spec.condition_values(d, -1))]
    open_t = next((t for t in trades if t["open"]), None)
    out.update(trades=trades, stats=summarize(rets), last_date=stamps[-1], last_close=float(d.close.iloc[-1]),
               today={"entry_signal": bool(ent[-1]), "checks": checks, "open": open_t})
    return out
