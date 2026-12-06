"""BIST temel analiz – 100 puanlık hisse değerlendirmesi (kullanıcının tanımladığı alt kriterler: A1–A5, B1–B4, C1–C5, D1–D4, E1–E3, F1–F4 = 25).

Yalnızca İş Yatırım mali tablolarından HESAPLANABİLEN kriterler puanlanır. Nitel kriterler (KAP şeffaflığı,
ilişkili taraf işlemleri, denetim görüşü, büyüme planlarının sürdürülebilirliği) bu veride yoktur: puanları
uydurulmaz, "veri yok" olarak işaretlenir. Nihai puan = alınan / değerlendirilebilen azami × 100;
ham puan ve değerlendirilemeyen puan ayrıca gösterilir.

Dönemler: son 4 çeyrek (TTM), önceki 4 çeyrek (önceki TTM), varsa bir önceki 4 çeyrek. "Son 3 yıl" bu üç
TTM penceresiyle yaklaşık temsil edilir. Büyüme: TMS 29 raporlarında önceki yıl rakamları güncel satın alma
gücüne taşındığından son TTM / önceki TTM oranı yaklaşık REEL büyümedir (veride 2026 medyan şirket büyümesi ~%0,
2025'te ~%25 — ikincisi nominal). Bu yüzden ek bir enflasyon/kur düzeltmesi yapılmaz.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from .statements import FinancialPeriod, ttm

GROUPS = (("A", "Değerleme", 25), ("B", "Kârlılık ve şirket kalitesi", 20), ("C", "Finansal sağlamlık", 20),
          ("D", "Büyüme potansiyeli", 15), ("E", "Nakit akışı kalitesi", 10), ("F", "Kurumsal yönetim ve riskler", 10))
GRADES = ((90, "Çok güçlü"), (80, "Güçlü"), (70, "İyi"), (60, "Orta"), (50, "Zayıf"), (40, "Çok zayıf"), (0, "Riskli"))
SPECIAL_SECTORS = {
    "holding": "Holding: net aktif değer iskontosu ve iştirak değerleri bu veride yok; konsolide çarpanlar yanıltıcı olabilir.",
    "gayrimenkul": "GYO: net aktif değer iskontosu, kira geliri ve doluluk bu veride yok; FAVÖK temelli oranlar yanıltıcı olabilir.",
    "sigorta": "Sigorta: teknik kârlılık ve bileşik oran bu veride yok.",
    "faktoring": "Finansal kiralama/faktoring: kredi kalitesi ve fonlama ölçüleri bu veride yok.",
    "leasing": "Finansal kiralama/faktoring: kredi kalitesi ve fonlama ölçüleri bu veride yok.",
}


def _div(a, b):
    return None if b in (0, None) or a is None else a / b


def _pct(v, d=1):
    return "—" if v is None else f"%{v * 100:.{d}f}".replace(".", ",")


def _x(v, d=1):
    return "—" if v is None else f"{v:.{d}f}".replace(".", ",")


def grade(score100: float | None) -> str:
    if score100 is None:
        return "—"
    return next(g for lim, g in GRADES if score100 >= lim)


@dataclass
class Windows:
    cur: FinancialPeriod
    prev: FinancialPeriod | None
    prev2: FinancialPeriod | None
    quarters: list[FinancialPeriod]


def windows(periods: list[FinancialPeriod]) -> Windows | None:
    q = sorted(periods, key=lambda p: p.period)
    if len(q) < 4:
        return None
    return Windows(ttm(q), ttm(q[:-4]) if len(q) >= 8 else None, ttm(q[:-8]) if len(q) >= 12 else None, q)


def base_metrics(w: Windows, price: float) -> dict:
    """Sektör medyanı için gereken çarpanlar (her şirket için önce bunlar hesaplanır)."""
    c = w.cur
    mcap = price * c.shares_outstanding
    ev = mcap + c.net_debt
    return {
        "mcap": mcap, "ev": ev,
        "fk": _div(mcap, c.net_income) if c.net_income > 0 else None,
        "fd_favok": _div(ev, c.ebitda) if c.ebitda > 0 else None,
        "fd_satis": _div(ev, c.revenue) if c.revenue > 0 else None,
        "pd_dd": _div(mcap, c.equity) if c.equity > 0 else None,
        "favok_marji": _div(c.ebitda, c.revenue) if c.revenue > 0 else None,
    }


def sector_medians(rows: list[dict]) -> dict[str, dict[str, float]]:
    """rows: [{'sector':…, metrikler…}] → sektör → metrik → medyan (en az 3 şirket)."""
    out: dict[str, dict[str, float]] = {}
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r.get("sector") or "", []).append(r)
    for s, rs in by.items():
        out[s] = {}
        for k in ("fk", "fd_favok", "fd_satis", "pd_dd", "favok_marji"):
            v = [r[k] for r in rs if r.get(k) is not None and r[k] > 0]
            if len(v) >= 3:
                out[s][k] = median(v)
    return out


def score_company(periods: list[FinancialPeriod], price: float, sector: str, med: dict[str, float]) -> dict | None:
    w = windows(periods)
    if w is None or not price:
        return None
    c, p, p2, q = w.cur, w.prev, w.prev2, w.quarters
    m = base_metrics(w, price)
    crit: list[dict] = []

    def add(code, name, mx, score, detail):
        crit.append({"code": code, "name": name, "max": mx,
                     "score": None if score is None else max(0, min(mx, score)), "detail": detail})

    roe = _div(c.net_income, (c.equity + p.equity) / 2 if p else c.equity) if c.equity > 0 else None
    roe_prev = _div(p.net_income, (p.equity + p2.equity) / 2 if p2 else p.equity) if p and p.equity > 0 else None
    # kâr kalitesi: esas faaliyet kârından "diğer faaliyet" kalemleri çıkarılmış, %25 vergi sonrası çekirdek kâr / net kâr
    core = (c.ebit - c.other_operating_net) * 0.75
    q_ratio = _div(core, c.net_income) if c.net_income > 0 else None

    # ---------------- A. Değerleme
    fk = m["fk"]
    if fk is None:
        add("A1", "F/K", 5, 0, "Son 12 ay net kâr negatif/sıfır: F/K anlamsız.")
    else:
        s = 5 if fk <= 5 else 4 if fk <= 8 else 3 if fk <= 12 else 2 if fk <= 18 else 1 if fk <= 25 else 0
        note = ""
        if q_ratio is not None and q_ratio < 0.4 and s > 2:
            s, note = 2, " Kârın çoğu esas faaliyet dışı: düşük F/K yanıltıcı, puan 2 ile sınırlandı."
        add("A1", "F/K", 5, s, f"F/K {_x(fk)} (sektör medyanı {_x(med.get('fk'))}).{note}")
    fdf = m["fd_favok"]
    if fdf is None:
        add("A2", "FD/FAVÖK", 7, 0, "FAVÖK negatif/sıfır: oran anlamsız.")
    else:
        s = 7 if fdf <= 3 else 6 if fdf <= 5 else 4 if fdf <= 8 else 2 if fdf <= 10 else 1 if fdf <= 12 else 0
        add("A2", "FD/FAVÖK", 7, s, f"FD/FAVÖK {_x(fdf)} (sektör medyanı {_x(med.get('fd_favok'))}).")
    pddd = m["pd_dd"]
    if pddd is None or roe is None:
        add("A3", "PD/DD – ROE ilişkisi", 6, 0, "Özkaynak negatif: oran anlamsız.")
    else:
        if roe >= 0.25: s = 6 if pddd <= 2 else 5 if pddd <= 4 else 3 if pddd <= 6 else 2
        elif roe >= 0.15: s = 5 if pddd <= 1.5 else 4 if pddd <= 3 else 2 if pddd <= 5 else 1
        elif roe >= 0.05: s = 3 if pddd <= 1 else 2 if pddd <= 2 else 0
        else: s = 1 if pddd <= 0.7 else 0
        add("A3", "PD/DD – ROE ilişkisi", 6, s, f"PD/DD {_x(pddd, 2)}, ROE {_pct(roe)}."
            + (" Düşük PD/DD + düşük ROE: ucuzluk yanıltıcı olabilir." if roe < 0.1 and pddd < 1 else ""))
    fcfy = _div(c.free_cash_flow, m["mcap"])
    if fcfy is None:
        add("A4", "Serbest nakit akışı verimi", 4, None, "Piyasa değeri hesaplanamadı.")
    else:
        s = 4 if fcfy >= 0.10 else 3 if fcfy >= 0.06 else 2 if fcfy >= 0.03 else 1 if fcfy > 0 else 0
        neg = [x for x in (p, p2) if x and x.free_cash_flow < 0]
        if neg and s > 0:
            s -= 1
        add("A4", "Serbest nakit akışı verimi", 4, s, f"FCF verimi {_pct(fcfy)} (FCF {_x(c.free_cash_flow / 1e9)} mr TL)."
            + (f" Önceki {len(neg)} yıllık pencerede FCF negatif (−1)." if neg else ""))
    fds, mfds = m["fd_satis"], med.get("fd_satis")
    if fds is None:
        add("A5", "FD/Satışlar", 3, 0, "Satış yok/negatif.")
    elif mfds is None:
        add("A5", "FD/Satışlar", 3, None, f"FD/Satış {_x(fds, 2)}; sektörde karşılaştırma için yeterli şirket yok.")
    else:
        r = fds / mfds
        add("A5", "FD/Satışlar", 3, 3 if r <= 0.5 else 2 if r <= 0.8 else 1 if r <= 1.2 else 0,
            f"FD/Satış {_x(fds, 2)}, sektör medyanı {_x(mfds, 2)} (oran {_x(r, 2)}).")

    # ---------------- B. Kârlılık
    if roe is None:
        add("B1", "Özkaynak kârlılığı (ROE)", 7, 0, "Özkaynak negatif.")
    else:
        s = 7 if roe > 0.30 else 6 if roe >= 0.25 else 5 if roe >= 0.20 else 4 if roe >= 0.15 else 3 if roe >= 0.10 else 1 if roe >= 0.05 else 0
        note = ""
        if roe_prev is not None and roe > 0.1 and roe_prev < roe / 2 and s > 0:
            s, note = s - 1, f" Önceki yıl ROE {_pct(roe_prev)}: artışın sürdürülebilirliği belirsiz (−1)."
        add("B1", "Özkaynak kârlılığı (ROE)", 7, s, f"ROE {_pct(roe)} (önceki yıl {_pct(roe_prev)}).{note}")
    fm, mfm = m["favok_marji"], med.get("favok_marji")
    if fm is None:
        add("B2", "Faaliyet ve FAVÖK marjları", 5, 0, "Satış yok.")
    else:
        lvl = 1 if mfm is None else (3 if fm >= 1.5 * mfm else 2 if fm >= mfm else 1 if fm >= 0.6 * mfm else 0)
        fm_p = _div(p.ebitda, p.revenue) if p and p.revenue > 0 else None
        tr = 1 if fm_p is None else (2 if fm >= fm_p else 1 if fm >= fm_p - 0.02 else 0)
        add("B2", "Faaliyet ve FAVÖK marjları", 5, lvl + tr,
            f"FAVÖK marjı {_pct(fm)} (önceki yıl {_pct(fm_p)}, sektör medyanı {_pct(mfm)}); brüt marj "
            f"{_pct(_div(c.gross_profit, c.revenue))}, net marj {_pct(_div(c.net_income, c.revenue))}.")
    if c.net_income <= 0:
        add("B3", "Net kârın kalitesi", 5, 0, "Net kâr negatif/sıfır.")
    elif not any(x.finance_expense or x.finance_income or x.investment_income_net or x.other_operating_net for x in q):
        add("B3", "Net kârın kalitesi", 5, None, "Kâr kırılımı kalemleri henüz çekilmemiş (verileri güncelleyin).")
    else:
        s = 5 if q_ratio >= 0.8 else 4 if q_ratio >= 0.6 else 3 if q_ratio >= 0.4 else 1 if q_ratio >= 0.2 else 0
        fin = c.finance_income - c.finance_expense
        add("B3", "Net kârın kalitesi", 5, s,
            f"Çekirdek faaliyet kârı (diğer faaliyet kalemleri hariç, vergi sonrası) / net kâr: {_pct(q_ratio, 0)}. "
            f"Yatırım faaliyeti geliri {_pct(_div(c.investment_income_net, c.net_income), 0)}, net finansman "
            f"{_pct(_div(fin, c.net_income), 0)}, parasal kazanç {_pct(_div(c.monetary_gain_loss, c.net_income), 0)} (net kâra oranla).")
    last8 = q[-8:]
    pos = sum(x.net_income > 0 for x in last8)
    add("B4", "Kârlılık istikrarı", 3, 3 if pos == len(last8) == 8 else 2 if pos >= 7 else 1 if pos >= 5 else 0,
        f"Net kâr pozitif çeyrek: {pos}/{len(last8)}.")

    # ---------------- C. Finansal sağlamlık
    if c.net_debt <= 0:
        add("C1", "Net borç/FAVÖK", 7, 7, f"Net nakit ({_x(-c.net_debt / 1e9)} mr TL).")
    elif c.ebitda <= 0:
        add("C1", "Net borç/FAVÖK", 7, 0, "FAVÖK negatif, net borç var: oran anlamsız, finansal risk yüksek.")
    else:
        nd = c.net_debt / c.ebitda
        s = 7 if nd <= 1 else 6 if nd <= 2 else 4 if nd <= 3 else 2 if nd <= 4 else 1 if nd <= 5 else 0
        nd_p = _div(p.net_debt, p.ebitda) if p and p.ebitda > 0 else None
        add("C1", "Net borç/FAVÖK", 7, s, f"Net borç/FAVÖK {_x(nd)} (önceki yıl {_x(nd_p)}).")
    cr, at = _div(c.current_assets, c.current_liabilities), _div(c.current_assets - c.inventory, c.current_liabilities)
    if cr is None:
        add("C2", "Cari oran ve likidite", 4, None, "Kısa vadeli yükümlülük verisi yok.")
    else:
        s = 4 if cr >= 2 and (at or 0) >= 1 else 3 if cr >= 1.5 else 2 if cr >= 1.2 else 1 if cr >= 1 else 0
        add("C2", "Cari oran ve likidite", 4, s, f"Cari oran {_x(cr, 2)}, asit-test {_x(at, 2)}, nakit/KVY {_x(_div(c.cash, c.current_liabilities), 2)}.")
    has_new = any(x.finance_expense or x.finance_income or x.investment_income_net or x.other_operating_net for x in q)
    if not has_new:
        add("C3", "Faiz karşılama", 4, None, "Finansman gideri kalemi henüz çekilmemiş (verileri güncelleyin).")
    elif c.finance_expense <= 0:
        add("C3", "Faiz karşılama", 4, 4 if c.ebit > 0 else 0, "Son 12 ayda finansman gideri yok.")
    else:
        ic = c.ebit / c.finance_expense
        s = 4 if ic >= 5 else 3 if ic >= 3 else 2 if ic >= 2 else 1 if ic >= 1 else 0
        add("C3", "Faiz karşılama", 4, s, f"Esas faaliyet kârı / finansman giderleri {_x(ic)} (finansman giderleri kur farkı zararlarını da içerebilir).")
    if c.fx_position == 0:
        add("C4", "Borç vadesi ve döviz pozisyonu", 3, None, "Net yabancı para pozisyonu raporlanmamış.")
    else:
        r = _div(c.fx_position, c.equity) if c.equity > 0 else -9
        ex = _div(c.export_sales, c.revenue) or 0
        s = 3 if r >= -0.1 else 2 if r >= -0.3 else 1 if r >= -0.6 else 0
        if ex >= 0.5 and s < 3:
            s += 1
        st = _div(c.short_term_debt, c.total_debt)
        if st is not None and st > 0.7 and c.net_debt > 0:
            s -= 1
        add("C4", "Borç vadesi ve döviz pozisyonu", 3, s,
            f"Net döviz pozisyonu / özkaynak: {_pct(r, 0)}; yurtdışı satış payı {_pct(ex, 0)}; kısa vadeli borç payı {_pct(st, 0)}.")
    if p and p.revenue > 0 and (p.receivables + p.inventory) > 0:
        g_rev = c.revenue / p.revenue - 1
        g_wc = (c.receivables + c.inventory) / (p.receivables + p.inventory) - 1
        gap = g_wc - g_rev
        add("C5", "İşletme sermayesi yönetimi", 2, 2 if gap <= 0.10 else 1 if gap <= 0.30 else 0,
            f"Alacak+stok büyümesi {_pct(g_wc, 0)}, satış büyümesi {_pct(g_rev, 0)} (fark {gap * 100:+.0f} puan).")
    else:
        add("C5", "İşletme sermayesi yönetimi", 2, None, "Önceki yıl verisi yok.")

    # ---------------- D. Büyüme (TMS 29 düzeltmeli rakamlarla, yaklaşık reel)
    def real_growth(a: float, b: float) -> float | None:
        return None if b <= 0 or a <= 0 else a / b - 1

    def gscore(g):
        return 4 if g >= 0.20 else 3 if g >= 0.10 else 2 if g >= 0 else 1 if g >= -0.10 else 0

    cw = q[-4:]
    if not p:
        for code, name in (("D1", "Satış büyümesi"), ("D2", "FAVÖK büyümesi"), ("D3", "Hisse başı kâr büyümesi")):
            add(code, name, 4, None, "Önceki yıl verisi yok.")
    else:
        for code, name, a, b in (("D1", "Satış büyümesi", c.revenue, p.revenue), ("D2", "FAVÖK büyümesi", c.ebitda, p.ebitda)):
            g = real_growth(a, b)
            if a <= 0:
                add(code, name, 4, 0, "Son 12 ay değeri negatif.")
            elif b <= 0:
                add(code, name, 4, 3, "Önceki yıl negatiften pozitife döndü.")
            else:
                add(code, name, 4, gscore(g), f"Son 12 ay / önceki 12 ay (enflasyon düzeltmeli): {_pct(g)}.")
        # hisse başı: bedelli sermaye artırımı nakdi / piyasa değeri ile sulanma yaklaşığı (bedelsizler hisse başını değiştirmez)
        dil = sum(x.capital_increase for x in cw) / m["mcap"] if m["mcap"] > 0 else 0
        if c.net_income <= 0:
            add("D3", "Hisse başı kâr büyümesi", 4, 0, "Son 12 ay net kâr negatif.")
        elif p.net_income <= 0:
            add("D3", "Hisse başı kâr büyümesi", 4, 3, "Zarardan kâra geçiş.")
        else:
            g = (1 + real_growth(c.net_income, p.net_income)) / (1 + dil) - 1
            add("D3", "Hisse başı kâr büyümesi", 4, gscore(g),
                f"Net kâr büyümesi (enflasyon düzeltmeli), bedelli sulanma ({_pct(dil)}) düşülmüş: {_pct(g)}.")
    add("D4", "Büyümenin sürdürülebilirliği", 3, None, "Yatırım, kapasite, sipariş bilgisi (KAP/faaliyet raporu) bu veride yok.")

    # ---------------- E. Nakit akışı
    tt = [x for x in (c, p, p2) if x]
    ocf_pos = [x.operating_cash_flow > 0 for x in tt]
    conv = _div(c.operating_cash_flow, c.net_income) if c.net_income > 0 else None
    if all(ocf_pos) and (conv is None or conv >= 0.8):
        s = 4
    else:
        s = 3 if all(ocf_pos) else 2 if ocf_pos[0] else 0
    add("E1", "Esas faaliyet nakit akışı", 4, s,
        f"Faaliyet nakit akışı pozitif yıllık pencere: {sum(ocf_pos)}/{len(tt)}; son 12 ay {_x(c.operating_cash_flow / 1e9)} mr TL.")
    fpos = [x.free_cash_flow > 0 for x in tt]
    s = 4 if all(fpos) and len(fpos) >= 2 else 3 if fpos[0] and sum(fpos) >= 2 else 2 if fpos[0] else 1 if any(fpos) else 0
    add("E2", "Serbest nakit akışı", 4, s, f"FCF pozitif yıllık pencere: {sum(fpos)}/{len(tt)}.")
    convs = [x.operating_cash_flow / x.net_income for x in tt if x.net_income > 0]
    if not convs:
        add("E3", "Kârın nakde dönüşümü", 2, 0, "Net kâr pozitif dönem yok.")
    else:
        a = sum(convs) / len(convs)
        add("E3", "Kârın nakde dönüşümü", 2, 2 if a >= 1 else 1 if a >= 0.6 else 0, f"Faaliyet nakit akışı / net kâr ortalaması {_x(a, 2)}.")

    # ---------------- F. Kurumsal yönetim
    add("F1", "Şeffaflık ve raporlama", 3, None, "KAP açıklama kalitesi bu veride yok.")
    add("F2", "İlişkili taraf işlemleri", 2, None, "İlişkili taraf dipnotları bu veride yok.")
    add("F3", "Denetim görüşü", 2, None, "Bağımsız denetim görüşü bu veride yok.")
    raised = sum(x.capital_increase for x in q)
    dil_all = raised / m["mcap"] if m["mcap"] > 0 else 0
    s = 2 if dil_all <= 0.03 else 1 if dil_all <= 0.10 else 0
    divs = c.dividends_paid > 0
    add("F4", "Sermaye artırımları ve tahsisi", 3, s + (1 if divs else 0),
        f"Son {len(q)} çeyrekte bedelli artırım nakdi {_x(raised / 1e9)} mr TL (bugünkü piyasa değerine oranı {_pct(dil_all)}); "
        f"son 12 ay temettü {'ödendi' if divs else 'yok'} ({_x(c.dividends_paid / 1e9, 2)} mr TL).")

    # ---------------- toplam
    groups = []
    for g, name, mx in GROUPS:
        cs = [x for x in crit if x["code"][0] == g]
        groups.append({"code": g, "name": name, "max": mx, "score": sum(x["score"] or 0 for x in cs),
                       "avail": sum(x["max"] for x in cs if x["score"] is not None)})
    raw = sum(x["score"] for x in crit if x["score"] is not None)
    avail = sum(x["max"] for x in crit if x["score"] is not None)
    s100 = round(raw / avail * 100, 1) if avail else None
    warn = [v for k, v in SPECIAL_SECTORS.items() if k in (sector or "").lower()]
    ok = [x for x in crit if x["score"] is not None]
    strong = sorted([x for x in ok if x["score"] / x["max"] >= 0.75], key=lambda x: -x["score"] / x["max"])[:5]
    weak = sorted([x for x in ok if x["score"] / x["max"] <= 0.25], key=lambda x: x["score"] / x["max"])[:5]
    conf = "düşük" if len(q) < 8 or avail < 75 else "orta"
    return {
        "score": s100, "grade": grade(s100), "raw": raw, "avail": avail, "missing": 100 - avail,
        "groups": groups, "criteria": crit, "period": c.period, "quarters": len(q),
        "first_quarter": q[0].period, "strong": [x["code"] for x in strong], "weak": [x["code"] for x in weak],
        "warnings": warn, "confidence": conf, "multiples": {k: m[k] for k in ("fk", "fd_favok", "pd_dd", "fd_satis")},
    }
