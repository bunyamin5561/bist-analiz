"""İş Yatırım'dan tüm şirketleri veritabanına senkronize eder.

Komut satırı:
    python -m bist_analiz.data.sync                 # tüm şirketler
    python -m bist_analiz.data.sync THYAO ARCLK     # sadece verilenler
    python -m bist_analiz.data.sync --stale-days 30 # son 30 günde güncellenmeyenler
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta

from ..core.statements import FinancialPeriod, decumulate
from .db import Database
from .isyatirim import IsYatirimClient


def to_quarterly(cumulative: list[FinancialPeriod]) -> list[FinancialPeriod]:
    """Yıl içi kümülatif dönemleri çeyreklere ayırır; eksik çeyrek varsa o yılın sonrası atlanır."""
    by_year: dict[int, list[FinancialPeriod]] = {}
    for p in cumulative:
        by_year.setdefault(p.year, []).append(p)
    out: list[FinancialPeriod] = []
    for year in sorted(by_year):
        ps = sorted(by_year[year], key=lambda p: p.quarter)
        run: list[FinancialPeriod] = []
        for p in ps:
            if p.quarter != len(run) + 1:
                break  # boşluk: yıl içinde ayrıştırılamaz
            run.append(p)
        if run:
            out.extend(decumulate(run))
    return out


def sync(
    db: Database,
    tickers: list[str] | None = None,
    years_back: int = 2,
    stale_days: int | None = None,
    client: IsYatirimClient | None = None,
    progress: Callable[[int, int, str, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_start: Callable[[int, int, str], None] | None = None,
) -> dict[str, int]:
    """Şirket listesini ve fiyatları günceller, sonra mali tabloları çeker.

    Dönen sözlük: {"ok": n, "skipped": n, "failed": n}
    """
    client = client or IsYatirimClient()
    today = date.today()
    stats = {"ok": 0, "skipped": 0, "failed": 0}

    companies = client.companies()
    for c in companies:
        db.upsert_company(c.ticker, c.name, c.sector, c.market_cap_mn)
        if c.price:
            db.set_price(c.ticker, today.isoformat(), c.price)

    targets = [c.ticker for c in companies]
    if tickers:
        wanted = {t.upper() for t in tickers}
        targets = [t for t in targets if t in wanted]
    if stale_days is not None:
        cutoff = (datetime.now() - timedelta(days=stale_days)).isoformat()
        targets = [t for t in targets if ((db.company(t) or {}).get("updated") or "") < cutoff]

    for i, ticker in enumerate(targets, start=1):
        if should_stop and should_stop():
            break
        if on_start:  # İş Yatırım yavaşken de ilerleme görünsün: hangi hisse çekiliyor
            on_start(i - 1, len(targets), ticker)
        try:
            cumulative = client.statements(ticker, today.year - years_back, today.year)
            quarterly = to_quarterly(cumulative)
            if not quarterly:
                stats["skipped"] += 1
                status = "atlandı (banka/sigorta veya veri yok)"
            else:
                # kaynak bazen yarım yanıt döndürüyor (ör. yalnız ilk çeyrek): kayıtlı veriden eksikse üzerine yazma
                first = quarterly[0].period
                stored = [p.period for p in db.periods(ticker) if p.period >= first]
                if stored and (quarterly[-1].period < stored[-1] or len(quarterly) < len(stored)):
                    stats["failed"] += 1
                    status = f"eksik yanıt ({len(quarterly)} çeyrek, kayıtlı {len(stored)}): kayıtlı veri korundu"
                    if progress:
                        progress(i, len(targets), ticker, status)
                    continue
                db.merge_periods(ticker, quarterly)  # daha eski çeyrekler (ör. 2019–2023) silinmez
                stats["ok"] += 1
                status = f"{len(quarterly)} çeyrek"
            db.mark_updated(ticker, datetime.now().isoformat(timespec="seconds"))
        except Exception as e:  # tek şirket hatası tüm senkronu durdurmasın
            stats["failed"] += 1
            status = f"hata: {e}"
        if progress:
            progress(i, len(targets), ticker, status)
    return stats


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="BIST verilerini güncelle")
    ap.add_argument("tickers", nargs="*", help="Sadece bu şirketler (boşsa hepsi)")
    ap.add_argument("--years-back", type=int, default=2)
    ap.add_argument("--stale-days", type=int, default=None)
    args = ap.parse_args(argv)

    def show(i: int, n: int, t: str, s: str) -> None:
        print(f"[{i}/{n}] {t}: {s}", flush=True)

    stats = sync(Database(), args.tickers or None, args.years_back, args.stale_days, progress=show)
    print(f"Bitti. Başarılı: {stats['ok']}, atlanan: {stats['skipped']}, hatalı: {stats['failed']}")
    sys.exit(0)


if __name__ == "__main__":
    main()
