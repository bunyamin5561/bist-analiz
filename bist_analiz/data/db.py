"""SQLite depolama: finansal dönemler ve fiyatlar."""
from __future__ import annotations

import sqlite3
import threading
import time
import weakref
from pathlib import Path

from ..core.statements import NUMERIC_FIELDS, FinancialPeriod

DEFAULT_DB = Path.home() / ".bist_analiz" / "bist.db"

BUSY_TIMEOUT = 30  # saniye: kilitli veritabanında hemen hata vermek yerine bekle
_SCHEMA_DONE: set[str] = set()  # şema kontrolü süreç başına bir kez (her istekte DDL kilit yarışı yaratıyordu)
_SCHEMA_LOCK = threading.Lock()
_OPEN: "weakref.WeakSet[Database]" = weakref.WeakSet()  # bekçinin izlediği açık bağlantılar


class Database:
    def __init__(self, path: Path | str = DEFAULT_DB):
        key = str(path)
        if key != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: bekçi takılan işlemi başka iş parçacığından geri alabilsin
        self.conn = sqlite3.connect(key, timeout=BUSY_TIMEOUT, check_same_thread=False)
        self._busy_since: float | None = None
        if key == ":memory:":
            self._init_schema()
        else:
            with _SCHEMA_LOCK:
                if key not in _SCHEMA_DONE:
                    # WAL: okuyucular yazanı, yazan okuyucuları beklemez; yarım kalan yazma okumayı kilitlemez
                    try:
                        self.conn.execute("PRAGMA journal_mode=WAL")
                    except sqlite3.OperationalError:
                        pass  # başka bağlantı açıkken geçilemezse bir sonraki açılışta denenir
                    self._init_schema()
                    _SCHEMA_DONE.add(key)
            _OPEN.add(self)

    def close(self) -> None:
        try:
            if self.conn.in_transaction:
                self.conn.rollback()
            self.conn.close()
        except sqlite3.Error:
            pass

    def __del__(self):
        self.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _init_schema(self) -> None:
        cols = ", ".join(f"{name} REAL NOT NULL DEFAULT 0" for name in NUMERIC_FIELDS)
        self.conn.executescript(f"""
            CREATE TABLE IF NOT EXISTS periods (
                ticker TEXT NOT NULL,
                period TEXT NOT NULL,
                {cols},
                PRIMARY KEY (ticker, period)
            );
            CREATE TABLE IF NOT EXISTS prices (
                ticker TEXT NOT NULL,
                date TEXT NOT NULL,
                close REAL NOT NULL,
                PRIMARY KEY (ticker, date)
            );
            CREATE TABLE IF NOT EXISTS price_history (
                ticker TEXT NOT NULL,
                date TEXT NOT NULL,
                close REAL NOT NULL,
                high REAL,
                low REAL,
                volume REAL,
                usd_close REAL,
                index_rel REAL,
                PRIMARY KEY (ticker, date)
            );
            CREATE TABLE IF NOT EXISTS companies (
                ticker TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                sector TEXT NOT NULL,
                market_cap_mn REAL,
                updated TEXT
            );
        """)
        # şema güncellemesi: yeni mali tablo alanları
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(periods)")}
        for name in NUMERIC_FIELDS:
            if name not in have:
                self.conn.execute(f"ALTER TABLE periods ADD COLUMN {name} REAL NOT NULL DEFAULT 0")
        self.conn.commit()
        # şema güncellemesi: BIST 100 değeri sütunu
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(price_history)")}
        if "index_value" not in cols:
            self.conn.execute("ALTER TABLE price_history ADD COLUMN index_value REAL")
            self.conn.commit()

    def upsert_company(self, ticker: str, name: str, sector: str, market_cap_mn: float | None) -> None:
        with self.conn:  # hata olursa geri alınır (commit başarısız olsa da işlem açık kalmaz)
            self.conn.execute(
                "INSERT INTO companies (ticker, name, sector, market_cap_mn) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, sector=excluded.sector, "
                "market_cap_mn=excluded.market_cap_mn",
                (ticker, name, sector, market_cap_mn),
            )

    def mark_updated(self, ticker: str, when: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE companies SET updated = ? WHERE ticker = ?", (when, ticker))

    def company(self, ticker: str) -> dict | None:
        row = self.conn.execute(
            "SELECT ticker, name, sector, market_cap_mn, updated FROM companies WHERE ticker = ?", (ticker,)
        ).fetchone()
        return dict(zip(("ticker", "name", "sector", "market_cap_mn", "updated"), row)) if row else None

    def companies(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT ticker, name, sector, market_cap_mn, updated FROM companies ORDER BY ticker"
        ).fetchall()
        return [dict(zip(("ticker", "name", "sector", "market_cap_mn", "updated"), r)) for r in rows]

    def replace_price_history(self, ticker: str, bars) -> None:
        """Hissenin tüm fiyat geçmişini tek işlemde yeniler (yarıda kalırsa eski veri korunur)."""
        with self.conn:
            self.conn.execute("DELETE FROM price_history WHERE ticker = ?", (ticker,))
            self._insert_bars(ticker, bars)

    def save_price_history(self, ticker: str, bars) -> None:
        with self.conn:
            self._insert_bars(ticker, bars)

    def _insert_bars(self, ticker: str, bars) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO price_history (ticker, date, close, high, low, volume, usd_close, index_rel, index_value)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(ticker, b.date, b.close, b.high, b.low, b.volume, b.usd_close, b.index_rel, getattr(b, "index_value", None))
             for b in bars],
        )

    def price_history(self, ticker: str, since: str = "") -> list[dict]:
        cols = ("date", "close", "high", "low", "volume", "usd_close", "index_rel", "index_value")
        rows = self.conn.execute(
            f"SELECT {', '.join(cols)} FROM price_history WHERE ticker = ? AND date >= ? ORDER BY date",
            (ticker, since),
        ).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def last_price_date(self, ticker: str) -> str | None:
        row = self.conn.execute("SELECT MAX(date) FROM price_history WHERE ticker = ?", (ticker,)).fetchone()
        return row[0] if row else None

    def replace_periods(self, ticker: str, periods: list[FinancialPeriod]) -> None:
        with self.conn:  # silme ve yazma tek işlem: hata olursa geri alınır, kilit açık kalmaz
            self.conn.execute("DELETE FROM periods WHERE ticker = ?", (ticker,))
            for p in periods:
                self._insert_period(p)

    def merge_periods(self, ticker: str, periods: list[FinancialPeriod]) -> None:
        """Yalnızca çekilen aralığı (ilk çekilen dönem ve sonrası) yeniler; daha eski çeyrekler korunur."""
        if not periods:
            return
        first = min(p.period for p in periods)
        with self.conn:
            self.conn.execute("DELETE FROM periods WHERE ticker = ? AND period >= ?", (ticker, first))
            for p in periods:
                self._insert_period(p)

    def upsert_period(self, p: FinancialPeriod) -> None:
        with self.conn:
            self._insert_period(p)

    def _insert_period(self, p: FinancialPeriod) -> None:
        names = ("ticker", "period", *NUMERIC_FIELDS)
        placeholders = ", ".join("?" for _ in names)
        self.conn.execute(
            f"INSERT OR REPLACE INTO periods ({', '.join(names)}) VALUES ({placeholders})",
            [getattr(p, n) for n in names],
        )

    def periods(self, ticker: str) -> list[FinancialPeriod]:
        names = ("ticker", "period", *NUMERIC_FIELDS)
        rows = self.conn.execute(
            f"SELECT {', '.join(names)} FROM periods WHERE ticker = ? ORDER BY period", (ticker,)
        ).fetchall()
        return [FinancialPeriod(**dict(zip(names, row))) for row in rows]

    def tickers(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT DISTINCT ticker FROM periods ORDER BY ticker")]

    def set_price(self, ticker: str, date: str, close: float) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO prices VALUES (?, ?, ?)", (ticker, date, close))

    def latest_price(self, ticker: str) -> float | None:
        row = self.conn.execute(
            "SELECT close FROM prices WHERE ticker = ? ORDER BY date DESC LIMIT 1", (ticker,)
        ).fetchone()
        return row[0] if row else None


def rollback_stuck(max_age: float = 60.0, now: float | None = None) -> list[str]:
    """Açık işlemi max_age saniyeden uzun süren bağlantıları geri alır (kilidi bırakır). Geri alınanları döndürür.

    Normal yazmalar milisaniyeler içinde commit edilir; bu kadar uzun açık kalan işlem yarıda kalmış demektir
    (ör. commit "database is locked" ile başarısız olup bağlantı açık kaldıysa).
    """
    now = time.monotonic() if now is None else now
    fixed = []
    for db in list(_OPEN):
        try:
            if not db.conn.in_transaction:
                db._busy_since = None
                continue
            if db._busy_since is None:
                db._busy_since = now
            if now - db._busy_since >= max_age:
                db.conn.rollback()
                db._busy_since = None
                fixed.append(f"{id(db):x}")
        except sqlite3.Error:
            pass  # kapanmış bağlantı
    return fixed


def db_healthy(path: Path | str = DEFAULT_DB, timeout: float = 5.0) -> bool:
    """Veritabanı okunabiliyor mu (kilit takılmış mı)?"""
    try:
        c = sqlite3.connect(str(path), timeout=timeout)
        try:
            c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            return True
        finally:
            c.close()
    except sqlite3.Error:
        return False


def start_watchdog(path: Path | str = DEFAULT_DB, interval: float = 5.0, max_age: float = 60.0, log=print) -> threading.Thread:
    """Arka planda takılan işlemleri geri alır ve veritabanının okunabildiğini denetler."""
    def loop():
        bad = 0
        while True:
            time.sleep(interval)
            try:
                for f in rollback_stuck(max_age):
                    log(f"[db-bekçi] {max_age:.0f} sn'den uzun açık kalan işlem geri alındı (bağlantı {f})")
                if int(time.monotonic()) % 60 < interval:  # dakikada bir okuma denetimi
                    if db_healthy(path):
                        bad = 0
                    else:
                        bad += 1
                        log(f"[db-bekçi] veritabanı okunamıyor (kilitli), {bad}. kez")
                        # sürecin kendi bağlantıları kilitliyorsa yaşına bakmadan geri al
                        if bad >= 2:
                            for f in rollback_stuck(0):
                                log(f"[db-bekçi] kilit için işlem geri alındı (bağlantı {f})")
            except Exception as e:  # bekçi asla durmasın
                log(f"[db-bekçi] hata: {e}")
    t = threading.Thread(target=loop, daemon=True, name="db-watchdog")
    t.start()
    return t
