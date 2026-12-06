"""Fiyat geçmişini güncel tutma: önce son günleri çeker, düzeltme (temettü/bölünme) fark edilirse tüm geçmişi yeniler."""
from __future__ import annotations

from datetime import date, timedelta

from .db import Database
from .isyatirim import IsYatirimClient

HISTORY_YEARS = 20  # grafikte gösterilen günlük geçmiş (İş Yatırım 2000'den veriyor)
_DEEP_TRIED: set[str] = set()  # kısa kayıtlı geçmişi derinleştirme denemesi (oturum başına bir kez)


def refresh_prices(db: Database, ticker: str, client: IsYatirimClient | None = None, years: int = HISTORY_YEARS) -> str:
    """Hissenin fiyat geçmişini günceller. Dönüş: 'güncel' | 'eklendi' | 'tam' (tam yeniden çekim)."""
    client = client or IsYatirimClient(delay=0)
    today = date.today()
    stored = db.price_history(ticker)
    last = stored[-1]["date"] if stored else None
    # kayıtlı geçmiş istenen derinlikten kısaysa (ör. eski 5 yıllık kayıt) bir kez tamamını çek; halka arzı yeni hisselerde
    # kaynak zaten kısa döner, oturum başına tek deneme yeterli
    shallow = bool(stored) and stored[0]["date"] > (today - timedelta(days=365 * years - 30)).isoformat() and ticker not in _DEEP_TRIED
    _DEEP_TRIED.add(ticker)
    if last and not shallow and len(stored) >= 250 and last >= (today - timedelta(days=45)).isoformat():
        start = date.fromisoformat(last) - timedelta(days=20)
        bars = client.prices(ticker, start, today)
        old = {r["date"]: r["close"] for r in stored if r["date"] >= start.isoformat()}
        overlap = [(old[b.date], b.close) for b in bars if b.date in old]
        same = overlap and all(abs(a / b - 1) < 0.002 for a, b in overlap if b)
        if same:
            new = [b for b in bars if b.date > last or b.date in old]
            db.save_price_history(ticker, new)
            if bars:
                db.set_price(ticker, bars[-1].date, bars[-1].close)
            return "eklendi" if any(b.date > last for b in bars) else "güncel"
    # ilk çekim, uzun boşluk ya da geçmiş fiyatlar değişmiş (yeni temettü/bölünme düzeltmesi): tamamını yenile
    bars = client.prices(ticker, today - timedelta(days=365 * years + 2), today)
    if bars:
        db.conn.execute("DELETE FROM price_history WHERE ticker = ?", (ticker,))
        db.save_price_history(ticker, bars)
        db.set_price(ticker, bars[-1].date, bars[-1].close)
    return "tam"
