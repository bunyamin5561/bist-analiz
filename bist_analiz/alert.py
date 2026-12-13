"""Telegram bildirimi: 📌 sabitlenip 🔔 bildirimi açılan hisselerde AlphaTrend AL ve SAT sinyali,
ayrıca grafikte 🔔 alarm kurulan çizgilerin fiyatla kesişmesi (core/draw_alert.py, alerts/draw_alerts.json).

Telefondaki AlphaTrend.checkPins'in karşılığı. Bilgisayar kapalıyken de çalışsın diye GitHub Actions'ta
(.github/workflows/telegram-alert.yml) seans boyunca 15 dakikada bir çalışır; pinleri repodaki alerts/at_pins.json'dan okur
(web paneldeki 📌 / 🔔 değişiklikleri bu dosyaya yazılıp GitHub'a kendiliğinden gönderilir).

- Her zaman KAYITLI pin ayarı ve periyodu kullanılır.
- Yalnız kapanmış mumlar; son 2 kapanmış muma bakılır, aynı sinyal ikinci kez gönderilmez.
- 1S/2S/4S seans içinde her çalışmada; G (ve günün son saatlik mumu) kapanıştan ≥20 dk sonra.

Yerelde deneme (göndermeden):
    $env:PYTHONPATH = "."; .\\.venv\\Scripts\\python -m bist_analiz.alert --dry-run

Ortam değişkenleri: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (yoksa yalnız ekrana yazar),
ALERT_STATE (gönderilmiş sinyal kaydı, varsayılan ~/.bist_analiz/alert_sent.json)
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import requests

from .core import at_best as A
from .core import draw_alert as D
from .data.at_store import DRAW_ALERTS_FILE, PINS_FILE

SETTLE = 20 * 60  # kapanıştan sonra Yahoo'nun kapanış mumunu yayınlaması için pay


def send_telegram(text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"}, timeout=30)
    r.raise_for_status()
    return True


def pin_bars(sym: str, iv: str, now: float) -> list[dict]:
    """Telefondaki gibi: saatlik periyotlar 180 günlük saatlik veriden, günlük 2 yıllık veriden; yalnız kapanmış mumlar."""
    h = A.IV_HOURS.get(iv)
    bars = A.to_hours(A.fetch_hourly(sym, 180), h) if h else A.fetch_daily(sym, "2y")
    return A.closed_bars(iv, bars, now)


def message(sym: str, p: dict, bars: list[dict], at: list, buy: list, sell: list, i: int) -> str:
    iv = p["iv"]
    side_buy = buy[i]
    when = A.tr_time(bars[i]["t"], iv != "d") + (" mumu" if iv != "d" else "")
    head = f"{'📈' if side_buy else '📉'} {sym} - AlphaTrend {'AL' if side_buy else 'SAT'} ({A.IV_LABEL[iv]})"
    body = (A.prev_signal_text(bars, buy, sell, i) +
            f"{when} kapanış {bars[i]['c']:.2f} ₺ · AlphaTrend {at[i]:.2f} · "
            f"sabit ayar: çarpan {p['m']}, periyot {p['n']}, {'RSI' if p.get('nv') else 'MFI'}, {A.IV_LABEL[iv]}.")
    return f"{head}\n{body}\n\nAnaliz aracıdır; yatırım tavsiyesi değildir."


def check(pins: dict, sent: dict, now: float, dry: bool) -> tuple[int, list[str]]:
    market = A.is_market_hours(now)
    after_close = not market and now >= A.last_close(now) + SETTLE
    hourly_due = market or after_close
    new, errors = 0, []
    for sym, p in sorted(pins.items()):
        if not p.get("notify"):
            continue
        iv = p.get("iv", "d")
        if not (hourly_due if iv in A.IV_HOURS else after_close):
            continue
        try:
            bars = pin_bars(sym, iv, now)
        except Exception as e:
            errors.append(f"{sym}: {e}")
            continue
        if len(bars) < p["n"] + 10:
            continue
        at, buy, sell = A.compute(bars, p["m"], p["n"], bool(p.get("nv")))
        last = sent.get(sym, 0)
        for i in range(max(0, len(bars) - 2), len(bars)):
            t = bars[i]["t"]
            if t <= last or not (buy[i] or sell[i]):
                continue
            text = message(sym, p, bars, at, buy, sell, i)
            print("---\n" + text, flush=True)
            if dry:
                continue
            if not send_telegram(text):
                print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID tanımlı değil; gönderilmedi")
                continue
            sent[sym] = last = t
            new += 1
    return new, errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AlphaTrend pin bildirimi (Telegram)")
    ap.add_argument("--dry-run", action="store_true", help="Telegram'a gönderme, kaydı değiştirme")
    ap.add_argument("--pins", help="pin dosyası (varsayılan: alerts/at_pins.json)")
    ap.add_argument("--now", type=float, help="deneme için şimdiki zaman (epoch sn)")
    ap.add_argument("--test", action="store_true", help="çizim alarmları için deneme mesajı gönder (kayda dokunmaz)")
    a = ap.parse_args(argv)

    if a.test:
        draws = json.loads(DRAW_ALERTS_FILE.read_text(encoding="utf-8")) if DRAW_ALERTS_FILE.exists() else {}
        for text in D.test_messages(draws):
            print("---\n" + text, flush=True)
            if not a.dry_run and not send_telegram(text):
                print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID tanımlı değil; gönderilmedi")
                return 1
        return 0

    pins_path = Path(a.pins) if a.pins else PINS_FILE
    pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else {}
    state = Path(os.environ.get("ALERT_STATE") or Path.home() / ".bist_analiz" / "alert_sent.json")
    sent: dict = {}
    draw_state: dict = {}  # çizim alarmları: {id: {"sides": [...], "fired": ts}}
    if state.exists():
        try:
            raw = json.loads(state.read_text(encoding="utf-8"))
            sent = {k: v for k, v in raw.items() if isinstance(v, (int, float))}
            draw_state = raw.get("_draw") if isinstance(raw.get("_draw"), dict) else {}
        except ValueError:
            sent = {}
    now = a.now or time.time()
    active = [s for s, p in pins.items() if p.get("notify")]
    print(f"{len(pins)} sabit ayar, {len(active)} bildirim açık · seans {'içi' if A.is_market_hours(now) else 'dışı'}")
    new, errors = check(pins, sent, now, a.dry_run)
    draws = json.loads(DRAW_ALERTS_FILE.read_text(encoding="utf-8")) if DRAW_ALERTS_FILE.exists() else {}
    print(f"{len(D.flatten(draws))} çizim alarmı")
    dnew, derr = D.check(draws, draw_state, a.dry_run, send_telegram)
    new += dnew
    errors += derr
    for e in errors:
        print("  hata:", e)
    if not a.dry_run:
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps(sent | {"_draw": draw_state}, indent=1), encoding="utf-8")
    print(f"{new} bildirim gönderildi")
    return 1 if active and len(errors) > len(active) / 2 else 0


if __name__ == "__main__":
    raise SystemExit(main())
