"""Sinyal sistemi çekirdeği testleri (sentetik veri)."""
import numpy as np
import pandas as pd

from bist_analiz.core.live import liquid_mask
from bist_analiz.core.system import Exit, SystemSpec, simulate, summarize


def frame(closes, atr=1.0):
    idx = pd.bdate_range("2024-01-01", periods=len(closes))
    c = np.array(closes, float)
    return pd.DataFrame({"close": c, "high": c + 0.5, "low": c - 0.5, "atr": atr,
                         "st": 1, "st2": 1, "ema20": c - 100, "kijun": c - 100, "at_sell": False}, index=idx)


def test_stop_hit():
    d = frame([100, 101, 97, 95, 96])
    ent = np.array([True, False, False, False, False])
    t = simulate(d, ent, Exit(stop=3.0, hold=10), detail=True)[0]
    assert t["why"] == "stop" and t["exit"] == 97.0 and t["j"] == 2


def test_target_and_cost():
    d = frame([100, 101, 103, 105])
    t = simulate(d, np.array([True, False, False, False]), Exit(stop=3.0, target=4.0, hold=10), detail=True)[0]
    assert t["why"] == "hedef" and abs(t["ret"] - (104 / 100 - 1 - 0.003)) < 1e-12


def test_trailing_stop_ratchets():
    d = frame([100, 105, 110, 108, 106.4])
    t = simulate(d, np.array([True, False, False, False, False]), Exit(stop=3.0, trail=3.0, hold=10), detail=True)[0]
    # en yüksek 110.5 - 3 = 107.5 -> son gün düşük 105.9 stop'u tetikler
    assert t["why"] == "stop" and abs(t["exit"] - 107.5) < 1e-9
    assert t["stop_path"] == sorted(t["stop_path"])  # stop yalnızca yukarı gider


def test_open_position_detected():
    d = frame([100, 101, 102])
    t = simulate(d, np.array([False, True, False]), Exit(stop=3.0, hold=10), detail=True)[0]
    assert t["open"] and t["why"] == "açık" and t["days_left"] == 9


def test_entry_on_last_day_is_open_signal():
    d = frame([100, 101, 102])
    trades = simulate(d, np.array([False, False, True]), Exit(stop=3.0, hold=10), detail=True)
    assert trades[0]["open"] and trades[0]["i"] == 2
    assert simulate(d, np.array([False, False, True]), Exit(stop=3.0, hold=10)) == []  # araştırma yolu son günü atlar


def test_signal_exit_supertrend():
    d = frame([100, 101, 102, 103])
    d.loc[d.index[2], "st"] = -1
    t = simulate(d, np.array([True, False, False, False]), Exit(stop=3.0, signal="st", hold=10), detail=True)[0]
    assert t["why"] == "sinyal" and t["j"] == 2


def test_no_overlapping_trades():
    d = frame([100, 101, 102, 103, 104, 105])
    trades = simulate(d, np.ones(6, bool), Exit(stop=3.0, hold=2))
    assert [(i, j) for i, j, *_ in trades] == [(0, 2), (3, 5)]


def test_summarize_caps_outliers():
    s = summarize(np.array([2.0, -0.1, 0.1]))
    assert s["avg_cap"] < s["avg"] and s["pf_cap"] < s["pf"]


def test_liquid_mask(monkeypatch):
    import bist_analiz.core.live as live
    monkeypatch.setattr(live, "_HIST", {"date": "2024-01-03", "intervals": {"AAA": [["2024-01-02", "2024-01-02"]]}})
    dates = pd.bdate_range("2024-01-01", periods=5)
    assert list(liquid_mask("AAA", dates, True)) == [False, True, False, True, True]
    assert list(liquid_mask("AAA", dates, False)) == [False, True, False, False, False]


def test_spec_conditions():
    from bist_analiz.core.system import BASES, FILTERS
    spec = SystemSpec(name="t", base="MACDx", filters=("adx", "cmf"), exit=Exit())
    assert spec.entry_rules()[0] and len(spec.entry_rules()) == 3
    assert set(spec.filters) <= set(FILTERS) and spec.base in BASES


def test_downtrend_break_no_lookahead():
    from bist_analiz.core.indicators import downtrend_break
    h = np.array([10, 12, 14, 20, 14, 12, 11, 10, 11, 13, 15, 13, 11, 10, 9, 9, 10, 11, 14, 16, 17], float)
    c = h - 0.5
    brk, line = downtrend_break(h, c, 2)
    assert list(np.flatnonzero(brk)) == [17]
    # geleceği değiştirmek geçmiş sinyali etkilememeli
    h2, c2 = h.copy(), c.copy()
    h2[18:] = 1; c2[18:] = 0.5
    brk2, _ = downtrend_break(h2, c2, 2)
    assert brk2[17] and not brk2[:17].any()


def test_downtrend_requires_lower_high():
    from bist_analiz.core.indicators import downtrend_break
    h = np.array([10, 12, 15, 12, 10, 12, 20, 12, 10, 11, 12, 25, 26], float)  # yükselen tepeler
    brk, line = downtrend_break(h, h - 0.1, 2)
    assert not brk.any()
