"""Tarayıcı arayüzü için yerel web sunucusu (sadece 127.0.0.1, ek bağımlılık yok).

Çalıştırma:
    python -m bist_analiz.web.server           # tarayıcıyı da açar
    python -m bist_analiz.web.server --no-browser --port 8765
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
import webbrowser
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import requests

from ..core.forecast import Assumptions, forecast
from ..core.ratios import compute_ratios, piotroski_f_score
from ..core.score import base_metrics, score_company, sector_medians, windows
from ..core.statements import NUMERIC_FIELDS, FinancialPeriod, ttm
from ..core.valuation.dcf import dcf, sensitivity
from ..core.valuation.multiples import market_multiples
from ..data.db import DEFAULT_DB, Database, start_watchdog
from ..core.live import liquid_universe, run_system, xu100_series
from ..data.isyatirim import IsYatirimClient
from ..data import at_store, fund_holdings
from ..data import dividends as dividend_data
from . import at_api, market

DRAW_DIR = Path(DEFAULT_DB).parent / "drawings"


def collect_dips() -> dict:
    """Tüm tarayıcılardan gelen DİP işaretlerini tek listede topla ve dips.json'a yaz (araştırma girdisi)."""
    out = []
    for f in sorted(DRAW_DIR.glob("*/draw-*.json")):
        m = re.fullmatch(r"draw-([A-Z0-9.]+)-([a-z]+)(-intra)?", f.stem)
        try:
            items = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for it in items:
            if it.get("type") == "dip" and it.get("pts"):
                t, p = it["pts"][0]["t"], it["pts"][0]["p"]
                when = (datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M") if isinstance(t, (int, float)) else t)
                out.append({"ticker": m.group(1), "unit": m.group(2), "tf": it.get("tf") or ("1h" if m.group(3) else "1d"),
                            "time": when, "price": p, "client": f.parent.name})
    out.sort(key=lambda x: (x["ticker"], x["tf"], x["time"]))
    res = {"updated": datetime.now().isoformat(timespec="seconds"), "count": len(out),
           "tickers": len({x["ticker"] for x in out}), "dips": out}
    DRAW_DIR.mkdir(parents=True, exist_ok=True)
    (DRAW_DIR / "dips.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def collect_draw_alerts(client_dir: Path) -> list[dict]:
    """Bir istemcinin 🔔 alarm kurulmuş çizimleri (yalnız TL fiyat grafiği): GitHub Actions'taki Telegram kontrolü için."""
    out = []
    for f in sorted(client_dir.glob("draw-*-close*.json")):
        m = re.fullmatch(r"draw-([A-Z0-9.]+)-close(-intra)?", f.stem)
        if not m:
            continue
        try:
            items = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for it in items:
            if it.get("alert") and it.get("type") in ("trend", "ray", "hline", "channel") and it.get("pts"):
                out.append({"id": it["id"], "sym": m.group(1), "type": it["type"], "pts": it["pts"],
                            "tf": it.get("alertTf") or ("1h" if m.group(2) else "D"), "created": it.get("created")})
    out.sort(key=lambda a: (a["sym"], a["id"]))
    return out
from ..data.refresh import HISTORY_YEARS, refresh_prices
from ..data.sync import sync

STATIC = Path(__file__).parent / "static"
DB_PATH = DEFAULT_DB


def _db() -> Database:
    return Database(DB_PATH)


# ---------- veri hazırlama ----------

def _ttm_pair(periods: list[FinancialPeriod]) -> tuple[FinancialPeriod | None, FinancialPeriod | None]:
    cur = ttm(periods) if len(periods) >= 4 else None
    prev = ttm(periods[:-4]) if len(periods) >= 8 else None
    return cur, prev


# bilançonun açıklanmasına kadar geçen süre (gün): o tarihten önce piyasa eski TTM'yi biliyordu
REPORT_LAG = {1: 60, 2: 60, 3: 60, 4: 75}
HIST_MULTIPLES = ("piyasa_degeri", "firma_degeri", "fk", "pd_dd", "fd_favok", "fd_satis")


def multiples_history(db: Database, ticker: str) -> dict:
    """Haftalık tarihsel piyasa çarpanları (şirket sayfasında karta gelince açılan grafik).

    Piyasa değeri = düzeltilmiş kapanış × bugünkü hisse sayısı (bölünme/bedelsiz düzeltilmiş fiyatla tutarlı).
    Her tarihte o gün açıklanmış son TTM kullanılır: çeyrek sonu + REPORT_LAG gün (son dönem veride varsa
    açıklanmıştır, en geç son fiyat gününden itibaren geçerli sayılır).
    """
    periods = sorted(db.periods(ticker), key=lambda p: p.period)
    bars = db.price_history(ticker)
    if len(periods) < 4 or not bars:
        return {"ticker": ticker, "dates": [], **{k: [] for k in HIST_MULTIPLES}}
    shares = periods[-1].shares_outstanding
    ttms = []
    for i in range(3, len(periods)):
        p = periods[i]
        end = date(p.year, p.quarter * 3, 1) + timedelta(days=31)
        end = end.replace(day=1) - timedelta(days=1)  # çeyrek sonu
        ttms.append(((end + timedelta(days=REPORT_LAG[p.quarter])).isoformat(), ttm(periods[i - 3:i + 1])))
    ttms[-1] = (min(ttms[-1][0], bars[-1]["date"]), ttms[-1][1])
    # haftalık örnek: her haftanın son işlem günü + son gün
    weekly, last_wk = [], None
    for b in bars:
        wk = date.fromisoformat(b["date"]).isocalendar()[:2]
        if weekly and wk == last_wk:
            weekly[-1] = b
        else:
            weekly.append(b)
        last_wk = wk
    out = {"ticker": ticker, "dates": [], **{k: [] for k in HIST_MULTIPLES}}
    j = -1
    for b in weekly:
        while j + 1 < len(ttms) and ttms[j + 1][0] <= b["date"]:
            j += 1
        if j < 0 or not b.get("close"):
            continue
        t = ttms[j][1]
        m = market_multiples(replace(t, shares_outstanding=shares), b["close"])  # bugünkü hisse sayısıyla
        out["dates"].append(b["date"])
        for k in HIST_MULTIPLES:
            out[k].append(m.get(k))
    return out


def company_summary(db: Database, ticker: str) -> dict | None:
    periods = db.periods(ticker)
    info = db.company(ticker) or {"ticker": ticker, "name": ticker, "sector": "", "market_cap_mn": None, "updated": None}
    price = db.latest_price(ticker)
    cur, prev = _ttm_pair(periods)
    if cur is None:
        return None
    ratios = compute_ratios(cur, prev)
    multiples = market_multiples(cur, price) if price else {}
    return {
        **info,
        "price": price,
        "ttm_period": cur.period,
        "ratios": ratios,
        "multiples": multiples,
        "piotroski": piotroski_f_score(cur, prev) if prev else None,
        "ttm": {
            "revenue": cur.revenue, "ebitda": cur.ebitda, "ebit": cur.ebit, "net_income": cur.net_income,
            "net_debt": cur.net_debt, "equity": cur.equity, "fcf": cur.free_cash_flow,
            "shares": cur.shares_outstanding, "capex": cur.capex, "depreciation": cur.depreciation,
        },
        "quarters": [
            {
                "period": p.period, **{k: getattr(p, k) for k in NUMERIC_FIELDS},
                "ebitda": p.ebitda, "fcf": p.free_cash_flow, "net_debt": p.net_debt, "total_debt": p.total_debt,
            }
            for p in periods
        ],
    }


_SCORES: dict = {"key": None, "data": {}}


def all_scores(db: Database) -> dict[str, dict]:
    """Tüm şirketlerin 100 puanlık temel analiz puanı (sektör medyanları birlikte hesaplanır). Veri değişene dek önbellekte."""
    key = db.conn.execute("SELECT max(updated), count(*) FROM companies").fetchone()
    key = (key, db.conn.execute("SELECT max(date) FROM prices").fetchone())
    if _SCORES["key"] == key:
        return _SCORES["data"]
    base = []
    for t in db.tickers():
        per, price = db.periods(t), db.latest_price(t)
        w = windows(per) if price else None
        if not w:
            continue
        info = db.company(t) or {}
        base.append({"ticker": t, "sector": info.get("sector", ""), "per": per, "price": price, **base_metrics(w, price)})
    med = sector_medians(base)
    out = {}
    for b in base:
        try:
            r = score_company(b["per"], b["price"], b["sector"], med.get(b["sector"], {}))
        except Exception as e:  # tek şirket hatası tümünü durdurmasın
            r = {"score": None, "error": str(e)}
        if r:
            r["sector_medians"] = med.get(b["sector"], {})
            out[b["ticker"]] = r
    _SCORES.update(key=key, data=out)
    return out


def screener(db: Database) -> list[dict]:
    scores = all_scores(db)
    rows = []
    for t in db.tickers():
        try:
            s = company_summary(db, t)
        except ValueError:
            continue
        if not s:
            continue
        m, r = s["multiples"], s["ratios"]
        q = s["quarters"]

        def ttm_growth(k):  # son 4 çeyrek toplamı / önceki 4 çeyrek toplamı − 1 (önceki dönem pozitif olmalı)
            if len(q) < 8:
                return None
            a, b = sum(p[k] or 0 for p in q[-4:]), sum(p[k] or 0 for p in q[-8:-4])
            return a / b - 1 if b > 0 else None

        rows.append({
            "net_marj": r.get("net_marj"), "brut_marj": r.get("brut_marj"), "roa": r.get("roa"), "cari_oran": r.get("cari_oran"),
            "borc_ozkaynak": r.get("borc_ozkaynak"), "fcf_marji": r.get("fcf_marji"), "fd_satis": m.get("fd_satis"),
            "ev": m.get("firma_degeri"), "mcap_db": m.get("piyasa_degeri"), "ebitda": s["ttm"].get("ebitda"),
            "net_income": s["ttm"].get("net_income"), "equity": s["ttm"].get("equity"),
            "g_rev": ttm_growth("revenue"), "g_ni": ttm_growth("net_income"), "period": s["ttm_period"].replace("-TTM", ""),
            "g_ebitda": ttm_growth("ebitda"), "kaldirac": r.get("kaldirac"),
            # özkaynak büyümesi: son çeyrek / bir yıl önceki çeyrek
            "g_eq": (q[-1]["equity"] / q[-5]["equity"] - 1) if len(q) >= 5 and (q[-5]["equity"] or 0) > 0 else None,
            # bilanço (son çeyrek sonu)
            **{"b_" + k: q[-1].get(k) for k in ("cash", "current_assets", "total_assets", "total_debt", "net_debt",
                                                "total_liabilities", "equity")},
            # gelir tablosu ve nakit akımı: son 4 çeyrek toplamı
            **{"t_" + k: (sum(p.get(k) or 0 for p in q[-4:]) if len(q) >= 4 else None)
               for k in ("revenue", "gross_profit", "ebit", "ebitda", "net_income", "operating_cash_flow", "capex", "fcf",
                         "dividends_paid", "monetary_gain_loss")},
            "ticker": t, "name": s["name"], "sector": s["sector"], "price": s["price"],
            "market_cap": m.get("piyasa_degeri"), "fk": m.get("fk"), "pd_dd": m.get("pd_dd"),
            "fd_favok": m.get("fd_favok"), "roe": r["roe"], "favok_marji": r["favok_marji"],
            "net_borc_favok": r["net_borc_favok"], "piotroski": s["piotroski"],
            "score": (scores.get(t) or {}).get("score"), "grade": (scores.get(t) or {}).get("grade"),
            "score_missing": (scores.get(t) or {}).get("missing"),
        })
    return rows


def run_dcf(db: Database, body: dict) -> dict:
    ticker = body["ticker"]
    cur = ttm(db.periods(ticker))
    price = db.latest_price(ticker)
    years = int(body.get("years", 5))
    rev = cur.revenue or 1
    a = Assumptions(
        revenue_growth=[float(body["growth"])] * years,
        ebit_margin=float(body["margin"]),
        tax_rate=float(body.get("tax", 0.25)),
        da_pct_revenue=float(body.get("da_pct", cur.depreciation / rev)),
        capex_pct_revenue=float(body.get("capex_pct", cur.capex / rev)),
        nwc_pct_revenue=float(body.get("nwc_pct", 0.10)),
    )
    rate, tg = float(body["rate"]), float(body["tg"])
    fc = forecast(cur.revenue, cur.year, a)
    fcffs = [y.fcff for y in fc]
    res = dcf(fcffs, rate, tg, cur.net_debt, cur.shares_outstanding)
    rates = [round(rate + d, 4) for d in (-0.04, -0.02, 0, 0.02, 0.04)]
    growths = [round(tg + d, 4) for d in (-0.04, -0.02, 0, 0.02, 0.04)]
    return {
        "enterprise_value": res.enterprise_value, "equity_value": res.equity_value,
        "per_share": res.per_share, "terminal_share": res.terminal_share,
        "price": price, "upside": (res.per_share / price - 1) if price else None,
        "forecast": [{"year": y.year, "revenue": y.revenue, "ebit": y.ebit, "fcff": y.fcff} for y in fc],
        "sensitivity": {"rates": rates, "growths": growths,
                        "values": sensitivity(fcffs, rates, growths, cur.net_debt, cur.shares_outstanding)},
    }


# ---------- fiyat geçmişi ----------

_PRICE_FETCHED: dict[str, date] = {}
_PRICE_LOCK = threading.Lock()


def price_history(db: Database, ticker: str, years: int = HISTORY_YEARS) -> dict:
    """Günde bir kez fiyatı günceller (son günler; düzeltme değişmişse tüm geçmiş). Ağ hatasında kayıtlı veri döner."""
    today = date.today()
    error = None
    with _PRICE_LOCK:
        fresh = _PRICE_FETCHED.get(ticker) == today
    if not fresh:
        try:
            refresh_prices(db, ticker, years=years)
            with _PRICE_LOCK:
                _PRICE_FETCHED[ticker] = today
        except Exception as e:
            error = f"Fiyatlar güncellenemedi, kayıtlı veri gösteriliyor: {e}"
    return {"ticker": ticker, "bars": db.price_history(ticker), "error": error}


_INTRADAY: dict[str, tuple[float, list[dict]]] = {}
INTRADAY_TTL = 600  # saniye


def intraday(ticker: str) -> dict:
    """Yahoo Finance'ten 2 yıllık saatlik mumlar (resmi olmayan kaynak, ~15 dk gecikmeli, düzeltilmemiş fiyat).

    Zaman damgası İstanbul saatine kaydırılır (grafik UTC gösterir, böylece yerel saat görünür).
    Hacmi 0 olan kapanış seansı satırı atlanır. 10 dakika bellekte önbelleklenir.
    """
    now = time.time()
    with _PRICE_LOCK:
        hit = _INTRADAY.get(ticker)
    if hit and now - hit[0] < INTRADAY_TTL:
        return {"ticker": ticker, "bars": hit[1]}
    resp = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}.IS",
        params={"interval": "60m", "range": "730d"},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}, timeout=30,
    )
    resp.raise_for_status()
    res = (resp.json().get("chart", {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        raise ValueError("Saatlik veri bulunamadı")
    off = res["meta"].get("gmtoffset", 10800)
    q = res["indicators"]["quote"][0]
    bars = []
    for i, ts in enumerate(res["timestamp"]):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        if None in (o, h, l, c) or not v:
            continue
        bars.append({"t": ts + off, "o": o, "h": h, "l": l, "c": c, "v": v})
    with _PRICE_LOCK:
        _INTRADAY[ticker] = (now, bars)
    return {"ticker": ticker, "bars": bars}


_TODAY: dict = {}


def _bist_tick(p: float) -> float:
    """BIST pay fiyat adımı."""
    for lim, step in ((20, 0.01), (50, 0.02), (100, 0.05), (250, 0.1), (500, 0.25), (1000, 0.5), (2500, 1.0)):
        if p < lim:
            return step
    return 2.5


def today_bars(ticker: str) -> dict:
    """Gün içi 5 dakikalık mumlar ve günün özeti (Yahoo, ~15 dk gecikmeli). 2 dakika önbellek.

    Taban/tavan önceki kapanışın ±%10'u, fiyat adımına yuvarlanır (yaklaşık; borsanın ilan ettiği değerle farklı olabilir).
    """
    now = time.time()
    with _PRICE_LOCK:
        hit = _TODAY.get(ticker)
    if hit and now - hit[0] < 120:
        return hit[1]
    resp = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}.IS",
        params={"interval": "5m", "range": "1d"},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}, timeout=20,
    )
    resp.raise_for_status()
    res = (resp.json().get("chart", {}).get("result") or [None])[0]
    if not res:
        raise ValueError("Gün içi veri bulunamadı")
    meta, off = res["meta"], res["meta"].get("gmtoffset", 10800)
    q = (res.get("indicators", {}).get("quote") or [{}])[0]
    bars = []
    for i, ts in enumerate(res.get("timestamp") or []):
        o, h, l, c, v = (q.get(k, [None] * (i + 1))[i] for k in ("open", "high", "low", "close", "volume"))
        if None in (o, h, l, c):
            continue
        bars.append({"t": ts + off, "o": o, "h": h, "l": l, "c": c, "v": v or 0})
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    out = {
        "ticker": ticker, "bars": bars, "price": meta.get("regularMarketPrice"), "prev_close": prev,
        "high": meta.get("regularMarketDayHigh"), "low": meta.get("regularMarketDayLow"),
        "volume_tl": sum(b["v"] * b["c"] for b in bars) or None,
        "time": (meta.get("regularMarketTime") or 0) + off,
    }
    if prev:
        st = _bist_tick(prev)
        out["floor"] = round(-(-prev * 0.9 // st) * st, 2)
        out["ceiling"] = round((prev * 1.1 // st) * st, 2)
    with _PRICE_LOCK:
        _TODAY[ticker] = (now, out)
    return out


def quotes(db: Database, tickers: list[str]) -> list[dict]:
    """İzleme listesi için son fiyat ve günlük değişim.

    Bugün tam geçmişi çekilmiş hisse için veritabanı, diğerleri için son 10 günlük kısa istek kullanılır.
    """
    today = date.today()
    out = []
    for t in tickers[:40]:
        with _PRICE_LOCK:
            fresh = _PRICE_FETCHED.get(t) == today
        bars = db.price_history(t, since=(today - timedelta(days=14)).isoformat()) if fresh else []
        if not fresh:
            try:
                bars = [{"date": b.date, "close": b.close} for b in
                        IsYatirimClient(delay=0).prices(t, today - timedelta(days=14), today)]
            except Exception:
                bars = db.price_history(t, since=(today - timedelta(days=14)).isoformat())
        last = bars[-1] if bars else None
        prev = bars[-2] if len(bars) > 1 else None
        out.append({
            "ticker": t, "close": last["close"] if last else None, "date": last["date"] if last else None,
            "change": (last["close"] / prev["close"] - 1) if last and prev and prev["close"] else None,
        })
    return out


def hourly_frame(t: str):
    """Saatlik mumları (Yahoo, 10 dk önbellekli) DataFrame olarak döner; alınamazsa None."""
    import pandas as pd
    try:
        bars = intraday(t)["bars"]
    except Exception:
        return None
    if not bars:
        return None
    df = pd.DataFrame(bars)
    df.index = pd.to_datetime(df.t, unit="s")
    return df.rename(columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})[["open", "high", "low", "close", "volume"]]


# ---------- sistem tarayıcı (likit 200) ----------

SCAN_FILE = Path(__file__).resolve().parent.parent / "data" / "scan_last.json"


class ScanState:
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.done = self.total = 0
        self.last = ""
        self.result = json.loads(SCAN_FILE.read_text(encoding="utf-8")) if SCAN_FILE.exists() else None

    def snapshot(self) -> dict:
        with self.lock:
            return {"running": self.running, "done": self.done, "total": self.total, "last": self.last, "result": self.result}


SCAN = ScanState()


ALL_SYSTEMS = ("at1h",)  # yalnız ◆ Teyitli AlphaTrend (1s)


def start_scan(systems=ALL_SYSTEMS) -> bool:
    with SCAN.lock:
        if SCAN.running:
            return False
        SCAN.running, SCAN.done, SCAN.total, SCAN.last = True, 0, 0, ""

    def worker():
        db, client = _db(), IsYatirimClient(delay=0.25)
        tickers = liquid_universe()["tickers"]
        names = {c["ticker"]: c["name"] for c in db.companies()}
        prev = SCAN.result or {}
        out = {sid: {"signals": [], "open": [], "recent": []} for sid in systems}
        errors = []
        with SCAN.lock:
            SCAN.total = len(tickers)
        xu = None
        for k, t in enumerate(tickers, 1):
            try:
                with _PRICE_LOCK:
                    fresh = _PRICE_FETCHED.get(t) == date.today()
                if not fresh:
                    refresh_prices(db, t, client)
                    with _PRICE_LOCK:
                        _PRICE_FETCHED[t] = date.today()
                if xu is None:
                    xu = xu100_series(db)
                rows = db.price_history(t)
                for sid in systems:
                    r = run_system(t, rows, sid, hourly=hourly_frame(t) if sid != "daily" else None, xu=xu)
                    o = out[sid]
                    base = {"ticker": t, "name": names.get(t, ""), "date": r.get("last_date"), "close": r.get("last_close")}
                    if r.get("today", {}).get("entry_signal"):
                        o["signals"].append(base)
                    op = r.get("today", {}).get("open")
                    if op and not r["today"]["entry_signal"]:
                        o["open"].append(base | {"entry_date": op["entry_date"], "entry": op["entry"], "stop": op["stop_now"],
                                                 "days_left": op["days_left"], "ret": r["last_close"] / op["entry"] - 1,
                                                 "to_stop": r["last_close"] / op["stop_now"] - 1 if op["stop_now"] else None})
                    o["recent"] += [{"ticker": t, "entry_date": x["entry_date"], "exit_date": x["exit_date"], "ret": x["ret"],
                                     "why": x["why"]} for x in r.get("trades", []) if not x["open"]]
            except Exception as e:
                errors.append(f"{t}: {e}")
            with SCAN.lock:
                SCAN.done, SCAN.last = k, t
        res = {"time": datetime.now().isoformat(timespec="minutes"), "count": len(tickers), "errors": errors[:20]}
        for sid in ALL_SYSTEMS:
            if sid not in out:  # bu turda taranmayan sistemin son sonucu korunur
                if sid in prev:
                    res[sid] = prev[sid]
                continue
            o = out[sid]
            o["open"].sort(key=lambda x: str(x["entry_date"]), reverse=True)
            o["recent"] = sorted(o["recent"], key=lambda x: str(x["entry_date"]), reverse=True)[:8]
            o["time"] = res["time"]
            res[sid] = o
        SCAN_FILE.write_text(json.dumps(res, ensure_ascii=False, default=float), encoding="utf-8")
        with SCAN.lock:
            SCAN.running, SCAN.result = False, res

    threading.Thread(target=worker, daemon=True).start()
    return True


def auto_scan_loop():
    """İşlem günlerinde kapanıştan sonra (18:20) ve açılışta son tarama eskiyse kendiliğinden tarar."""
    import time as _t
    while True:
        try:
            now = datetime.now()
            res = SCAN.result
            last = datetime.fromisoformat(res["time"]) if res else None
            # en son işlem gününün kapanış sonrası anı
            close = now.replace(hour=18, minute=20, second=0, microsecond=0)
            if now < close:
                close -= timedelta(days=1)
            while close.weekday() >= 5:
                close -= timedelta(days=1)
            if (last is None or last < close) and not SCAN.running:
                start_scan()
            # kısa vade: işlem saatlerinde saatte bir
            elif now.weekday() < 5 and 10 <= now.hour < 19 and not SCAN.running:
                st = (SCAN.result or {}).get("at1h", {}).get("time")
                if not st or datetime.fromisoformat(st) < now - timedelta(minutes=60):
                    start_scan(("at1h",))
        except Exception:
            pass
        _t.sleep(300)


# ---------- arka plan güncelleme ----------

class SyncState:
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.stop = False
        self.done = 0
        self.total = 0
        self.last = ""
        self.message = ""

    def snapshot(self) -> dict:
        with self.lock:
            return {"running": self.running, "done": self.done, "total": self.total,
                    "last": self.last, "message": self.message}


SYNC = SyncState()


def running_jobs() -> list[dict]:
    """Süren veri çekme işleri (sayfanın sol üstündeki gösterge için)."""
    out = []

    def add(name, done, total, detail="", short=""):
        out.append({"name": name, "short": short or name, "done": done or 0, "total": total or 0, "detail": detail or ""})

    s = SYNC.snapshot()
    if s["running"]:
        add("Veri güncelleme", s["done"], s["total"], s["message"] or s["last"], "Veri")
    s = SCAN.snapshot()
    if s["running"]:
        add("Sistem taraması", s["done"], s["total"], s["last"], "Tarama")
    s = at_api.JOB.snapshot()
    if s["running"]:
        add("AlphaTrend " + ("en iyi ayar" if s["kind"] == "best" else "tarama"), s["done"], s["total"], s["cur"], "AlphaTrend")
    s = fund_holdings.status()
    if s["running"]:
        add("Fon raporları (KAP)", s.get("done"), s.get("total"), "" if fund_holdings.STATUS["running"] else "başka bir programda sürüyor", "Fon raporları")
    s = dict(dividend_data._BULK)
    if s["running"]:
        add("Temettü verisi", s["done"], s["total"], "İş Yatırım şirket kartları", "Temettü")
    return out



def start_sync(tickers: list[str] | None) -> bool:
    with SYNC.lock:
        if SYNC.running:
            return False
        SYNC.running, SYNC.stop, SYNC.done, SYNC.total, SYNC.message = True, False, 0, 0, ""

    def progress(i, n, t, s):
        with SYNC.lock:
            SYNC.done, SYNC.total, SYNC.last = i, n, f"{t}: {s}"

    def worker():
        try:
            # son 1 günde güncellenen şirketler atlanır: durdurup yeniden başlatınca kaldığı yerden devam eder
            st = sync(_db(), tickers, progress=progress, should_stop=lambda: SYNC.stop, stale_days=None if tickers else 1,
                       on_start=lambda i, n, t: progress(i, n, t, "çekiliyor…"))
            msg = f"Bitti. Başarılı {st['ok']}, atlanan {st['skipped']}, hatalı {st['failed']}"
        except Exception as e:
            msg = f"Hata: {e}"
        with SYNC.lock:
            SYNC.running, SYNC.message = False, msg

    threading.Thread(target=worker, daemon=True).start()
    return True


# ---------- HTTP ----------

def _clean(o):
    """NaN/inf JSON'a yazılamaz; None yapılır."""
    if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))):
        return None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # konsolu sessiz tut
        pass

    def _json(self, data, status=HTTPStatus.OK):
        body = json.dumps(_clean(data), ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static(self, name: str):
        path = (STATIC / name).resolve()
        if STATIC.resolve() not in path.parents or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}.get(path.suffix, "application/octet-stream")
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")  # güncellemeden sonra eski JS kullanılmasın
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path in ("/chart", "/grafik"):
                return self._static("chart.html")
            if path in ("/at", "/tarama"):
                return self._static("at.html")
            if path.startswith("/static/"):
                return self._static(path.removeprefix("/static/"))
            if path == "/api/companies":
                db = _db()
                have = set(db.tickers())
                return self._json([{**c, "has_data": c["ticker"] in have, "price": db.latest_price(c["ticker"])}
                                   for c in db.companies()])
            if path.startswith("/api/score/"):
                t = path.removeprefix("/api/score/").upper()
                r = all_scores(_db()).get(t)
                return self._json(r) if r else self._json({"error": f"{t} için puan hesaplanamadı (mali tablo yok)"}, 404)
            if path == "/api/dividend-summary":
                return self._json(dividend_data.summaries(_db()))
            if path.startswith("/api/dividends/"):
                t = path.removeprefix("/api/dividends/").upper()
                return self._json(dividend_data.dividend_view(t, _db().periods(t), force=parse_qs(urlparse(self.path).query).get("force", [""])[0] == "1"))
            if path.startswith("/api/fund-holdings/"):
                db, t = _db(), path.removeprefix("/api/fund-holdings/").upper()
                periods = db.periods(t)
                fund_holdings.maybe_auto_update()
                return self._json(fund_holdings.holdings(t, periods[-1].shares_outstanding if periods else None))
            if path.startswith("/api/multiples-history/"):
                return self._json(multiples_history(_db(), path.removeprefix("/api/multiples-history/").upper()))
            if path.startswith("/api/company/"):
                db, t = _db(), path.removeprefix("/api/company/").upper()
                s = company_summary(db, t)
                if s is None:  # finansal tablosu olmayan hisse (ör. bankalar): fiyat sayfası yine açılsın
                    info, price = db.company(t), db.latest_price(t)
                    if info or price:
                        s = {**(info or {"ticker": t, "name": t, "sector": "", "market_cap_mn": None, "updated": None}),
                             "price": price, "no_fin": True, "ttm_period": None, "ratios": {}, "multiples": {},
                             "piotroski": None, "ttm": {}, "quarters": []}
                return self._json(s) if s else self._json({"error": "Bu şirket için yeterli veri yok"}, HTTPStatus.NOT_FOUND)
            if path == "/api/quotes":
                q = parse_qs(urlparse(self.path).query).get("t", [""])[0]
                return self._json(quotes(_db(), [t.strip().upper() for t in q.split(",") if t.strip()]))
            if path == "/api/market":
                return self._json(market.market(_db()))
            if path == "/api/assets":
                g = parse_qs(urlparse(self.path).query).get("g", ["strip"])[0]
                return self._json(market.assets(g))
            if path == "/api/kap":
                return self._json(market.kap_news())
            if path == "/api/reports":
                return self._json(market.latest_reports(_db()))
            if path == "/api/dips":
                return self._json(collect_dips())
            if path == "/api/liquid":
                u = liquid_universe()
                names = {c["ticker"]: c["name"] for c in _db().companies()}
                return self._json({"date": u.get("date"), "tickers": [{"ticker": t, "name": names.get(t, "")} for t in u.get("tickers", [])]})
            if path == "/api/scan":
                return self._json(SCAN.snapshot())
            if path.startswith("/api/system/"):
                t = path.removeprefix("/api/system/").upper()
                sid = parse_qs(urlparse(self.path).query).get("id", ["daily"])[0]
                db = _db()
                ph = price_history(db, t)
                res = run_system(t, ph["bars"], sid, hourly=hourly_frame(t) if sid != "daily" else None, xu=xu100_series(db))
                if ph.get("error"):
                    res["data_warning"] = ph["error"]
                return self._json(res)
            if path.startswith("/api/today/"):
                return self._json(today_bars(path.removeprefix("/api/today/").upper()))
            if path.startswith("/api/intraday/"):
                return self._json(intraday(path.removeprefix("/api/intraday/").upper()))
            if path.startswith("/api/prices/"):
                return self._json(price_history(_db(), path.removeprefix("/api/prices/").upper()))
            if path == "/api/screener":
                return self._json(screener(_db()))
            if path == "/api/sync":
                return self._json(SYNC.snapshot())
            if path == "/api/jobs":
                return self._json(running_jobs())
            if path == "/api/draw-alerts":  # bu istemcinin GitHub'a ulaşmış (aynen) çizim alarmları: grafikte yeşil zil
                cid = parse_qs(urlparse(self.path).query).get("client", [""])[0]
                if not re.fullmatch(r"[a-z0-9]{4,16}", cid):
                    return self._json({"error": "geçersiz istemci"}, HTTPStatus.BAD_REQUEST)
                local = collect_draw_alerts(DRAW_DIR / cid)
                remote = {a.get("id"): a for a in at_store.remote_draw_alerts().get(cid) or []}
                return self._json({"synced": [a["id"] for a in local if remote.get(a["id"]) == a],
                                   "sync": at_store.SYNC.snapshot()})
            if path == "/api/at-pins":
                at_store.SYNC.pull_async()  # başka yerdeki değişiklikler bir sonraki açılışta görünür
                return self._json({"pins": at_store.load_pins(), "sync": at_store.SYNC.snapshot()})
            if path == "/api/at-best":
                q = parse_qs(urlparse(self.path).query)
                sym = q.get("s", [""])[0].upper()
                if q.get("cached", [""])[0]:  # yalnız saklı sonuç (grafik açılışı için, hesaplamaz)
                    return self._json({"symbol": sym, "best": at_store.fresh_best(sym)})
                if q.get("ensure", [""])[0]:  # saklı yoksa hesapla (AlphaTrend açıkken hisse en iyi ayarla açılsın)
                    return self._json({"symbol": sym, "best": at_store.fresh_best(sym) or at_api.compute_best(sym)})
                pen = float(q.get("pen", [at_api.A.PEN])[0])
                return self._json(at_api.best_table(sym, pen if 0 <= pen <= 10 else at_api.A.PEN, q.get("mode", ["adj"])[0]))
            if path == "/api/at-scan":
                snap = at_api.JOB.snapshot(parse_qs(urlparse(self.path).query).get("scope", [None])[0])
                res = snap.get("result")
                if res and res.get("rows"):  # hisse tarayıcıdaki 100 puanlık temel analiz puanı
                    err = None
                    try:
                        sc = all_scores(_db())
                    except Exception as e:  # sessizce boş bırakma: sayfada göster, günlüğe yaz
                        sc, err = {}, f"Puanlar hesaplanamadı: {e}"
                        print(f"[at-scan] {err}", flush=True)
                    snap["result"] = res | {"score_error": err, "rows": [r | {"fscore": (sc.get(r["sym"]) or {}).get("score"),
                                                          "grade": (sc.get(r["sym"]) or {}).get("grade")} for r in res["rows"]]}
                return self._json(snap)
            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as e:
            self._json({"error": str(e)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if path == "/api/drawings":
                cid = body.get("client") or "anon"
                if not re.fullmatch(r"[a-z0-9]{4,16}", cid):
                    return self._json({"error": "geçersiz istemci"}, HTTPStatus.BAD_REQUEST)
                d = DRAW_DIR / cid
                d.mkdir(parents=True, exist_ok=True)
                for k, items in (body.get("all") or {body.get("key", ""): body.get("items")}).items():
                    if re.fullmatch(r"draw-[A-Z0-9.]+-[a-z]+(-intra)?", k or "") and isinstance(items, list):
                        (d / f"{k}.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
                # 🔔 çizim alarmları: git pull/push beklemesin diye arka planda
                threading.Thread(target=lambda: at_store.save_draw_alerts(cid, collect_draw_alerts(d)), daemon=True).start()
                return self._json(collect_dips())
            if path == "/api/dcf":
                return self._json(run_dcf(_db(), body))
            if path == "/api/fund-holdings/update":  # KAP'tan yeni portföy raporlarını indir (arka planda)
                return self._json(fund_holdings.start_update(int(body.get("days") or 45)))
            if path == "/api/scan":
                return self._json({"started": start_scan(), **SCAN.snapshot()})
            if path == "/api/at-pins":
                return self._json(at_api.pins_post(body))
            if path == "/api/at-sync":  # GitHub'a gönderimi yeniden dene
                at_store.SYNC.schedule()
                return self._json(at_store.SYNC.snapshot())
            if path == "/api/at-scan":
                scope, kind = body.get("scope", "portfolio"), body.get("kind", "scan")
                names = {c["ticker"]: c["name"] for c in _db().companies()}
                if scope == "all":
                    syms = sorted(names)
                elif scope == "pins":
                    syms = sorted(at_store.load_pins())
                else:
                    syms = [s.strip().upper() for s in body.get("symbols") or [] if s.strip() and "/" not in s]
                started = at_api.JOB.start(kind if kind in ("scan", "best") else "scan", scope, syms, names)
                return self._json({"started": started, **at_api.JOB.snapshot(scope)})
            if path == "/api/sync":
                if body.get("stop"):
                    SYNC.stop = True
                    return self._json({"ok": True})
                started = start_sync(body.get("tickers") or None)
                return self._json({"started": started, **SYNC.snapshot()})
            self.send_error(HTTPStatus.NOT_FOUND)
        except (ValueError, KeyError) as e:
            self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
        except Exception as e:
            self._json({"error": str(e)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="BIST Analiz web arayüzü")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    url = f"http://127.0.0.1:{args.port}/"
    # Windows'ta SO_REUSEADDR aynı porta ikinci sunucunun bağlanmasına izin verir; kapat.
    ThreadingHTTPServer.allow_reuse_address = False
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        print(f"BIST Analiz zaten çalışıyor: {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        return
    print(f"BIST Analiz çalışıyor: {url}  (kapatmak için bu pencereyi kapatın)", flush=True)
    start_watchdog(DB_PATH, log=lambda m: print(m, flush=True))  # takılan veritabanı işlemlerini geri alır
    threading.Thread(target=at_store.SYNC.pull, kwargs={"force": True}, daemon=True).start()  # son pinleri GitHub'dan al
    # otomatik sistem taraması kapalı (sistemler arayüzden kaldırıldı)
    # threading.Thread(target=auto_scan_loop, daemon=True).start()
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
