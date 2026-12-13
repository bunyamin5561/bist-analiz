"""Çizim alarmı: çizgi geometrisi (drawings.js ile aynı) ve tetiklenme."""
from bist_analiz.core import draw_alert as D


def _bars(closes):
    # günlük, ardışık tarih; yüksek/düşük kapanışın ±1'i
    return [{"t": f"2026-01-{i + 1:02d}", "h": c + 1, "l": c - 1, "c": c} for i, c in enumerate(closes)]


def test_logical_past_and_future():
    times = ["2026-01-01", "2026-01-02", "2026-01-05"]
    assert D.logical(times, "2026-01-02", "D") == 1
    assert D.logical(times, "2026-01-03", "D") == 2  # ilk >= t
    fut = D.logical(times, "2026-01-12", "D")
    assert abs(fut - (2 + 7 / (365 / 252))) < 1e-9
    assert D.logical(times, D._secs("2026-01-02") + 3600 * 14, "D") == 1  # saatlik nokta: o günün mumu


def test_trend_extends_right_and_channel_offset():
    bars = _bars([10] * 10)
    times = [b["t"] for b in bars]
    it = {"type": "trend", "pts": [{"t": times[0], "p": 10}, {"t": times[2], "p": 12}]}
    (_, f), = D.lines(it, times, "D")
    assert f(5.0) == 15 and f(-1.0) is None
    ch = {"type": "channel", "pts": [{"t": times[0], "p": 10}, {"t": times[2], "p": 12}, {"t": times[1], "p": 6}]}
    (n1, lo), (n2, hi) = D.lines(ch, times, "D")
    assert "alt" in n1 and "üst" in n2
    assert lo(4.0) == 9 and hi(4.0) == 14


def test_touch_after_creation_fires_once():
    closes = [10, 10, 10, 10, 13]
    bars = _bars(closes)
    created = D._secs("2026-01-03") + 12 * 3600 - D.IST  # 3. gün öğlen
    it = {"id": "a", "sym": "X", "type": "hline", "tf": "D", "created": created, "pts": [{"t": bars[0]["t"], "p": 12.5}]}
    st = {}
    hit = D.evaluate(it, bars, st)
    assert hit and hit[1] == 12.5 and hit[2]["t"] == "2026-01-05"
    # öncesindeki mumlar (alarmdan önce değmiş olsa bile) tetiklemez
    it2 = dict(it, pts=[{"t": bars[0]["t"], "p": 10.5}], created=D._secs("2026-01-05") + 3600 * 20 - D.IST)
    assert D.evaluate(it2, bars, {}) is None


def test_side_change_fires():
    bars = _bars([10, 10, 10])
    it = {"id": "b", "sym": "X", "type": "hline", "tf": "D", "created": None, "pts": [{"t": bars[0]["t"], "p": 11.5}]}
    st = {}
    assert D.evaluate(it, bars, st) is None and st["sides"] == [-1]
    bars[-1] = dict(bars[-1], c=12, h=12.2, l=11.8)
    assert D.evaluate(it, bars, st)


def test_check_marks_fired_and_rearms_on_move(monkeypatch):
    bars = _bars([10, 10, 14])
    monkeypatch.setattr(D, "fetch_bars", lambda s, tf: bars)
    created = D._secs("2026-01-01") + 3600 * 20 - D.IST
    item = {"id": "c", "sym": "X", "type": "hline", "tf": "D", "created": created, "pts": [{"t": "2026-01-01", "p": 13}]}
    data, state, sent = {"cl": [item]}, {}, []
    assert D.check(data, state, False, lambda t: sent.append(t) or True) == (1, [])
    assert D.check(data, state, False, lambda t: sent.append(t) or True) == (0, [])  # bir kez
    item["pts"] = [{"t": "2026-01-01", "p": 13.5}]
    assert D.check(data, state, False, lambda t: sent.append(t) or True) == (1, [])  # taşındı: yeniden kuruldu
    assert len(sent) == 2 and "X" in sent[0]
    assert D.check({}, state, False, lambda t: True) == (0, []) and state == {}  # silinen alarmın kaydı temizlenir


def test_cross_timeframe_points():
    # günlük çizgi noktası saatlik mumlarda o günün son mumuna; saatlik nokta günlükte o günün mumuna düşer
    day = D._secs("2026-01-02")
    hourly = [day + h * 3600 for h in (9.5, 10.5, 17.5)] + [day + 86_400 + 9.5 * 3600]
    assert D.logical(hourly, "2026-01-02", "1h") == 2
    assert D.logical(hourly, "2026-01-01", "1h") == 0  # öncesinde mum yok: ilk mum
    fut = D.logical(hourly, "2026-01-05", "1h")
    assert fut > 3
    daily = ["2026-01-01", "2026-01-02", "2026-01-05"]
    assert D.logical(daily, day + 14 * 3600, "D") == 1


def test_flatten_dedupes_ids():
    it = {"id": "a", "sym": "X", "type": "hline", "pts": [{"t": "2026-01-01", "p": 1}]}
    assert len(D.flatten({"c1": [it], "c2": [dict(it)]})) == 1
