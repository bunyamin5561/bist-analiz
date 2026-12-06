"""Telegram sinyal bildirimi: likit 200'ü sistem tarayıcıyla aynı kurallarla tarar, yeni GİR sinyallerini Telegram'a yollar.

Bilgisayar kapalıyken de çalışsın diye GitHub Actions'ta (.github/workflows/telegram-alert.yml) saatte bir çalışır.
Yerelde deneme:
    $env:PYTHONPATH = "."; .\\.venv\\Scripts\\python -m bist_analiz.alert --dry-run --tickers THYAO ASELS

Ortam değişkenleri:
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  Telegram botu (yoksa mesaj yalnızca ekrana yazılır)
    ALERT_SYSTEMS                         virgülle sistem kimlikleri (varsayılan: at1h)
    ALERT_DB                              veritabanı yolu (varsayılan: ~/.bist_analiz/bist.db)
    ALERT_STATE                           gönderilmiş sinyallerin kaydı (varsayılan: veritabanının yanında alert_sent.json)
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from .core.live import liquid_universe, run_system, xu100_series
from .core.system_active import SYSTEMS
from .data.db import DEFAULT_DB, Database
from .data.isyatirim import IsYatirimClient
from .data.refresh import refresh_prices
from .web.server import hourly_frame

YEARS = 5            # günlük geçmiş derinliği (sistemler için yeterli, ilk çekimi hafifletir)
WINDOW_H = 6         # son kaç saatte açılmış işlem "yeni" sayılır (gecikmiş/atlanmış çalışmaları da yakalar)
IST_OFFSET = 10800   # grafikteki saatlik zaman damgaları İstanbul saatine kaydırılmış epoch


def _stamp(x) -> str:
    if isinstance(x, (int, float)):
        return datetime.fromtimestamp(x, tz=timezone.utc).strftime("%d.%m.%Y %H:%M")
    return str(x)


def _is_recent(entry, now_ist: float) -> bool:
    if isinstance(entry, (int, float)):
        return now_ist - entry <= WINDOW_H * 3600
    # günlük sistem: tarih metni; son 3 gün
    return (datetime.now() - datetime.fromisoformat(str(entry))).days <= 3


def send_telegram(text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"}, timeout=30)
    r.raise_for_status()
    return True


def scan(tickers: list[str], systems: list[str], db: Database) -> tuple[list[dict], list[str]]:
    client = IsYatirimClient(delay=0.25)
    now_ist = time.time() + IST_OFFSET
    found, errors, xu = [], [], None
    for k, t in enumerate(tickers, 1):
        try:
            refresh_prices(db, t, client, years=YEARS)
            if xu is None:
                xu = xu100_series(db)
            rows = db.price_history(t)
            for sid in systems:
                r = run_system(t, rows, sid, hourly=hourly_frame(t) if sid != "daily" else None, xu=xu)
                for tr in r.get("trades", []):
                    if tr["open"] and _is_recent(tr["entry_date"], now_ist):
                        found.append({"system": sid, "ticker": t, "entry_date": tr["entry_date"], "entry": tr["entry"],
                                      "stop": tr.get("stop_now"), "close": r.get("last_close")})
        except Exception as e:
            errors.append(f"{t}: {e}")
        if k % 25 == 0:
            print(f"{k}/{len(tickers)} tarandı", flush=True)
    return found, errors


def message(s: dict) -> str:
    lines = [f"🟢 GİR: {s['ticker']}", SYSTEMS[s["system"]]["spec"].name,
             f"Sinyal mumu: {_stamp(s['entry_date'])}", f"Giriş: {s['entry']:.2f}  Son: {s['close']:.2f}"]
    if s.get("stop"):
        lines.append(f"Stop: {s['stop']:.2f}")
    lines.append("Analiz aracıdır; yatırım tavsiyesi değildir.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tickers", nargs="*", help="yalnız bu hisseler (varsayılan: likit 200)")
    ap.add_argument("--dry-run", action="store_true", help="Telegram'a gönderme, kaydı değiştirme")
    a = ap.parse_args(argv)

    systems = [s.strip() for s in os.environ.get("ALERT_SYSTEMS", "at1h").split(",") if s.strip()]
    db_path = Path(os.environ.get("ALERT_DB") or DEFAULT_DB)
    state_path = Path(os.environ.get("ALERT_STATE") or db_path.parent / "alert_sent.json")
    sent: dict = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}

    tickers = a.tickers or liquid_universe()["tickers"]
    found, errors = scan(tickers, systems, Database(db_path))
    print(f"{len(tickers)} hisse, {len(found)} açık yeni işlem, {len(errors)} hata")
    for e in errors[:10]:
        print("  hata:", e)

    new = 0
    for s in found:
        key = f"{s['system']}|{s['ticker']}|{s['entry_date']}"
        if key in sent:
            continue
        text = message(s)
        print("---\n" + text)
        if a.dry_run:
            continue
        if send_telegram(text):
            sent[key] = datetime.now().isoformat(timespec="minutes")
            new += 1
        else:
            print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID tanımlı değil; gönderilmedi")
    if not a.dry_run:
        cutoff = time.time() - 30 * 86400  # 30 günden eski kayıtları at
        sent = {k: v for k, v in sent.items() if datetime.fromisoformat(v).timestamp() > cutoff}
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(sent, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{new} bildirim gönderildi")
    # hisselerin çoğu hata verdiyse (kaynak engeli vb.) iş akışı kırmızı görünsün
    return 1 if tickers and len(errors) > len(tickers) / 2 else 0


if __name__ == "__main__":
    raise SystemExit(main())
