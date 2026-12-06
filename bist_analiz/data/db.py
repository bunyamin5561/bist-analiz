"""SQLite depolama: finansal dönemler ve fiyatlar."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ..core.statements import NUMERIC_FIELDS, FinancialPeriod

DEFAULT_DB = Path.home() / ".bist_analiz" / "bist.db"


class Database:
    def __init__(self, path: Path | str = DEFAULT_DB):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self._init_schema()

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
        self.conn.execute(
            "INSERT INTO companies (ticker, name, sector, market_cap_mn) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, sector=excluded.sector, "
            "market_cap_mn=excluded.market_cap_mn",
            (ticker, name, sector, market_cap_mn),
        )
        self.conn.commit()

    def mark_updated(self, ticker: str, when: str) -> None:
        self.conn.execute("UPDATE companies SET updated = ? WHERE ticker = ?", (when, ticker))
        self.conn.commit()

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

    def save_price_history(self, ticker: str, bars) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO price_history (ticker, date, close, high, low, volume, usd_close, index_rel, index_value)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(ticker, b.date, b.close, b.high, b.low, b.volume, b.usd_close, b.index_rel, getattr(b, "index_value", None))
             for b in bars],
        )
        self.conn.commit()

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
        self.conn.execute("DELETE FROM periods WHERE ticker = ?", (ticker,))
        for p in periods:
            self.upsert_period(p)

    def upsert_period(self, p: FinancialPeriod) -> None:
        names = ("ticker", "period", *NUMERIC_FIELDS)
        placeholders = ", ".join("?" for _ in names)
        self.conn.execute(
            f"INSERT OR REPLACE INTO periods ({', '.join(names)}) VALUES ({placeholders})",
            [getattr(p, n) for n in names],
        )
        self.conn.commit()

    def periods(self, ticker: str) -> list[FinancialPeriod]:
        names = ("ticker", "period", *NUMERIC_FIELDS)
        rows = self.conn.execute(
            f"SELECT {', '.join(names)} FROM periods WHERE ticker = ? ORDER BY period", (ticker,)
        ).fetchall()
        return [FinancialPeriod(**dict(zip(names, row))) for row in rows]

    def tickers(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT DISTINCT ticker FROM periods ORDER BY ticker")]

    def set_price(self, ticker: str, date: str, close: float) -> None:
        self.conn.execute("INSERT OR REPLACE INTO prices VALUES (?, ?, ?)", (ticker, date, close))
        self.conn.commit()

    def latest_price(self, ticker: str) -> float | None:
        row = self.conn.execute(
            "SELECT close FROM prices WHERE ticker = ? ORDER BY date DESC LIMIT 1", (ticker,)
        ).fetchone()
        return row[0] if row else None
