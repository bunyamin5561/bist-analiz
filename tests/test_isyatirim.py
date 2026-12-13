"""İş Yatırım ayrıştırıcı ve senkron testleri (ağ kullanmaz, sahte yanıtlarla)."""
from bist_analiz.core.statements import ttm
from bist_analiz.data.db import Database
from bist_analiz.data.isyatirim import Company, parse_company_list, parse_statement
from bist_analiz.data.sync import sync, to_quarterly

PAGE = (
    '<table><tr><td><a href="/tr-tr/analiz/hisse/Sayfalar/sirket-karti.aspx?hisse=AAAAA">AAAAA</a></td>'
    '<td>Örnek &amp; Şirket</td><td>Dayanıklı Tüketim</td>'
    '<td class="text-right">60,30</td><td class="text-right">40.746,4</td><td class="text-right">1</td></tr>'
    '<tr><td><a href="/tr-tr/analiz/hisse/Sayfalar/sirket-karti.aspx?hisse=BBBBB">BBBBB</a></td>'
    '<td>Banka</td><td>Bankacılık</td>'
    '<td class="text-right">10,00</td><td class="text-right">1.000,0</td><td class="text-right">1</td></tr></table>'
    # Aynı kod başka tabloda tekrar ederse ilk satır kullanılmalı
    '<table><tr><td><a href="/tr-tr/analiz/hisse/Sayfalar/sirket-karti.aspx?hisse=AAAAA">AAAAA</a></td>'
    '<td>Yanlış</td><td>Yanlış</td><td class="text-right">1</td><td class="text-right">1</td></tr></table>'
)


def item(code, *values):
    d = {"itemCode": code, "itemDescTr": code}
    for i, v in enumerate(values, start=1):
        d[f"value{i}"] = None if v is None else str(v)
    return d


def statement_items(scale=1):
    # 4 dönem: Q1..Q4 kümülatif gelir; Q4 henüz açıklanmamış (None)
    return [
        item("3C", 100 * scale, 250 * scale, 400 * scale, None),
        item("3DF", 10 * scale, 25 * scale, 40 * scale, None),
        item("3Z", 5, 12, 20, None),
        item("4CAI", -3, -7, -10, None),
        item("1AA", 50, 60, 70, None),
        item("1AB", 5, 5, 5, None),
        item("1BL", 1000, 1100, 1200, None),
        item("2A", 200, 210, 220, None),
        item("2B", 100, 100, 100, None),
        item("2O", 700, 790, 880, None),
        item("2OA", 50, 50, 50, None),
    ]


def test_parse_company_list():
    cs = parse_company_list(PAGE)
    assert [c.ticker for c in cs] == ["AAAAA", "BBBBB"]
    a = cs[0]
    assert a.name == "Örnek & Şirket"
    assert a.sector == "Dayanıklı Tüketim"
    assert a.price == 60.30
    assert a.market_cap_mn == 40746.4


def test_parse_statement_maps_and_skips_unreleased():
    ps = parse_statement("AAAAA", [(2026, 3), (2026, 6), (2026, 9), (2026, 12)], statement_items())
    assert [p.period for p in ps] == ["2026Q1", "2026Q2", "2026Q3"]
    q3 = ps[2]
    assert q3.revenue == 400
    assert q3.cash == 75  # nakit + kısa vadeli finansal yatırım
    assert q3.capex == 10  # pozitife çevrildi
    assert q3.total_liabilities == 320
    assert q3.shares_outstanding == 50


def test_to_quarterly_decumulates_and_stops_at_gap():
    ps = parse_statement("AAAAA", [(2026, 3), (2026, 6), (2026, 9), (2026, 12)], statement_items())
    q = to_quarterly(ps)
    assert [p.revenue for p in q] == [100, 150, 150]
    assert to_quarterly([ps[0], ps[2]]) == [ps[0]]  # Q2 eksik: Q3 atlanır


class FakeClient:
    def __init__(self):
        self.calls = []

    def companies(self):
        return [Company("AAAAA", "Örnek", "Sanayi", 60.3, 100.0), Company("BBBBB", "Banka", "Bankacılık", 10.0, 50.0)]

    def statements(self, ticker, first_year, last_year):
        self.calls.append(ticker)
        if ticker == "BBBBB":
            return []
        out = []
        for y in range(first_year, last_year + 1):
            out += parse_statement(ticker, [(y, 3), (y, 6), (y, 9), (y, 12)],
                                   [item(i["itemCode"], *[i[f"value{k}"] for k in range(1, 4)], 550)
                                    if i["itemCode"] == "3C" else
                                    item(i["itemCode"], *[i[f"value{k}"] for k in range(1, 4)], i["value3"])
                                    for i in statement_items()])
        return out


def test_sync_end_to_end():
    db = Database(":memory:")
    client = FakeClient()
    seen = []
    stats = sync(db, years_back=1, client=client, progress=lambda i, n, t, s: seen.append(t))
    assert stats == {"ok": 1, "skipped": 1, "failed": 0}
    assert db.tickers() == ["AAAAA"]
    assert db.latest_price("AAAAA") == 60.3
    assert db.company("AAAAA")["sector"] == "Sanayi"
    assert db.company("AAAAA")["updated"]
    t = ttm(db.periods("AAAAA"))
    assert t.revenue == 550  # son 4 çeyrek = bir tam yıl
    assert seen == ["AAAAA", "BBBBB"]


def test_sync_only_selected_tickers():
    db = Database(":memory:")
    client = FakeClient()
    sync(db, tickers=["aaaaa"], years_back=0, client=client)
    assert client.calls == ["AAAAA"]


def test_parse_prices_sorts_and_converts_dates():
    from bist_analiz.data.isyatirim import parse_prices
    items = [
        {"HGDG_TARIH": "05-01-2026", "HGDG_KAPANIS": 11.0, "HGDG_MAX": 12, "HGDG_MIN": 10, "HGDG_HACIM": 100,
         "DOLAR_BAZLI_FIYAT": 0.3, "ENDEKS_BAZLI_FIYAT": 0.001},
        {"HGDG_TARIH": "02-01-2026", "HGDG_KAPANIS": 10.0},
        {"HGDG_TARIH": None, "HGDG_KAPANIS": 1.0},
    ]
    bars = parse_prices(items)
    assert [b.date for b in bars] == ["2026-01-02", "2026-01-05"]
    assert bars[0].high == 10.0 and bars[0].volume == 0
    assert bars[1].usd_close == 0.3


def test_price_history_roundtrip():
    from bist_analiz.data.isyatirim import PriceBar
    db = Database(":memory:")
    db.save_price_history("AAAAA", [PriceBar("2026-01-02", 10, 11, 9, 5, 0.3, 0.001),
                                    PriceBar("2026-01-05", 12, 12, 11, 6, 0.35, 0.0012)])
    assert [r["close"] for r in db.price_history("AAAAA")] == [10, 12]
    assert db.price_history("AAAAA", since="2026-01-03")[0]["date"] == "2026-01-05"
    assert db.last_price_date("AAAAA") == "2026-01-05"


def test_merge_periods_keeps_older_history():
    from bist_analiz.core.statements import FinancialPeriod
    db = Database(":memory:")
    db.replace_periods("X", [FinancialPeriod("X", f"{y}Q{q}", revenue=1) for y in (2019, 2020, 2024) for q in (1, 2, 3, 4)])
    db.merge_periods("X", [FinancialPeriod("X", f"2024Q{q}", revenue=5) for q in (1, 2, 3, 4)])
    got = {p.period: p.revenue for p in db.periods("X")}
    assert got["2019Q1"] == 1 and got["2020Q4"] == 1  # eski geçmiş silinmedi
    assert got["2024Q3"] == 5 and len(got) == 12


def test_sync_keeps_stored_data_on_truncated_response():
    from bist_analiz.core.statements import FinancialPeriod
    db = Database(":memory:")
    client = FakeClient()
    sync(db, years_back=1, client=client)
    before = [p.period for p in db.periods("AAAAA")]
    client.statements = lambda t, a, b: [FinancialPeriod(t, before[0], revenue=1)]  # yarım yanıt: tek çeyrek
    stats = sync(db, years_back=1, client=client)
    assert stats["failed"] == 1
    assert [p.period for p in db.periods("AAAAA")] == before
