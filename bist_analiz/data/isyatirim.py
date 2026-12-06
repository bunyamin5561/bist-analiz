"""İş Yatırım web sitesinden şirket listesi, fiyat ve mali tablo çekme.

Resmi bir API değildir: site yapısı değişirse bozulabilir. Kişisel analiz içindir;
çekilen veriyi yeniden dağıtmayın. İstekler arasında bekleme yapılır.

Mali tablo rakamları TL'dir ve yıl içi kümülatiftir (Q2 = 6 aylık).
Bankalar ve sigortalar sanayi formatında (XI_29) veri döndürmez; atlanırlar.
"""
from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass

import requests

from ..core.statements import FinancialPeriod

BASE = "https://www.isyatirim.com.tr"
STATEMENT_URL = BASE + "/_layouts/15/IsYatirim.Website/Common/Data.aspx/MaliTablo"
COMPANY_LIST_URL = BASE + "/tr-tr/analiz/hisse/Sayfalar/Temel-Degerler-Ve-Oranlar.aspx"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Kalem kodu -> FinancialPeriod alanı. Birden fazla kod verilirse toplanır.
ITEM_MAP: dict[str, tuple[str, ...]] = {
    "revenue": ("3C",),
    "gross_profit": ("3D",),
    "ebit": ("3DF",),
    "depreciation": ("4B",),
    "net_income": ("3Z",),
    # Kısa vadeli finansal yatırımlar nakde dahil edilir (net borç hesabı için)
    "cash": ("1AA", "1AB"),
    "receivables": ("1AC",),
    "inventory": ("1AF",),
    "current_assets": ("1A",),
    "total_assets": ("1BL",),
    "current_liabilities": ("2A",),
    "short_term_debt": ("2AA",),
    "long_term_debt": ("2BA",),
    "total_liabilities": ("2A", "2B"),
    "equity": ("2O",),
    "operating_cash_flow": ("4C",),
    "capex": ("4CAI",),  # negatif gelir, pozitife çevrilir
    "shares_outstanding": ("2OA",),  # ödenmiş sermaye; nominal 1 TL = 1 hisse
    "other_operating_net": ("3DD", "3DE"),
    "investment_income_net": ("3HA", "3HAA"),
    "finance_income": ("3HB",),
    "finance_expense": ("3HC",),  # negatif gelir, pozitife çevrilir
    "export_sales": ("4BD",),
    "dividends_paid": ("4CBB",),  # negatif nakit çıkışı, pozitife çevrilir
    "capital_increase": ("4CBC",),
    "fx_position": ("4BEB",),
}


@dataclass(frozen=True)
class Company:
    ticker: str
    name: str
    sector: str
    price: float | None
    market_cap_mn: float | None  # milyon TL


def _tr_number(s: str) -> float | None:
    s = s.strip().replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


_ROW_RE = re.compile(
    r'<tr><td><a href="[^"]*sirket-karti\.aspx\?hisse=([A-Z0-9]+)">[^<]*</a></td>'
    r"<td>([^<]*)</td><td>([^<]*)</td>"
    r'<td class="text-right">([^<]*)</td><td class="text-right">([^<]*)</td>'
)


def parse_company_list(page: str) -> list[Company]:
    """Temel Değerler sayfasındaki ilk tablodan şirketleri çıkarır (kod başına ilk satır)."""
    seen: dict[str, Company] = {}
    for code, name, sector, price, mcap in _ROW_RE.findall(page):
        if code not in seen:
            seen[code] = Company(
                ticker=code,
                name=html.unescape(name).strip(),
                sector=html.unescape(sector).strip(),
                price=_tr_number(price),
                market_cap_mn=_tr_number(mcap),
            )
    return sorted(seen.values(), key=lambda c: c.ticker)


def parse_statement(ticker: str, periods: list[tuple[int, int]], items: list[dict]) -> list[FinancialPeriod]:
    """MaliTablo yanıtını FinancialPeriod listesine çevirir (kümülatif hâliyle).

    `periods`: istekteki (yıl, ay) sırası; value1..value4 bu sıraya karşılık gelir.
    Değeri hiç olmayan (henüz açıklanmamış) dönemler atlanır.
    """
    by_code = {it["itemCode"]: it for it in items}
    result: list[FinancialPeriod] = []
    for idx, (year, month) in enumerate(periods, start=1):
        key = f"value{idx}"
        if not any(it.get(key) not in (None, "") for it in items):
            continue

        def val(code: str) -> float:
            raw = by_code.get(code, {}).get(key)
            return float(raw) if raw not in (None, "") else 0.0

        values = {field: sum(val(c) for c in codes) for field, codes in ITEM_MAP.items()}
        for k in ("capex", "finance_expense", "dividends_paid"):
            values[k] = abs(values[k])
        if values["total_assets"] == 0:
            continue
        result.append(FinancialPeriod(ticker=ticker, period=f"{year}Q{month // 3}", **values))
    return result


PRICE_URL = BASE + "/_layouts/15/Isyatirim.Website/Common/Data.aspx/HisseTekil"


@dataclass(frozen=True)
class PriceBar:
    date: str  # ISO: 2026-12-04
    close: float  # bölünme/temettü düzeltilmiş kapanış (TL)
    high: float
    low: float
    volume: float  # TL hacim
    usd_close: float | None
    index_rel: float | None  # BIST 100'e göre göreli fiyat
    index_value: float | None = None  # BIST 100 kapanış değeri


def parse_prices(items: list[dict]) -> list[PriceBar]:
    out = []
    for it in items:
        d = it.get("HGDG_TARIH")
        c = it.get("HGDG_KAPANIS")
        if not d or c is None:
            continue
        dd, mm, yy = d.split("-")
        out.append(PriceBar(
            date=f"{yy}-{mm}-{dd}", close=float(c),
            high=float(it.get("HGDG_MAX") or c), low=float(it.get("HGDG_MIN") or c),
            volume=float(it.get("HGDG_HACIM") or 0),
            usd_close=it.get("DOLAR_BAZLI_FIYAT"), index_rel=it.get("ENDEKS_BAZLI_FIYAT"),
            index_value=it.get("END_DEGER"),
        ))
    return sorted(out, key=lambda b: b.date)


class IsYatirimClient:
    def __init__(self, delay: float = 0.6, timeout: float = 30):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.delay = delay
        self.timeout = timeout
        self._last = 0.0

    def _get(self, url: str, params: dict | None = None) -> requests.Response:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                resp.raise_for_status()
                self._last = time.monotonic()
                return resp
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
        raise RuntimeError("ulaşılamaz")

    def companies(self) -> list[Company]:
        return parse_company_list(self._get(COMPANY_LIST_URL).text)

    def prices(self, ticker: str, start, end) -> list[PriceBar]:
        """Günlük fiyat geçmişi; start/end `date` nesneleri."""
        params = {"hisse": ticker, "startdate": f"{start:%d-%m-%Y}", "enddate": f"{end:%d-%m-%Y}"}
        return parse_prices(self._get(PRICE_URL, params).json().get("value") or [])

    def statements(self, ticker: str, first_year: int, last_year: int) -> list[FinancialPeriod]:
        """first_year Q1'den last_year Q4'e kadar kümülatif dönemleri çeker."""
        quarters = [(y, m) for y in range(first_year, last_year + 1) for m in (3, 6, 9, 12)]
        out: list[FinancialPeriod] = []
        for i in range(0, len(quarters), 4):
            chunk = quarters[i:i + 4]
            params = {"companyCode": ticker, "exchange": "TRY", "financialGroup": "XI_29"}
            for n, (y, m) in enumerate(chunk, start=1):
                params[f"year{n}"] = y
                params[f"period{n}"] = m
            data = self._get(STATEMENT_URL, params).json()
            items = data.get("value") or []
            if not items:
                return []  # banka/sigorta ya da veri yok
            out.extend(parse_statement(ticker, chunk, items))
        return out
