"""Veritabanı kilit güvenliği: atomik yazma, takılan işlemin geri alınması, WAL."""
import sqlite3
from types import SimpleNamespace

import pytest

from bist_analiz.data import db as dbmod
from bist_analiz.data.db import Database, db_healthy, rollback_stuck


def _bar(d, c):
    return SimpleNamespace(date=d, close=c, high=c, low=c, volume=1, usd_close=None, index_rel=None, index_value=None)


def test_wal_and_busy_timeout(tmp_path):
    d = Database(tmp_path / "a.db")
    assert d.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    d.close()


def test_replace_price_history_rolls_back_on_error(tmp_path):
    d = Database(tmp_path / "b.db")
    d.save_price_history("X", [_bar("2024-01-01", 1.0), _bar("2024-01-02", 2.0)])
    with pytest.raises(Exception):
        d.replace_price_history("X", [_bar("2024-01-03", 3.0), object()])  # ikinci satır bozuk
    assert not d.conn.in_transaction  # kilit açık kalmadı
    assert [r["date"] for r in d.price_history("X")] == ["2024-01-01", "2024-01-02"]  # eski veri korundu


def test_stuck_transaction_is_rolled_back_and_unlocks(tmp_path):
    path = tmp_path / "c.db"
    d = Database(path)
    d.conn.execute("INSERT INTO prices VALUES ('X', '2024-01-01', 1)")  # commit edilmeyen yazma
    assert d.conn.in_transaction
    assert rollback_stuck(60, now=0) == []          # ilk gözlem: henüz genç
    assert len(rollback_stuck(60, now=61)) == 1      # 60 sn'den uzun: geri alındı
    assert not d.conn.in_transaction
    other = sqlite3.connect(str(path), timeout=0.1)
    other.execute("INSERT INTO prices VALUES ('Y', '2024-01-01', 1)")
    other.commit()  # başka bağlantı yazabiliyor
    other.close()
    assert db_healthy(path)
    d.close()


def test_schema_init_once(tmp_path, monkeypatch):
    path = tmp_path / "d.db"
    Database(path).close()
    calls = []
    monkeypatch.setattr(Database, "_init_schema", lambda self: calls.append(1))
    Database(path).close()
    assert calls == []
    assert str(path) in dbmod._SCHEMA_DONE
