import random

from bist_analiz.core import at_best as A


def walk(n, start, step, seed):
    r, p, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = p
        p *= 1 + r.uniform(-0.02, 0.021)
        out.append({"t": start + i * step, "o": o, "h": max(o, p) * 1.005, "l": min(o, p) * 0.995, "c": p, "v": 1000 + r.randint(0, 5000)})
    return out


def test_adj_matches_phone():
    assert abs(A.adj(60.0, 128) - (1.6 * 0.995 ** 128 - 1) * 100) < 1e-9


def test_backtest_buy_hold():
    b = walk(50, 0, 86400, 1)
    buy = [False] * 50
    buy[0] = True
    ret, tr, _ = A.backtest(b, buy, [False] * 50, 0)
    assert tr == 1
    assert abs(ret - (b[49]["c"] / b[1]["o"] - 1) * 100) < 1e-9


def test_signals_alternate():
    b = walk(600, 0, 86400, 2)
    _, buy, sell = A.compute(b, 1.0, 14, False)
    sides = [("b" if x else "s") for x, y in zip(buy, sell) if x or y]
    assert sides and all(a != c for a, c in zip(sides, sides[1:]))  # aynı yönde art arda sinyal yok


def test_optimize_picks_trading_setting():
    hourly = [dict(p, t=1_700_000_000 + (i // 9) * 86400 + (i % 9) * 3600) for i, p in enumerate(walk(1500, 0, 3600, 3))]
    daily = walk(800, 1_640_000_000, 86400, 4)
    best = A.optimize(daily, hourly)
    assert best is not None and best.tr > 0 and best.iv in A.IVS


def test_to_hours_blocks_from_0930():
    # 09:30 ... 17:30 İstanbul saatlik mumları: 2 saatlikte 09:30, 11:30, 13:30, 15:30, 17:30 blokları
    day0 = 20_000 * 86400 - A.IST
    hourly = [{"t": day0 + int((9.5 + k) * 3600), "o": 1, "h": 1, "l": 1, "c": 1, "v": 1} for k in range(9)]
    assert len(A.to_hours(hourly, 2)) == 5
    assert len(A.to_hours(hourly, 4)) == 3


def test_prev_signal_text():
    b = [{"t": 1_796_000_000 + i * 86400, "o": c, "h": c + 1, "l": c - 1, "c": c, "v": 0} for i, c in enumerate([100.0, 95.0, 80.0, 90.0])]
    t = A.prev_signal_text(b, [False, False, False, True], [True, False, False, False], 3)
    assert "SAT sinyalinden" in t and "-10.0%" in t and "en dip -21.0%" in t
