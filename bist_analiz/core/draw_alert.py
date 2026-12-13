"""Grafik çizimlerine alarm: çizgi (trend, ışın, yatay, paralel kanal) fiyatla kesişince Telegram bildirimi.

Grafikte 🔔 açılan çizimler alerts/draw_alerts.json'a yazılır (web sunucu, istemci başına) ve GitHub'a gönderilir;
bist_analiz.alert bunu GitHub Actions'ta 15 dakikada bir kontrol eder.

Çizgi, grafikteki gibi MUM SIRASINA göre doğrusaldır (Lightweight Charts mantıksal indeksi): noktaların zamanı,
çizimin yapıldığı periyodun mumlarında aranır; son mumun ötesi drawings.js'deki ortalama mum süresiyle tahmin edilir.
Trend çizgisi de ışın gibi sağa uzatılmış sayılır.

Tetiklenme (tek sefer):
- alarm açıldıktan SONRA başlayan bir mumun yüksek–düşük aralığı çizgiye değerse, ya da
- son fiyat, ilk kontrolde kaydedilen tarafın (çizginin üstü/altı) öbür tarafına geçerse.
"""
from __future__ import annotations

import bisect
import time
from datetime import datetime, timedelta, timezone

import requests

ALERTABLE = ("trend", "ray", "hline", "channel")
IST = 10_800
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
# drawings.js MS_PER_BAR ile aynı (saniye)
SEC_PER_BAR = {"D": 365 / 252 * 86_400, "W": 7 * 86_400, "M": 30.44 * 86_400}
TF_LABEL = {"1h": "1 saat", "2h": "2 saat", "3h": "3 saat", "4h": "4 saat", "D": "günlük", "W": "haftalık", "M": "aylık"}
TYPE_LABEL = {"trend": "trend çizgisi", "ray": "ışın", "hline": "yatay çizgi", "channel": "paralel kanal"}


def is_intra(tf: str) -> bool:
    return tf.endswith("h")


def sec_per_bar(tf: str) -> float:
    return SEC_PER_BAR.get(tf) or int(tf[:-1]) * 3600 * 3 * 365 / 252  # ~8 saatlik seans


# ---------------- veri: grafikle aynı mumlar ----------------

def _yahoo(sym: str, params: dict) -> dict:
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}.IS", params=params, headers=_UA, timeout=30)
    r.raise_for_status()
    res = (r.json().get("chart", {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        raise RuntimeError("Yahoo veri yok")
    return res


def _rows(res: dict, keep_zero_vol: bool) -> list[dict]:
    q = res["indicators"]["quote"][0]
    out = []
    for i, ts in enumerate(res["timestamp"]):
        o, h, l, c, v = (q[k][i] if q.get(k) and i < len(q[k]) else None for k in ("open", "high", "low", "close", "volume"))
        if None in (h, l, c) or c <= 0 or (not v and not keep_zero_vol):
            continue
        out.append({"t": ts, "o": o or c, "h": h, "l": l, "c": c, "v": v or 0})
    return out


def intra_bars(hourly: list[dict], n: int) -> list[dict]:
    """chart.js buildIntraBars: saatlik mumlar her günün başından n'erli gruplanır (t: İstanbul saatine kaydırılmış)."""
    out, day, k = [], None, 0
    for r in hourly:
        d = r["t"] // 86_400
        if d != day:
            day, k = d, 0
        if k % n == 0:
            out.append(dict(r))
        else:
            b = out[-1]
            b["h"], b["l"], b["c"] = max(b["h"], r["h"]), min(b["l"], r["l"]), r["c"]
        k += 1
    return out


def period_bars(daily: list[dict], tf: str) -> list[dict]:
    """chart.js buildBars: haftalık (pazartesi) / aylık gruplama; t: 'YYYY-MM-DD'."""
    if tf == "D":
        return daily
    agg: dict[str, dict] = {}
    for b in daily:
        d = datetime.strptime(b["t"], "%Y-%m-%d")
        k = b["t"][:7] + "-01" if tf == "M" else (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
        a = agg.get(k)
        if a is None:
            agg[k] = dict(b, t=k)
        else:
            a["h"], a["l"], a["c"] = max(a["h"], b["h"]), min(a["l"], b["l"]), b["c"]
    return list(agg.values())


def fetch_bars(sym: str, tf: str) -> list[dict]:
    if is_intra(tf):
        res = _yahoo(sym, {"interval": "60m", "range": "730d"})
        off = res["meta"].get("gmtoffset", IST)
        hourly = [dict(r, t=r["t"] + off) for r in _rows(res, keep_zero_vol=False)]
        return intra_bars(hourly, int(tf[:-1]))
    res = _yahoo(sym, {"interval": "1d", "range": "10y"})
    daily = [dict(r, t=datetime.fromtimestamp(r["t"] + IST, tz=timezone.utc).strftime("%Y-%m-%d"))
             for r in _rows(res, keep_zero_vol=True)]
    return period_bars(daily, tf)


# ---------------- geometri: drawings.js ile aynı ----------------

def _secs(t) -> float:
    return float(t) if isinstance(t, (int, float)) else datetime.strptime(t, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()


def logical(times: list, t, tf: str) -> float | None:
    """drawings.js timeToLogical: son mumun ötesi ortalama mum süresiyle; öncesi ilk >= t mum."""
    if not times or isinstance(t, str) != isinstance(times[-1], str):
        return None
    last = len(times) - 1
    if t > times[last]:
        return last + (_secs(t) - _secs(times[last])) / sec_per_bar(tf)
    return float(min(bisect.bisect_left(times, t), last))


def lines(it: dict, times: list, tf: str) -> list[tuple[str, callable]]:
    """Çizimin alarm çizgileri: [(ad, L -> fiyat ya da None)]."""
    pts, typ = it["pts"], it["type"]
    if typ == "hline":
        p = pts[0]["p"]
        return [("çizgi", lambda L: p)]
    if len(pts) < 2:
        return []
    La, Lb = logical(times, pts[0]["t"], tf), logical(times, pts[1]["t"], tf)
    if La is None or Lb is None or La == Lb:
        return []
    a, b = pts[0]["p"], pts[1]["p"]
    start = min(La, Lb)

    def make(off: float):
        return lambda L: a + off + (b - a) * (L - La) / (Lb - La) if L >= start else None

    if typ in ("trend", "ray"):
        return [("çizgi", make(0.0))]
    if typ == "channel" and len(pts) >= 3:
        Lc = logical(times, pts[2]["t"], tf)
        if Lc is None:
            return []
        dp = pts[2]["p"] - (a + (b - a) * (Lc - La) / (Lb - La))
        lo, hi = (0.0, dp) if dp >= 0 else (dp, 0.0)
        return [("kanal alt çizgisi", make(lo)), ("kanal üst çizgisi", make(hi))]
    return []


# ---------------- kontrol ----------------

def evaluate(it: dict, bars: list[dict], st: dict) -> tuple[str, float, dict] | None:
    """Tetiklendiyse (çizgi adı, çizgi fiyatı, son mum); st: bu alarmın durumu (ilk kontrolde taraflar yazılır)."""
    tf = it.get("tf") or "D"
    times = [b["t"] for b in bars]
    if not bars:
        return None
    ls = lines(it, times, tf)
    last = len(bars) - 1
    created = it.get("created")
    # alarm açıldıktan sonra başlayan ilk mum (gün içinde t İstanbul saatine kaydırılmış); zaman yoksa yalnız taraf değişimi
    if not created:
        first_new = last + 1
    else:
        c_key = (created + IST) if is_intra(tf) else datetime.fromtimestamp(created + IST, tz=timezone.utc).strftime("%Y-%m-%d")
        first_new = bisect.bisect_right(times, c_key)
    sides = st.get("sides")
    now_sides = []
    for k, (name, f) in enumerate(ls):
        for i in range(first_new, last + 1):
            v = f(float(i))
            if v is not None and bars[i]["l"] <= v <= bars[i]["h"]:
                return name, v, bars[i]
        v = f(float(last))
        side = None if v is None else (1 if bars[last]["c"] > v else -1)
        now_sides.append(side)
        if sides and k < len(sides) and sides[k] and side and side != sides[k]:
            return name, v, bars[last]
    if not sides:
        st["sides"] = now_sides
    return None


def message(it: dict, name: str, v: float, bar: dict) -> str:
    tf = it.get("tf") or "D"
    price = bar["c"]
    arrow = "⬆️" if price >= v else "⬇️"
    when = (time.strftime("%d.%m.%Y %H:%M", time.gmtime(bar["t"])) if isinstance(bar["t"], (int, float))
            else datetime.strptime(bar["t"], "%Y-%m-%d").strftime("%d.%m.%Y"))
    return (f"🔔 {it['sym']} - {TYPE_LABEL.get(it['type'], 'çizgi')} alarmı ({TF_LABEL.get(tf, tf)})\n"
            f"{arrow} Fiyat {name} ile kesişti: {when} mumu kapanış {price:.2f} ₺ "
            f"(yüksek {bar['h']:.2f}, düşük {bar['l']:.2f}) · çizgi {v:.2f} ₺.\n\n"
            "Analiz aracıdır; yatırım tavsiyesi değildir.")


def test_messages(data: dict) -> list[str]:
    """Deneme: her alarm için şu anki fiyat ve çizgi değerleriyle örnek mesaj (kayda dokunmaz)."""
    out, cache = [], {}
    for it in flatten(data):
        tf = it.get("tf") or "D"
        try:
            if (it["sym"], tf) not in cache:
                cache[(it["sym"], tf)] = fetch_bars(it["sym"], tf)
            bars = cache[(it["sym"], tf)]
            ls = lines(it, [b["t"] for b in bars], tf)
            vals = [(n, f(float(len(bars) - 1))) for n, f in ls]
            desc = ", ".join(f"{n} {v:.2f} ₺" for n, v in vals if v is not None) or "çizgi bu mumda hesaplanamadı"
            body = f"Son fiyat {bars[-1]['c']:.2f} ₺ · şu anki {desc}."
        except Exception as e:
            body = f"Fiyat alınamadı: {e}"
        out.append(f"🧪 DENEME · 🔔 {it['sym']} - {TYPE_LABEL.get(it['type'], 'çizgi')} alarmı ({TF_LABEL.get(tf, tf)})\n"
                   f"{body}\nAlarm kurulu ve GitHub'dan izleniyor; fiyat çizgiye değince gerçek bildirim gelir.")
    return out or ["🧪 DENEME · Çizim alarmı bildirimi çalışıyor, ancak kurulu çizim alarmı yok."]


def flatten(data: dict) -> list[dict]:
    """draw_alerts.json ({istemci: [alarm, ...]}) -> tek liste."""
    return [it for items in data.values() if isinstance(items, list) for it in items
            if isinstance(it, dict) and it.get("type") in ALERTABLE and it.get("sym") and it.get("id")]


def check(data: dict, state: dict, dry: bool, send) -> tuple[int, list[str]]:
    """Tüm çizim alarmlarını kontrol eder. state: {id: {"sig", "sides": [...], "fired": ts}} (yerinde güncellenir).
    Tetiklenen alarm bir daha gönderilmez; çizgi taşınır ya da alarm yeniden açılırsa yeniden kurulur."""
    items = flatten(data)
    live = {it["id"] for it in items}
    for k in [k for k in state if k not in live]:  # silinmiş alarmların kaydı
        del state[k]
    cache: dict = {}
    new, errors = 0, []
    for it in items:
        sig = f"{it.get('tf')}|{it.get('created')}|{it['pts']}"
        st = state.setdefault(it["id"], {})
        if st.get("sig") != sig:  # yeni ya da taşınmış/yeniden kurulmuş çizgi: baştan kur
            st.clear()
            st["sig"] = sig
        if st.get("fired"):
            continue
        key = (it["sym"], it.get("tf") or "D")
        try:
            if key not in cache:
                cache[key] = fetch_bars(*key)
            hit = evaluate(it, cache[key], st)
        except Exception as e:
            errors.append(f"{it['sym']} çizim alarmı: {e}")
            continue
        if not hit:
            continue
        text = message(it, *hit)
        print("---\n" + text, flush=True)
        if dry:
            continue
        if not send(text):
            print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID tanımlı değil; gönderilmedi")
            continue
        st["fired"] = int(time.time())
        new += 1
    return new, errors
