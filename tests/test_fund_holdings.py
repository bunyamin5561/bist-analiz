from datetime import date

from bist_analiz.data import fund_holdings as F

PRICES = {"AKBNK": 58.0, "ASELS": 340.0, "BIMAS": 370.0, "SAHOL": 90.0, "SOKM": 50.0, "THYAO": 330.0, "TUPRS": 330.0}

# Takasbank şablonu (tr sayı biçimi, ödünç verilenler ilk "GRUP TOPLAMI"ndan sonra)
TAKASBANK = """FNT-ÖRNEK HİSSE SENEDİ FON
I-FONU TANITICI BİLGİLER
D-)Toplam Değer/Net Varlık Değeri : 1.000.000,00
a-)Hisse Senedi : 94,21
III-FON PORTFÖY DEĞERİ TABLOSU
HİSSE SENETLERİ
Hisse Türk
SAHOL TL HACI TRASAHOL91Q5 2.000,00 87,980245 29/04/26 80100511 95,000000 190.000,00 50,00 19,00 19,00
ÖMER
SOKM TL ŞOK TRESOKM00022 4.000,00 64,411992 30/04/26 80100511 50,000000 200.000,00 50,00 20,00 20,00
SOKM TL ŞOK TRESOKM00022 -1.000,00 64,411992 30/04/26 80100511 50,000000 -50.000,00 -10,00 -5,00 -5,00
GRUP TOPLAMI 5.000,00 340.000,00 100,00 34,00 34,00
Ödünç Verilen
SAHOL TL HACI 06/05/26 6 TRASAHOL91Q5 700,00 98,000000 29/04/26 0,00 0,00 0,00 0,00
A) HİSSE SENETLERİ(ALIŞLAR)
THYAO TL THY TRATHYAO91M5 1.000,00 330,000000 10/04/26 330.000,00
"""

# en sayı biçimi, kod satır ortasında
OYAK = """E. TOPLAM DEĞER/NET VARLIK DEĞERİ : 30,207,752.87
A) HİSSE SENETLERİ
TRY AKBANK T.A.S. 0 AKBNK 0.00 0 4,000.00 78.26 17/07/2026 0.00 0.00 59.45 237,800.00 6.34% 0.78% 0.79
TRY ASELSAN ELEKTRONİK SANAYİ VE 0 ASELS 0.00 0 1,250.00 247.47 02/04/2026 0.00 0.00 330.50 413,125.00 11.01% 1.35% 1.37
GRUP TOPLAMI 5,250.00 650,925.00
"""

# fiyat sütunu yok: değer/nominal oranı bilinen fiyata yakın olan ikili
YAPIKREDI = """Ç. TOPLAM DEĞER/NET : 897,984,566.32
A) HİSSE SENETLERİ :
AKBNK TRAAKBNK91N6 Akbank 4,310,001.00 249,764,557.95 27.15
BIMAS TREBIMM00018 Bim 100,000.00 37,075,000.00 4.10
GRUP TOPLAMI
"""


def test_takasbank_template_nets_shorts_and_skips_lent_and_trades():
    p = F.parse_report_text(TAKASBANK, PRICES)
    assert p["nav"] == 1_000_000
    assert set(p["stocks"]) == {"SAHOL", "SOKM"}  # THYAO yalnız alış listesinde
    assert p["stocks"]["SOKM"] == {"lots": 3000.0, "value": 150_000.0, "weight": 0.15}
    assert p["stocks"]["SAHOL"]["lots"] == 2000


def test_english_number_format_and_code_mid_line():
    p = F.parse_report_text(OYAK, PRICES)
    assert p["nav"] == 30_207_752.87
    assert p["stocks"]["AKBNK"]["lots"] == 4000 and p["stocks"]["AKBNK"]["value"] == 237_800
    assert p["stocks"]["ASELS"]["value"] == 413_125


def test_template_without_price_column_uses_reference_price():
    p = F.parse_report_text(YAPIKREDI, PRICES)
    assert p["stocks"]["AKBNK"]["lots"] == 4_310_001
    assert p["stocks"]["BIMAS"]["value"] == 37_075_000
    assert abs(p["stocks"]["AKBNK"]["weight"] - 249_764_557.95 / 897_984_566.32) < 1e-9


def test_table_rows_win_when_text_rows_are_split():
    text = "E - FON TOPLAM DEĞERİ : 1.000.000,000\nA.PAY Isin Kodu\nASELS.E ASELSAN 1.000,0\n00 340,0000 340.000,0\n"
    rows = ["A.PAY Isin Kodu İhraçcı", "ASELS.E ASELSAN 1.000,000 329,902000 340,000000 340.000,00 50,00 34,00",
            "GRUP TOPLAMI 1.000,000 340.000,00"]
    p = F.parse_report_text(text, PRICES, rows)
    assert p["stocks"] == {"ASELS": {"lots": 1000.0, "value": 340_000.0, "weight": 0.34}}


def test_nav_ignored_when_smaller_than_holdings():
    p = F.parse_report_text("D-)Toplam Değer/Net Varlık Değeri : 10,00\n" + TAKASBANK.split("\n", 3)[3], PRICES)
    assert p["nav"] is None and p["stocks"]["SOKM"]["weight"] is None


def test_needed_keeps_latest_and_month_old_report_per_fund():
    def rep(i, fund, day, title="X HİSSE SENEDİ FONU"):
        return {"index": i, "fund": fund, "title": title, "published": f"{day:02d}.12.2026 10:00:00"}
    reps = [rep(1, "A", 1), rep(2, "A", 8), rep(3, "A", 15), rep(4, "A", 29), rep(5, "B", 5),
            rep(6, "C", 5, "C PARA PİYASASI FONU")]
    got = {r["index"] for r in F._needed(reps)}
    assert got == {4, 1, 5}  # A: en yeni + ≥25 gün önceki; B: tek rapor; C: hisse tutmayan fon türü


def test_asof_monthly_and_weekly():
    assert F._asof({"year": 2026, "donem": 11, "period": "AB"}) == "2026-11-30"
    assert F._asof({"year": 2026, "donem": 12, "period": "AB"}) == "2026-12-31"
    assert F._asof({"year": 2026, "donem": 48, "period": "HB"}, "Rapor dönemi: 30.11.2026-04.12.2026") == "2026-12-04"
    assert F._asof({"year": 2026, "donem": 48, "period": "HB"}) == date.fromisocalendar(2026, 48, 5).isoformat()


def test_holdings_aggregates_latest_and_change(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(F, "REPORTS", tmp_path)
    monkeypatch.setitem(F._INDEX, "mtime", None)

    def write(i, fund, asof, stocks, nav=1000.0):
        (tmp_path / f"{i}.json").write_text(json.dumps({"index": i, "fund": fund, "title": fund + " FON", "asof": asof,
                                                        "nav": nav, "stocks": stocks, "error": None}), encoding="utf-8")
    write(1, "A", "2026-10-31", {"ASELS": {"lots": 100, "value": 300, "weight": .3}, "THYAO": {"lots": 5, "value": 50, "weight": .05}})
    write(2, "A", "2026-11-30", {"ASELS": {"lots": 150, "value": 500, "weight": .5}})
    write(3, "B", "2026-11-30", {"ASELS": {"lots": 50, "value": 170, "weight": .17}})
    write(4, "OLD", "2026-08-31", {"ASELS": {"lots": 999, "value": 999, "weight": .9}})  # iki aydan eski: sayılmaz
    h = F.holdings("ASELS", shares_outstanding=10_000)
    assert h["funds"] == 2 and h["total_lots"] == 200 and h["float_pct"] == 0.02
    a = next(r for r in h["rows"] if r["fund"] == "A")
    assert a["prev_lots"] == 100 and a["lots"] == 150
    t = F.holdings("THYAO")
    assert t["funds"] == 0 and t["rows"][0]["lots"] == 0 and t["rows"][0]["prev_lots"] == 5  # A sattı
