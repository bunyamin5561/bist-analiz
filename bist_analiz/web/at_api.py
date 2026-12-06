"""AlphaTrend en iyi ayar / tarama / pin uç noktalarının işleri (server.py çağırır)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from ..core import at_best as A
from ..data import at_store as store

DATA_TTL = 600           # Yahoo verisi bellekte 10 dk
SCAN_TTL = 600           # tarama sonucu 10 dk geçerli
WORKERS = 6
SCAN_FILE = Path(store.BEST_FILE).parent / "at_scan_last.json"  # her kapsamın son taraması; program açılınca yüklenir

_DATA: dict[str, tuple[float, list, list]] = {}
_DATA_LOCK = threading.Lock()


def data(sym: str) -> tuple[list, list]:
    """Günlük 10 yıl + saatlik 730 gün (son mum dahil), 10 dk önbellekli."""
    now = time.time()
    with _DATA_LOCK:
        hit = _DATA.get(sym)
    if hit and now - hit[0] < DATA_TTL:
        return hit[1], hit[2]
    daily = A.fetch_daily(sym, "10y")
    try:
        hourly = A.fetch_hourly(sym, 730)
    except Exception:
        hourly = []
    with _DATA_LOCK:
        _DATA[sym] = (now, daily, hourly)
    return daily, hourly


def compute_best(sym: str, pen: float = A.PEN, min_bars: int = 60) -> dict | None:
    """Telefondaki AtBest.optimize: işlem cezalı getiriye göre en iyi ayar; sonucu 30 gün saklar."""
    daily, hourly = data(sym)
    b = A.optimize(daily, hourly, pen=pen, min_bars=min_bars)
    if b is None:
        return None
    d = b.json() | {"pen": pen, "low": min_bars < 60}
    store.save_best(sym, d)
    return d


def best_table(sym: str, pen: float, mode: str) -> dict:
    """Grafikteki "🔍 En iyi ayarı bul": her periyodun ilk 3 ayarı ve genel en iyi."""
    daily, hourly = data(sym)
    if mode not in ("adj", "risk"):
        mode = "adj"
    allres = A.optimize(daily, hourly, pen=pen, mode=mode, top=10_000)
    by_iv: dict[str, list] = {iv: [] for iv in A.IVS}
    for x in allres:
        if len(by_iv[x.iv]) < 3:
            by_iv[x.iv].append(x.json())
    best = allres[0].json() if allres else None
    if mode == "adj":  # taramanın kullandığı ayar (telefonla aynı ölçüt) kaydedilir
        b = A.optimize(daily, hourly, pen=pen)
        if b:
            store.save_best(sym, b.json() | {"pen": pen, "low": False})
    t0 = hourly[0]["t"] if hourly else (daily[0]["t"] if daily else None)
    return {"symbol": sym, "pen": pen, "mode": mode, "best": best, "by_iv": by_iv, "from": t0,
            "count": len(allres), "hourly": len(hourly), "daily": len(daily)}


def setting_for(sym: str, pins: dict, min_bars: int = 60) -> tuple[dict | None, str]:
    p = pins.get(sym)
    if p:
        return p, "pin"
    b = store.fresh_best(sym)
    if b and (min_bars < 60 or not b.get("low")):
        return b, "best"
    return compute_best(sym, min_bars=min_bars), "best"


def scan_one(sym: str, pins: dict, names: dict, min_bars: int = 60) -> dict | None:
    s, src = setting_for(sym, pins, min_bars)
    if not s:
        return None
    daily, hourly = data(sym)
    bars = A.bars_for(s["iv"], daily, hourly)
    if len(bars) < max(min_bars, s["n"] + 10):
        return None
    _, buy, sell = A.compute(bars, s["m"], s["n"], s["nv"])
    sig = A.last_signal(bars, buy, sell)
    if not sig:
        return None
    best = store.fresh_best(sym)
    return {"sym": sym, "name": names.get(sym, ""), "side": sig["side"], "ago": sig["ago"], "t": sig["t"],
            "price": sig["price"], "last": sig["last"], "chg": sig["chg"], "iv": s["iv"], "m": s["m"], "n": s["n"],
            "nv": s["nv"], "src": src, "notify": bool(pins.get(sym, {}).get("notify")),
            "score": best["adj"] if best else None, "low": min_bars < 60}


class Job:
    """Arka plan işi: 'scan' (tarama) ya da 'best' (tüm hisselerin en iyi ayarını yeniden hesapla)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.kind = self.scope = ""
        self.done = self.total = 0
        self.cur = ""
        self.best_done: str | None = None
        try:
            self.results: dict[str, dict] = json.loads(SCAN_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.results = {}

    def _save(self) -> None:
        try:
            tmp = SCAN_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.results, ensure_ascii=False), encoding="utf-8")
            tmp.replace(SCAN_FILE)
        except OSError:
            pass

    def snapshot(self, scope: str | None = None) -> dict:
        """scope verilirse o kapsamın son taraması, yoksa en son yapılan tarama."""
        with self.lock:
            if scope in self.results:
                r = self.results[scope]
            else:
                r = max(self.results.values(), key=lambda x: x.get("ts", 0), default=None) if not scope else None
            fresh = bool(r) and time.time() - r.get("ts", 0) < SCAN_TTL
            return {"running": self.running, "kind": self.kind, "scope": self.scope, "done": self.done, "total": self.total,
                    "cur": self.cur, "result": r, "fresh": fresh, "best_info": store.best_info(), "best_done": self.best_done}

    def start(self, kind: str, scope: str, symbols: list[str], names: dict) -> bool:
        with self.lock:
            if self.running:
                return False
            self.running, self.kind, self.scope, self.done, self.total, self.cur = True, kind, scope, 0, len(symbols), ""
        threading.Thread(target=self._work, args=(kind, scope, symbols, names), daemon=True).start()
        return True

    def _step(self, sym: str):
        with self.lock:
            self.done += 1
            self.cur = sym

    def _work(self, kind: str, scope: str, symbols: list[str], names: dict) -> None:
        pins = store.load_pins()
        rows, errors, retry = [], [], []

        def one(sym, min_bars):
            if kind == "best":
                return compute_best(sym, min_bars=min_bars)
            return scan_one(sym, pins, names, min_bars)

        try:
            with ThreadPoolExecutor(WORKERS) as ex:
                futs = {ex.submit(one, s, 60): s for s in symbols}
                for f in as_completed(futs):
                    s = futs[f]
                    try:
                        r = f.result()
                        if r is None:
                            retry.append(s)
                        elif kind == "scan":
                            rows.append(r)
                    except Exception as e:
                        errors.append(f"{s}: {e}")
                    self._step(s)
                # 2. tur: az veri / sinyal yok çıkanlar minBars=30 ile
                with self.lock:
                    self.total += len(retry)
                futs = {ex.submit(one, s, 30): s for s in retry}
                low = 0
                for f in as_completed(futs):
                    s = futs[f]
                    try:
                        r = f.result()
                        if r is not None:
                            low += 1
                            if kind == "scan":
                                rows.append(r)
                    except Exception as e:
                        errors.append(f"{s}: {e}")
                    self._step(s)
            res = {"ts": time.time(), "time": datetime.now().isoformat(timespec="minutes"), "kind": kind, "scope": scope,
                   "count": len(symbols), "rows": rows, "low": low, "errors": errors[:30], "error_count": len(errors)}
        except Exception as e:
            res = {"ts": time.time(), "time": datetime.now().isoformat(timespec="minutes"), "kind": kind, "scope": scope,
                   "count": len(symbols), "rows": [], "errors": [str(e)], "error_count": 1}
        with self.lock:
            self.running = False
            if kind == "scan":
                self.results[scope] = res
                self._save()
            else:
                self.best_done = res["time"]


JOB = Job()


# ---------------- pin işlemleri ----------------

def pins_post(body: dict) -> dict:
    """{symbol, pin|null} · {notifyAll: bool, symbols: [...]} · {pinBest: true, symbols: [...]}"""
    store.SYNC.pull()  # başka yerde yapılan değişikliklerin üstüne yaz
    pins = store.load_pins()
    failed = []
    if "symbol" in body:
        sym = body["symbol"].upper()
        if body.get("pin") is None:
            pins.pop(sym, None)
        else:
            pins[sym] = store.clean_pin(body["pin"])
    elif "notifyAll" in body:
        on, syms = bool(body["notifyAll"]), [s.upper() for s in body.get("symbols") or []]
        if not on and not syms:  # 🔕 Tümünü kapat
            for p in pins.values():
                p["notify"] = False
        for s in syms:
            if s in pins:
                pins[s]["notify"] = on
            elif on:  # pinsiz satır: en iyi ayarla otomatik sabitlenir
                b = store.fresh_best(s)
                try:
                    b = b or compute_best(s) or compute_best(s, min_bars=30)
                except Exception:
                    b = None
                if b:
                    pins[s] = store.clean_pin(b | {"notify": True})
                else:
                    failed.append(s)
    elif body.get("pinBest"):
        for s in [x.upper() for x in body.get("symbols") or []]:
            try:
                b = store.fresh_best(s) or compute_best(s) or compute_best(s, min_bars=30)
            except Exception:
                b = None
            if b:
                pins[s] = store.clean_pin(b | {"notify": pins.get(s, {}).get("notify", False)})
            else:
                failed.append(s)
    else:
        raise ValueError("geçersiz istek")
    store.save_pins(pins)
    return {"pins": pins, "failed": failed, "sync": store.SYNC.snapshot()}
