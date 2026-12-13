"""Temettü hesapları (portfoytakip Android uygulamasındaki DividendForecast / FutureDividend ile aynı kurallar).

- Bugünkü sermayeye düzeltme: geçmiş hisse başı tutar × (dağıtım günündeki sermaye / bugünkü sermaye); bedelsizden
  sonra hisse başı tutar küçülür, böylece bugünkü fiyata göre verim doğru çıkar.
- Gelecek yıl (tekrar varsayımı): açıklanmış ve ödenmemiş temettü varsa yalnız o; yoksa son temettü yılı (bu yıl ya da
  geçen yıl) aynen tekrarlanır; son ödeme iki yıldan eskiyse temettü beklenmez.
- Future (kâra dayalı model): her ödeme yılı Y için (Y'de ödenen toplam ↔ Y-1 mali yılı) temettü/satış, /brüt kâr,
  /net kâr oranları; yeni yıllar ağır (1/yaş) ortalama × son 4 çeyrek → üç tahmin, geometrik ortalaması. Yalnız
  TMS 29 dönemi (mali yıl ≥ 2022). Satış/brüt tahmini ≤ 2 × net tahmini. Geçen yıl ödeme yoksa 0. Son 4 çeyrek
  zararda ama yıl kârdaysa: ort. dağıtım oranı × yıllıklaştırılmış yıl içi net kâr. Açıklanmış temettü varsa o esas.
- Tutar (2026-12 backtest ile revize): kâr modeli yalnız "ödeyecek mi" kararını verir; ödeyecekse tutar = geçen yıl ödenen
  toplam × büyüme. Büyüme = son 4 çeyrek / önceki mali yıl, satış ve brüt kârın geometrik ortalaması, [0,5; 2] aralığında.
  Backtest: 210 hisse, 551 vaka (T=2024-2026, T-1 yılının 1 Aralık'ında bilinenle), hata |ln((tahmin+e)/(gerçek+e))|,
  e = en büyük geçmiş ödemenin %5'i. Ort. hata %182 → %175, medyan %48 → %36, ±%25 isabet %42 → %43. İkisi de ödediği
  280 vakada tutar: medyan sapma %59 → %45, ±%50 içinde %44 → %54. Ödeyip ödemeyeceği %78 doğru (429/551).
  "Geçen yılın tekrarı": %228 / %74 / %33. Denenip alınmayanlar: yalnız net kâr × ort. dağıtım oranı (%215), geçen
  yılın oranı × net (%214), tekrar × net kâr büyümesi (%217), tekrar × 1,3 (%229), model ile tekrarın geo. ort. (%221).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

FIRST_FY = 2022
MAX_YEAR_PAYOUT = 2.0  # bir yılın temettü/net kâr oranı bunu aşarsa (net kâr ~0) o yılın net oranı kullanılmaz
MAX_SG_TO_NET = 2.0    # satış / brüt kâr tahmini en fazla net kâr tahmininin bu katı
GROWTH_MIN, GROWTH_MAX = 0.5, 2.0  # tutar: geçen yıl ödenen × büyüme bu aralıkta


@dataclass
class Dividend:
    date: str              # dd.mm.yyyy
    order: int             # yyyymmdd (0: tarih belli değil)
    yield_pct: float | None
    gross: float | None    # hisse başı brüt TL (dağıtım günündeki sermayeye göre)
    gross_rate: float | None
    net_rate: float | None
    total: float | None    # toplam dağıtılan TL
    payout: float | None   # dağıtım oranı %
    planned: bool

    @property
    def net(self) -> float | None:
        if self.gross is None or not self.gross_rate or self.net_rate is None:
            return None
        return self.gross * self.net_rate / self.gross_rate


@dataclass
class CapitalEvent:
    order: int
    type: str
    bonus_pct: float
    rights_pct: float
    cash_pct: float
    cap_before: float | None
    cap_after: float | None


@dataclass
class Capital:
    events: list[CapitalEvent] = field(default_factory=list)

    @property
    def current(self) -> float | None:
        return max(self.events, key=lambda e: e.order).cap_after if self.events else None

    def at(self, order: int) -> float | None:
        """Temettünün dağıtıldığı gündeki sermaye (aynı gün bedelsiz varsa bölünme öncesi)."""
        same = [e.cap_before for e in self.events if e.order == order and e.cap_before]
        if same:
            return same[0]
        before = [e for e in self.events if e.order < order and e.cap_after]
        if before:
            return max(before, key=lambda e: e.order).cap_after
        first = min(self.events, key=lambda e: e.order) if self.events else None
        return first.cap_before if first else None


def today_adjusted(ps: float | None, d: Dividend, cap: Capital | None) -> float | None:
    """Hisse başı tutarın bugünkü sermayeye göre karşılığı."""
    if ps is None:
        return None
    now = cap.current if cap else None
    if d.planned or not now or not d.order:
        return ps
    then = cap.at(d.order)
    return ps * then / now if then else ps


def next_year(divs: list[Dividend], cap: Capital | None, today: int) -> dict:
    """Gelecek yıl hisse başı temettü (tekrar varsayımı)."""
    upcoming = [d for d in divs if (d.order == 0 or d.order >= today) if d.planned] + \
               [d for d in divs if not d.planned and d.order > today]
    done = [d for d in divs if not d.planned and 0 < d.order <= today]
    this_year = today // 10000
    last_year = max((d.order // 10000 for d in done), default=None)
    base_year = last_year if last_year is not None and last_year >= this_year - 1 else None
    base = [d for d in done if d.order // 10000 == base_year] if base_year else []
    up_g = sum(d.gross or 0 for d in upcoming)
    up_n = sum((d.net if d.net is not None else d.gross) or 0 for d in upcoming)
    b_g = sum(today_adjusted(d.gross, d, cap) or 0 for d in base)
    b_n = sum(today_adjusted(d.net if d.net is not None else d.gross, d, cap) or 0 for d in base)
    source = "announced" if up_g > 0 else "last_year" if b_g > 0 else "none"
    return {
        "source": source, "base_year": base_year,
        "gross": up_g if source == "announced" else b_g if source == "last_year" else 0.0,
        "net": up_n if source == "announced" else b_n if source == "last_year" else 0.0,
        "upcoming": [{"date": d.date, "gross": d.gross} for d in upcoming],
    }


def last_year_summary(divs: list[Dividend], cap: Capital | None) -> dict | None:
    """Son temettü yılının (takvim yılı) tamamlanan taksitleri, bugünkü sermayeye göre."""
    done = [d for d in divs if not d.planned and d.order > 0]
    if not done:
        return None
    y = max(d.order // 10000 for d in done)
    ds = [d for d in done if d.order // 10000 == y]
    now = cap.current if cap else None
    return {
        "year": y, "count": len(ds), "dates": [d.date for d in ds],
        "gross": sum(today_adjusted(d.gross, d, cap) or 0 for d in ds),
        "net": sum(today_adjusted(d.net if d.net is not None else d.gross, d, cap) or 0 for d in ds),
        "adjusted": any(now and (c := cap.at(d.order)) and abs(c - now) > 1 for d in ds),
    }


@dataclass
class Fin:
    sales: float | None
    gross: float | None
    net: float | None


def _geo(xs: list[float]) -> float:
    pos = [x for x in xs if x > 0]
    return math.exp(sum(math.log(x) for x in pos) / len(pos)) if pos else 0.0


def paid_by_year(divs: list[Dividend], today: int) -> dict[int, float]:
    out: dict[int, float] = {}
    for d in divs:
        if not d.planned and 0 < d.order <= today and d.total:
            out[d.order // 10000] = out.get(d.order // 10000, 0.0) + d.total
    return out


def future(paid: dict[int, float], annual: dict[int, Fin], base: Fin, base_label: str, today: int,
           announced_total: float | None, ytd_net: float | None = None, ytd_months: int = 12) -> dict:
    """Kâra dayalı gelecek yıl toplam temettü tahmini (TL)."""
    this_year, month = today // 10000, (today // 100) % 100
    last_pay = this_year if month >= 10 else this_year - 1  # bu yılın ödemeleri Ekim'den itibaren tamam sayılır
    target = last_pay + 1
    rows = []
    for k in range(FIRST_FY + 1, last_pay + 1):
        p = paid.get(k) or 0
        fy = annual.get(k - 1)
        if p <= 0 or fy is None:
            continue
        r = lambda v: p / v if v and v > 0 else None  # noqa: E731
        to_net = r(fy.net)
        if to_net is not None and to_net > MAX_YEAR_PAYOUT:
            to_net = None
        row = {"year": k, "paid": p, "fy": fy.__dict__, "to_sales": r(fy.sales), "to_gross": r(fy.gross), "to_net": to_net,
               "weight": 1.0 / (target - k)}
        if row["to_sales"] is not None or row["to_gross"] is not None or to_net is not None:
            rows.append(row)

    def wavg(key):
        s = w = 0.0
        for x in rows:
            if x[key] is not None:
                s += x[key] * x["weight"]
                w += x["weight"]
        return s / w if w else None

    a_s, a_g, a_n = wavg("to_sales"), wavg("to_gross"), wavg("to_net")
    est = lambda a, b: a * max(b, 0.0) if a is not None and b is not None else None  # noqa: E731
    e_n = est(a_n, base.net)
    cap = e_n * MAX_SG_TO_NET if e_n and e_n > 0 else None
    capped = lambda v: min(v, cap) if v is not None and cap is not None else v  # noqa: E731
    e_s, e_g = capped(est(a_s, base.sales)), capped(est(a_g, base.gross))
    ests = [x for x in (e_s, e_g, e_n) if x is not None]
    last_paid = paid.get(last_pay, 0.0)
    note, e_n_shown = None, e_n
    if not rows:
        note, model = f"{FIRST_FY} sonrası mali yıllardan temettü ödemesi yok → tahmin yapılamadı", 0.0
    elif last_paid <= 0:
        note, model = f"{last_pay} yılında temettü ödenmedi → temettü beklenmiyor", 0.0
    elif base.net is not None and base.net <= 0:
        e_ny = a_n * ytd_net * 12.0 / min(max(ytd_months, 1), 12) if ytd_net and ytd_net > 0 and a_n is not None else None
        sg = [x for x in (e_s, e_g) if x and x > 0]
        if e_ny is not None:
            e_n_shown, model = e_ny, e_ny
            note = "Son 4 çeyrek zararda ama bu yıl kârda → tahmin: ort. dağıtım oranı × bu yılın yıllıklaştırılmış net kârı"
        elif ytd_net and ytd_net > 0 and sg:
            note, model = "Son 4 çeyrek zararda ama bu yıl kârda; dağıtım oranı yok → satış ve brüt kâr tahmini", _geo(sg)
        else:
            note, model = "Son 4 çeyrekte ve bu yıl net kâr yok (zarar) → temettü beklenmiyor", 0.0
    elif not ests:
        note, model = "Güncel mali veri yok", 0.0
    else:
        model = _geo(ests)
    # Tutar: kâr modeli ödeme bekliyorsa geçen yılın toplamı × satış/brüt kâr büyümesi (bkz. modül açıklaması)
    fy = annual.get(last_pay - 1)
    gs = [b / a for a, b in ((getattr(fy, k, None), getattr(base, k)) for k in ("sales", "gross"))
          if a and a > 0 and b and b > 0]
    growth = math.exp(sum(map(math.log, gs)) / len(gs)) if gs else 1.0
    growth = min(max(growth, GROWTH_MIN), GROWTH_MAX)
    estimate = last_paid * growth if model > 0 and last_paid > 0 else model
    ann = announced_total if announced_total and announced_total > 0 else None
    return {
        "growth": growth if model > 0 and last_paid > 0 else None, "estimate": estimate,
        "target_year": target, "rows": rows, "base": base.__dict__, "base_label": base_label,
        "avg_to_sales": a_s, "avg_to_gross": a_g, "avg_to_net": a_n, "est_sales": e_s, "est_gross": e_g, "est_net": e_n_shown,
        "model_total": model, "announced_total": ann, "final_total": ann if ann is not None else estimate,
        "note": note, "last_paid": last_paid, "last_pay_year": last_pay,
        "implied_payout": estimate / base.net if base.net and base.net > 0 else None,
    }
