"""AlphaTrend "en iyi ayar → tarama → bildirim" motoru.

Portföy Takip (Android) uygulamasındaki AlphaTrend.compute, AtBest ve IntradayData kodlarının birebir karşılığı;
aynı veriyle aynı ayarı ve aynı sinyali bulsun diye NaN davranışı dahil aynen çevrildi.

- AlphaTrend: ATR = SMA(true range, n); koşul MFI(hlc3, n) >= 50 (nv: RSI(close, n) >= 50).
- Periyotlar: 1h, 2h, 4h (Yahoo 60m, 09:30 bloklarından birleştirilir) ve d (Yahoo günlük).
- En iyi ayar: 8 çarpan × 7 periyot × MFI/RSI × 4 periyot = 448 ayar; saatlik verinin başladığı tarihten bugüne,
  sinyalden sonraki mumun açılışında işlem, komisyon 0. Skor: işlem cezalı getiri (ya da risk modu).
"""
from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass

import numpy as np
import requests

OPT_MUL = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0)
OPT_N = (5, 7, 9, 11, 14, 20, 28)
IV_HOURS = {"1h": 1, "2h": 2, "4h": 4}
IVS = ("1h", "2h", "4h", "d")
IV_LABEL = {"1h": "1S", "2h": "2S", "4h": "4S", "d": "G"}
PEN = 0.5
IST = 10_800                      # İstanbul = UTC+3
CLOSE_MIN = 18 * 60 + 30          # telefondaki MarketDay ile aynı: seans 09:40–18:30
OPEN_MIN = 9 * 60 + 40
_UA = {"User-Agent": "Mozilla/5.0"}
NAN = float("nan")


# ---------------- veri (Yahoo) ----------------

def _yahoo(sym: str, params: dict) -> dict:
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}.IS", params=params, headers=_UA, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"Yahoo HTTP {r.status_code}")
    res = (r.json().get("chart", {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        raise RuntimeError("Yahoo veri yok")
    return res


def _f(a, i):
    v = a[i] if a is not None and i < len(a) else None
    return NAN if v is None else float(v)


def fetch_hourly(sym: str, days: int = 730) -> list[dict]:
    """60 dk mumlar (TR saatiyle :30'da başlar); kapanış seansı mumu bir öncekiyle birleştirilir.
    range=730d bazı hisselerde 422 verdiği için period1/period2 ile, en fazla 729 gün."""
    now = int(time.time())
    res = _yahoo(sym, {"period1": now - min(days, 729) * 86_400, "period2": now, "interval": "60m"})
    q = res["indicators"]["quote"][0]
    o, h, l, c, v = (q.get(k) for k in ("open", "high", "low", "close", "volume"))
    out: list[dict] = []
    prev_day = None
    for i, t in enumerate(res["timestamp"]):
        cl = _f(c, i)
        if math.isnan(cl) or cl <= 0:
            continue
        op = _f(o, i); op = op if op == op and op > 0 else cl
        hi = _f(h, i); hi = hi if hi == hi and hi > 0 else max(op, cl)
        lo = _f(l, i); lo = lo if lo == lo and lo > 0 else min(op, cl)
        vol = 0 if v is None or i >= len(v) or v[i] is None else int(v[i])
        day = (t + IST) // 86_400
        minute = ((t + IST) % 3_600) // 60
        if minute != 30 and out and day == prev_day:
            b = out[-1]
            b["h"], b["l"], b["c"], b["v"] = max(b["h"], hi), min(b["l"], lo), cl, b["v"] + vol
            continue
        out.append({"t": t, "o": op, "h": hi, "l": lo, "c": cl, "v": vol})
        prev_day = day
    return out


def fetch_daily(sym: str, rng: str = "10y") -> list[dict]:
    """Günlük mumlar (Yahoo, gerçek açılış fiyatıyla)."""
    res = _yahoo(sym, {"range": rng, "interval": "1d"})
    q = res["indicators"]["quote"][0]
    o, h, l, c, v = (q.get(k) for k in ("open", "high", "low", "close", "volume"))
    out = []
    for i, t in enumerate(res["timestamp"]):
        cl = _f(c, i)
        if math.isnan(cl) or cl <= 0:
            continue
        op = _f(o, i); op = op if op == op and op > 0 else cl
        hi = _f(h, i); hi = hi if hi == hi and hi > 0 else max(op, cl)
        lo = _f(l, i); lo = lo if lo == lo and lo > 0 else min(op, cl)
        vol = 0 if v is None or i >= len(v) or v[i] is None else int(v[i])
        out.append({"t": int(t), "o": op, "h": hi, "l": lo, "c": cl, "v": vol})
    return out


def to_hours(hourly: list[dict], n: int) -> list[dict]:
    """Saatlik mumlardan n saatlik mumlar: gün içinde 09:30'dan başlayan n saatlik bloklar."""
    if n <= 1:
        return hourly
    out, cur, key = [], None, None
    for p in hourly:
        loc = p["t"] + IST
        day = loc // 86_400
        hours = (loc % 86_400) / 3600.0
        k = day * 100 + math.floor(max(0.0, hours - 9.5) / n)
        if k != key or cur is None:
            if cur is not None:
                out.append(cur)
            key, cur = k, dict(p)
        else:
            cur["h"], cur["l"], cur["c"], cur["v"] = max(cur["h"], p["h"]), min(cur["l"], p["l"]), p["c"], cur["v"] + p["v"]
    if cur is not None:
        out.append(cur)
    return out


def bars_for(iv: str, daily: list[dict], hourly: list[dict]) -> list[dict]:
    h = IV_HOURS.get(iv)
    return (to_hours(hourly, h) if hourly else []) if h else daily


# ---------------- gösterge ----------------

def _rsi(c: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(c), NAN)
    if len(c) <= n:
        return out
    d = np.diff(c)
    g = l = 0.0
    for i in range(n):  # telefondaki gibi sıralı toplam
        if d[i] > 0:
            g += d[i]
        else:
            l -= d[i]
    g /= n
    l /= n
    out[n] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    for i in range(n + 1, len(c)):
        x = d[i - 1]
        g = (g * (n - 1) + max(x, 0.0)) / n
        l = (l * (n - 1) + max(-x, 0.0)) / n
        out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return out


def _wsum(x: np.ndarray, n: int) -> np.ndarray:
    """i = n..L-1 için x[i-n+1..i] toplamı, soldan sağa sıralı (kayan nokta sonucu telefondakiyle aynı olsun)."""
    L = len(x)
    s = np.zeros(L - n)
    for j in range(n):
        s = s + x[1 + j: L - n + 1 + j]
    return s


def prep(bars: list[dict], n: int, nv: bool) -> tuple[np.ndarray, np.ndarray]:
    """ATR ve yön koşulu (çarpandan bağımsız; 8 çarpan aynı hazırlığı paylaşır)."""
    h = np.array([b["h"] for b in bars], float)
    lo = np.array([b["l"] for b in bars], float)
    c = np.array([b["c"] for b in bars], float)
    L = len(bars)
    tr = np.full(L, NAN)
    if L > 1:
        pc = c[:-1]
        tr[1:] = np.maximum.reduce([h[1:] - lo[1:], np.abs(h[1:] - pc), np.abs(lo[1:] - pc)])
    atr = np.full(L, NAN)
    if L > n:
        atr[n:] = _wsum(tr, n) / n
    cond = np.zeros(L, bool)
    if nv:
        r = _rsi(c, n)
        cond = ~np.isnan(r) & (r >= 50)
    elif L > n:
        src = (h + lo + c) / 3
        vol = np.array([b["v"] for b in bars], float)
        ch = np.zeros(L)
        ch[1:] = src[1:] - src[:-1]
        mv = vol * src
        up = np.where(ch > 0, mv, 0.0)
        dn = np.where(ch < 0, mv, 0.0)
        su, sd = _wsum(up, n), _wsum(dn, n)
        with np.errstate(divide="ignore", invalid="ignore"):
            mfi = np.where(sd == 0, np.where(su == 0, NAN, 100.0), 100 - 100 / (1 + su / sd))
        cond[n:] = ~np.isnan(mfi) & (mfi >= 50)
    return atr, cond


def compute(bars: list[dict], m: float, n: int, nv: bool, pre=None):
    """AlphaTrend çizgisi ve AL/SAT sinyalleri (Pine'daki barssince filtresiyle). Dönüş: (at, buy, sell) listeleri."""
    atr, cond = pre if pre is not None else prep(bars, n, nv)
    L = len(bars)
    at = [NAN] * L
    prev = NAN
    for i in range(L):
        p0 = 0.0 if prev != prev else prev
        a = atr[i]
        if cond[i]:
            up_t = bars[i]["l"] - a * m
            v = p0 if up_t < p0 else up_t
        else:
            dn_t = bars[i]["h"] + a * m
            v = p0 if dn_t > p0 else dn_t
        at[i] = v
        prev = v
    buy = [False] * L
    sell = [False] * L
    lb = ls = -1
    for i in range(L):
        a0 = at[i]
        a1 = at[i - 1] if i >= 1 else NAN
        a2 = at[i - 2] if i >= 2 else NAN
        a3 = at[i - 3] if i >= 3 else NAN
        b = a0 > a2 and a1 <= a3
        s = a0 < a2 and a1 >= a3
        lbp, lsp = lb, ls
        if b:
            lb = i
        if s:
            ls = i
        k1 = NAN if lb < 0 else i - lb
        k2 = NAN if ls < 0 else i - ls
        o1 = NAN if lbp < 0 else i - lbp - 1
        o2 = NAN if lsp < 0 else i - lsp - 1
        buy[i] = b and o1 > k2
        sell[i] = s and o2 > k1
    return at, buy, sell


# ---------------- backtest ve en iyi ayar ----------------

def adj(ret: float, tr: int, pen: float = PEN) -> float:
    return ((1 + ret / 100) * (1 - pen / 100) ** tr - 1) * 100


def backtest(b: list[dict], buy: list[bool], sell: list[bool], from_t: int):
    """Sinyalden sonraki mumun açılışında işlem, komisyon 0. Dönüş: (getiri %, işlem sayısı, en büyük düşüş %) ya da None."""
    i0 = next((i for i, x in enumerate(b) if x["t"] >= from_t), -1)
    i1 = len(b) - 1
    if i0 < 0 or i1 <= i0:
        return None
    cash, sh, tr, peak, mdd = 1.0, 0.0, 0, 1.0, 0.0
    for i in range(i0 + 1, i1 + 1):
        if buy[i - 1] and sh == 0.0:
            sh, cash, tr = cash / b[i]["o"], 0.0, tr + 1
        elif sell[i - 1] and sh > 0:
            cash, sh = sh * b[i]["o"], 0.0
        eq = cash + sh * b[i]["c"]
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1)
    return ((cash + sh * b[i1]["c"]) - 1) * 100, tr, mdd * 100


@dataclass
class Best:
    iv: str
    m: float
    n: int
    nv: bool
    ret: float
    tr: int
    adj: float
    mdd: float
    score: float
    ts: float

    def json(self) -> dict:
        return asdict(self)


def optimize(daily: list[dict], hourly: list[dict], pen: float = PEN, min_bars: int = 60, mode: str = "adj",
             top: int = 0):
    """448 ayarı dener. Hiç işlem yapmayan ayar seçilmez. mode='risk': skor = adj / max(5, −maxDD).
    top > 0 ise en iyi `top` ayarın listesini döner, değilse yalnız en iyisini (ya da None)."""
    if len(daily) < min_bars and len(hourly) < min_bars:
        return [] if top else None
    t0 = hourly[0]["t"] if hourly else daily[0]["t"]
    res: list[Best] = []
    now = time.time()
    for iv in IVS:
        bars = bars_for(iv, daily, hourly)
        if len(bars) < min_bars:
            continue
        for n in OPT_N:
            if len(bars) < n + 10:
                continue
            for nv in (False, True):
                pre = prep(bars, n, nv)
                for m in OPT_MUL:
                    _, buy, sell = compute(bars, m, n, nv, pre)
                    r = backtest(bars, buy, sell, t0)
                    if r is None or r[1] == 0:
                        continue
                    ret, tr, mdd = r
                    a = adj(ret, tr, pen)
                    sc = a / max(5.0, -mdd) if mode == "risk" else a
                    res.append(Best(iv, m, n, nv, ret, tr, a, mdd, sc, now))
    if not top:
        # telefondaki gibi: eşit skorda ilk bulunan (1h → d sırası, küçük periyot, MFI, küçük çarpan) kalır
        best = None
        for x in res:
            if best is None or x.score > best.score:
                best = x
        return best
    return sorted(res, key=lambda x: -x.score)[:top]


# ---------------- son sinyal ve bildirim yardımcıları ----------------

def last_signal(bars: list[dict], buy: list[bool], sell: list[bool]) -> dict | None:
    for i in range(len(bars) - 1, -1, -1):
        if buy[i] or sell[i]:
            return {"i": i, "side": "AL" if buy[i] else "SAT", "ago": len(bars) - 1 - i, "t": bars[i]["t"],
                    "price": bars[i]["c"], "last": bars[-1]["c"], "chg": (bars[-1]["c"] / bars[i]["c"] - 1) * 100}
    return None


def tr_time(t: int, with_hour: bool) -> str:
    return time.strftime("%d.%m.%Y %H:%M" if with_hour else "%d.%m.%Y", time.gmtime(t + IST))


def prev_signal_text(bars: list[dict], buy: list[bool], sell: list[bool], i: int) -> str:
    """Önceki sinyalden bu yana değişim ve arada en dip (AL) / en tepe (SAT)."""
    is_buy = buy[i]
    pj = i - 1
    while pj >= 0 and not buy[pj] and not sell[pj]:
        pj -= 1
    if pj < 0:
        return ""
    p0 = bars[pj]["c"]
    rng = range(pj, i + 1)
    ext = min((bars[k]["l"] if bars[k]["l"] > 0 else bars[k]["c"]) for k in rng) if is_buy else max(bars[k]["h"] for k in rng)
    pf = lambda v: f"{v:+.1f}%"
    return (f"Önceki {'AL' if buy[pj] else 'SAT'} sinyalinden ({tr_time(bars[pj]['t'], False)}, {p0:.2f} ₺) bu yana "
            f"{pf((bars[i]['c'] / p0 - 1) * 100)}, arada en {'dip' if is_buy else 'tepe'} {pf((ext / p0 - 1) * 100)}. ")


def is_after_close(bar_t: int, now: float) -> bool:
    """Mumun günündeki 18:30 kapanışı geçti mi?"""
    day_start = (bar_t + IST) // 86_400 * 86_400 - IST
    return now >= day_start + CLOSE_MIN * 60


def is_market_hours(now: float) -> bool:
    loc = now + IST
    wd = (int(loc // 86_400) + 3) % 7  # 0 = pazartesi
    mins = (loc % 86_400) / 60
    return wd < 5 and OPEN_MIN <= mins < CLOSE_MIN


def last_close(now: float) -> float:
    """Şu andan önceki son hafta içi 18:30 kapanışının epoch saniyesi."""
    loc = now + IST
    day = int(loc // 86_400)
    c = day * 86_400 + CLOSE_MIN * 60
    if c > loc:
        day -= 1
    while (day + 3) % 7 >= 5:
        day -= 1
    return day * 86_400 + CLOSE_MIN * 60 - IST


def closed_bars(iv: str, bars: list[dict], now: float) -> list[dict]:
    """Yalnız kapanmış mumlar: tamamlanmamış son mum atılır."""
    if not bars:
        return bars
    t = bars[-1]["t"]
    h = IV_HOURS.get(iv)
    if h:
        return bars[:-1] if now < t + h * 3600 and not is_after_close(t, now) else bars
    return bars if is_after_close(t, now) else bars[:-1]
