"""Ana ekran (piyasa özeti) verileri: canlı fiyatlar, sektör performansı, endeks/döviz/kripto, son bilançolar.

Canlı fiyat kaynağı Yahoo Finance'in toplu "spark" uç noktasıdır (resmi değil, ~15 dk gecikmeli).
Ağ hatasında veritabanındaki son iki kapanış kullanılır.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests

from ..data.db import Database

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
_SPARK = "https://query1.finance.yahoo.com/v7/finance/spark"
QUOTE_TTL = 60  # saniye
_CACHE: dict[str, tuple[float, dict | None]] = {}
_LOCK = threading.Lock()

ASSET_GROUPS = {
    "indices": [
        ("XU100.IS", "BIST 100"), ("XU030.IS", "BIST 30"), ("XU050.IS", "BIST 50"), ("XUTUM.IS", "BIST Tüm"),
        ("XBANK.IS", "BIST Banka"), ("XUSIN.IS", "BIST Sınai"), ("XUMAL.IS", "BIST Mali"), ("XUHIZ.IS", "BIST Hizmetler"),
        ("XUTEK.IS", "BIST Teknoloji"), ("XHOLD.IS", "BIST Holding"), ("XGMYO.IS", "BIST GYO"), ("XELKT.IS", "BIST Elektrik"),
        ("XILTM.IS", "BIST İletişim"), ("XULAS.IS", "BIST Ulaştırma"), ("XTRZM.IS", "BIST Turizm"), ("XGIDA.IS", "BIST Gıda"),
        ("XKMYA.IS", "BIST Kimya"), ("XMANA.IS", "BIST Metal Ana"), ("XTAST.IS", "BIST Taş Toprak"), ("XTEKS.IS", "BIST Tekstil"),
        ("XSPOR.IS", "BIST Spor"), ("XKTUM.IS", "BIST Katılım Tüm"),
    ],
    "fx": [
        ("USDTRY=X", "Dolar / TL"), ("EURTRY=X", "Euro / TL"), ("GBPTRY=X", "Sterlin / TL"), ("CHFTRY=X", "İsviçre frangı / TL"),
        ("JPYTRY=X", "Japon yeni / TL"), ("EURUSD=X", "Euro / Dolar"), ("GC=F", "Altın (ons, $)"), ("SI=F", "Gümüş (ons, $)"),
        ("BZ=F", "Brent petrol ($)"), ("CL=F", "WTI petrol ($)"), ("NG=F", "Doğalgaz ($)"), ("HG=F", "Bakır ($)"),
    ],
    "world": [
        ("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^DJI", "Dow Jones"), ("^GDAXI", "DAX"), ("^FTSE", "FTSE 100"),
        ("^FCHI", "CAC 40"), ("^N225", "Nikkei 225"), ("000001.SS", "Şanghay"), ("^HSI", "Hang Seng"), ("^VIX", "VIX"),
    ],
    "crypto": [
        ("BTC-USD", "Bitcoin"), ("ETH-USD", "Ethereum"), ("BNB-USD", "BNB"), ("SOL-USD", "Solana"), ("XRP-USD", "XRP"),
        ("ADA-USD", "Cardano"), ("DOGE-USD", "Dogecoin"), ("AVAX-USD", "Avalanche"), ("TRX-USD", "Tron"), ("DOT-USD", "Polkadot"),
        ("LINK-USD", "Chainlink"), ("LTC-USD", "Litecoin"), ("BCH-USD", "Bitcoin Cash"), ("ATOM-USD", "Cosmos"),
        ("XLM-USD", "Stellar"), ("TON11419-USD", "Toncoin"), ("SHIB-USD", "Shiba Inu"), ("NEAR-USD", "NEAR"),
        ("APT21794-USD", "Aptos"), ("ARB11841-USD", "Arbitrum"),
    ],
}
# ana ekran şeridi
TICKER_STRIP = [("XU100.IS", "BIST 100"), ("XU030.IS", "BIST 30"), ("USDTRY=X", "USD/TL"), ("EURTRY=X", "EUR/TL"),
                ("GC=F", "Altın ons"), ("BZ=F", "Brent"), ("BTC-USD", "Bitcoin")]


def _spark_chunk(symbols: list[str]) -> dict[str, dict]:
    r = requests.get(_SPARK, params={"symbols": ",".join(symbols), "range": "5d", "interval": "1d"}, headers=_UA, timeout=20)
    r.raise_for_status()
    out = {}
    for item in (r.json().get("spark") or {}).get("result") or []:
        resp = (item.get("response") or [None])[0]
        if not resp:
            continue
        m = resp.get("meta") or {}
        price = m.get("regularMarketPrice")
        if price is None:
            continue
        chg = m.get("regularMarketChangePercent")
        if chg is None:
            prev = m.get("chartPreviousClose") or m.get("previousClose")
            chg = (price / prev - 1) * 100 if prev else None
        closes = [c for c in ((resp.get("indicators") or {}).get("quote") or [{}])[0].get("close") or [] if c is not None]
        out[item["symbol"]] = {
            "price": price, "change": None if chg is None else chg / 100, "time": m.get("regularMarketTime"),
            "high": m.get("regularMarketDayHigh"), "low": m.get("regularMarketDayLow"), "volume": m.get("regularMarketVolume"),
            "hi52": m.get("fiftyTwoWeekHigh"), "lo52": m.get("fiftyTwoWeekLow"), "currency": m.get("currency"), "spark": closes,
        }
    return out


def yahoo_quotes(symbols: list[str]) -> dict[str, dict]:
    """Sembollerin son fiyatı ve günlük değişimi (60 sn önbellek, 20'li paketler paralel)."""
    now = time.time()
    with _LOCK:
        hits = {s: _CACHE[s][1] for s in symbols if s in _CACHE and now - _CACHE[s][0] < QUOTE_TTL}
    need = [s for s in symbols if s not in hits]
    chunks = [need[i:i + 20] for i in range(0, len(need), 20)]
    if chunks:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for chunk, res in zip(chunks, ex.map(lambda c: _safe(_spark_chunk, c), chunks)):
                with _LOCK:
                    for s in chunk:
                        _CACHE[s] = (now, (res or {}).get(s))
                        hits[s] = (res or {}).get(s)
    return {s: q for s, q in hits.items() if q}


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


def assets(group: str) -> list[dict]:
    items = TICKER_STRIP if group == "strip" else ASSET_GROUPS.get(group, [])
    q = yahoo_quotes([s for s, _ in items])
    return [{"symbol": s, "name": n, **q[s]} for s, n in items if s in q]


def _db_last_two(db: Database) -> dict[str, tuple]:
    """Her hissenin veritabanındaki son iki kapanışı ve son hacmi."""
    rows = db.conn.execute("""
        SELECT ticker, date, close, volume FROM (
          SELECT ticker, date, close, volume, ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY date DESC) rn FROM price_history
        ) WHERE rn <= 2 ORDER BY ticker, date""").fetchall()
    out: dict[str, list] = {}
    for t, d, c, v in rows:
        out.setdefault(t, []).append((d, c, v))
    return {t: tuple(v) for t, v in out.items()}


def _db_returns(db: Database) -> dict[str, dict]:
    """Haftalık, aylık, yılbaşından beri ve 1 yıllık getiri (veritabanı kapanışlarından)."""
    last = db.conn.execute("SELECT max(date) FROM price_history").fetchone()[0]
    if not last:
        return {}
    y = last[:4]
    marks = {"w": "date('{0}','-7 day')", "m": "date('{0}','-1 month')", "ytd": f"'{int(y) - 1}-12-31'", "y": "date('{0}','-1 year')"}
    res: dict[str, dict] = {}
    for k, expr in marks.items():
        e = expr.format(last)
        for t, c in db.conn.execute(f"""
            SELECT p.ticker, p.close FROM price_history p JOIN (
              SELECT ticker, max(date) d FROM price_history WHERE date <= {e} GROUP BY ticker) x
            ON p.ticker = x.ticker AND p.date = x.d"""):
            res.setdefault(t, {})[k] = c
    return res


_MKT: dict = {"ts": 0.0, "data": None}


def market(db: Database) -> dict:
    """Tüm hisseler (canlı fiyat + değişim + getiriler) ve sektör ortalamaları. 60 sn önbellek."""
    if _MKT["data"] and time.time() - _MKT["ts"] < QUOTE_TTL:
        return _MKT["data"]
    comps = {c["ticker"]: c for c in db.companies()}
    last2 = _db_last_two(db)
    tickers = sorted(set(comps) & set(last2))
    live = yahoo_quotes([t + ".IS" for t in tickers])
    hist = _db_returns(db)
    stocks = []
    for t in tickers:
        c, rows = comps[t], last2[t]
        q = live.get(t + ".IS")
        if q:
            price, chg, vol, src = q["price"], q["change"], q.get("volume"), "live"
            when = datetime.fromtimestamp(q["time"]).strftime("%H:%M") if q.get("time") else None
        else:
            price, vol, src = rows[-1][1], rows[-1][2], "db"
            chg = rows[-1][1] / rows[0][1] - 1 if len(rows) == 2 and rows[0][1] else None
            when = rows[-1][0]
        h = hist.get(t, {})
        ret = {k: (price / v - 1 if v else None) for k, v in h.items()}
        shares = (c["market_cap_mn"] or 0) / rows[-1][1] if c.get("market_cap_mn") and rows[-1][1] else None
        stocks.append({
            "ticker": t, "name": c["name"], "sector": c["sector"], "price": price, "change": chg, "when": when, "src": src,
            "volume_tl": vol * price if vol and src == "live" else vol,  # İş Yatırım hacmi TL, Yahoo hacmi adet
            "market_cap": shares * price * 1e6 if shares else None, **{"r_" + k: v for k, v in ret.items()},
        })
    sectors: dict[str, dict] = {}
    for s in stocks:
        if not s["sector"] or s["change"] is None:
            continue
        g = sectors.setdefault(s["sector"], {"sector": s["sector"], "n": 0, "up": 0, "down": 0, "sum": {}, "cnt": {}, "mcap": 0.0})
        g["n"] += 1
        g["up"] += s["change"] > 0
        g["down"] += s["change"] < 0
        g["mcap"] += s["market_cap"] or 0
        for k in ("change", "r_w", "r_m", "r_ytd", "r_y"):
            if s.get(k) is not None:
                g["sum"][k] = g["sum"].get(k, 0) + s[k]
                g["cnt"][k] = g["cnt"].get(k, 0) + 1
    sec_list = []
    for g in sectors.values():
        avg = {k: g["sum"][k] / g["cnt"][k] for k in g["sum"]}
        sec_list.append({"sector": g["sector"], "n": g["n"], "up": g["up"], "down": g["down"], "market_cap": g["mcap"], **avg})
    data = {"time": datetime.now().strftime("%H:%M:%S"), "live": sum(s["src"] == "live" for s in stocks),
            "stocks": stocks, "sectors": sec_list}
    _MKT.update(ts=time.time(), data=data)
    return data


def latest_reports(db: Database, limit: int = 300) -> list[dict]:
    """En son açıklanan dönemin bilançoları: net kâr, satış ve yıllık değişimleri (aynı çeyrek, geçen yıl)."""
    rows = db.conn.execute("""
        SELECT p.ticker, p.period, p.revenue, p.net_income, c.name, c.sector, c.market_cap_mn FROM periods p
        JOIN (SELECT ticker, max(period) mp FROM periods GROUP BY ticker) x ON p.ticker = x.ticker AND p.period = x.mp
        JOIN companies c ON c.ticker = p.ticker""").fetchall()
    prev = {(t, per): (rev, ni) for t, per, rev, ni in db.conn.execute("SELECT ticker, period, revenue, net_income FROM periods")}
    out = []
    for t, per, rev, ni, name, sector, mcap in rows:
        y, q = per[:4], per[4:]
        pr, pn = prev.get((t, f"{int(y) - 1}{q}"), (None, None))
        out.append({"ticker": t, "name": name, "sector": sector, "period": per, "market_cap_mn": mcap or 0, "revenue": rev, "net_income": ni,
                    "rev_yoy": rev / pr - 1 if pr else None,
                    "ni_yoy": (ni - pn) / abs(pn) if pn else None})
    out.sort(key=lambda r: (r["period"], r["market_cap_mn"]), reverse=True)  # son dönem, büyük şirket önce
    return out[:limit]


# ---------- KAP bildirim akışı ----------
_KAP_URL = "https://www.kap.org.tr/tr/api/disclosure/list/main"
_KAP: dict = {"ts": 0.0, "data": []}
KAP_TTL = 60  # saniye


def kap_news(limit: int = 150) -> dict:
    """KAP'ta bugün (azsa dün de) yayımlanan şirket bildirimleri, en yeni önce. 60 sn önbellek; hata olursa son liste döner."""
    from datetime import timedelta
    if time.time() - _KAP["ts"] < KAP_TTL and _KAP["data"]:
        return {"items": _KAP["data"][:limit], "error": None}
    body = {"memberTypes": ["IGS", "DDK"], "mkkMemberOidList": [], "disclosureClass": "", "subjects": [], "isLate": "",
            "mainSector": "", "sector": "", "subSector": "", "marketOid": "", "index": "", "bdkReview": "",
            "bdkMemberOidList": [], "year": "", "term": "", "ruleType": "", "period": "", "fromSrc": False,
            "srcCategory": "", "discIndex": []}
    headers = {**_UA, "Accept": "application/json", "Referer": "https://www.kap.org.tr/tr/bildirim-sorgu"}
    today = datetime.now()
    items: list[dict] = []
    try:
        for back in (0, 1, 2, 3):  # hafta sonu / tatilde boş kalmasın
            d = (today - timedelta(days=back)).strftime("%d.%m.%Y")
            r = requests.post(_KAP_URL, json={**body, "fromDate": d, "toDate": d}, headers=headers, timeout=20)
            r.raise_for_status()
            for x in r.json() or []:
                b = x.get("disclosureBasic") or {}
                items.append({
                    "id": b.get("disclosureIndex"), "time": b.get("publishDate"), "code": b.get("stockCode") or "",
                    "company": b.get("companyTitle") or "", "title": b.get("title") or "", "summary": b.get("summary") or "",
                    "cls": b.get("disclosureClass") or "", "url": f"https://www.kap.org.tr/tr/Bildirim/{b.get('disclosureIndex')}",
                })
            if len(items) >= 40:
                break
    except Exception as e:  # ağ hatası: eldeki liste
        return {"items": _KAP["data"][:limit], "error": f"KAP'a ulaşılamadı: {e}"}

    def key(it):
        try:
            return datetime.strptime(it["time"], "%d.%m.%Y %H:%M:%S")
        except (TypeError, ValueError):
            return datetime.min
    items.sort(key=key, reverse=True)
    _KAP.update(ts=time.time(), data=items)
    return {"items": items[:limit], "error": None}
