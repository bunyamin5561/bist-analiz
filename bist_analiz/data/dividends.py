"""Temettü verisi: İş Yatırım şirket kartı (geçmiş + planlanan temettüler) ve sermaye artırımları geçmişi.

portfoytakip Android uygulamasıyla aynı kaynaklar. Hisse başına ~/.bist_analiz/dividends/<KOD>.json'da 3 gün saklanır;
internet hatasında eski kopya kullanılır.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

import requests

from ..core import dividends as M

ROOT = Path.home() / ".bist_analiz" / "dividends"
TTL = 3 * 86400
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
CARD_URL = "https://www.isyatirim.com.tr/tr-tr/analiz/hisse/Sayfalar/sirket-karti.aspx?hisse={}"
CAP_URL = "https://www.isyatirim.com.tr/_layouts/15/IsYatirim.Website/StockInfo/CompanyInfoAjax.aspx/GetSermayeArttirimlari"
IST = timezone(timedelta(hours=3))


def tr_number(s: str | None) -> float | None:
    """"2.098.984,1" → 2098984.1; "-" / "A/D" / "" → None."""
    if s is None:
        return None
    s = re.sub(r"<[^>]+>", "", s.replace("&nbsp;", " ")).replace("mn TL", "").replace("TL", "").replace("%", "").strip()
    if not s or s == "-" or s.upper() == "A/D":
        return None
    try:
        return float(s.replace(".", "").replace(",", "."))
    except ValueError:
        return None


def parse_dividends(html: str) -> list[dict]:
    """Şirket kartındaki "gerçekleşen" ve "planlanan" temettü tabloları."""
    out = []
    for cls, planned in (("temettugercekvarBody gercek", False), ("temettugercekvarBody plan", True)):
        s = html.find(f'<tbody class="{cls}"')
        if s < 0:
            continue
        body = html[s:html.find("</tbody>", s)]
        for row in re.findall(r'<tr class="temettugercekvarrow[^"]*">([\s\S]*?)</tr>', body):
            cells = re.findall(r"<td([^>]*)>([\s\S]*?)</td>", row)
            if len(cells) < 8:
                continue
            m = re.search(r'data-order="(\d{8})"', cells[1][0])
            out.append({"date": re.sub(r"<[^>]+>", "", cells[1][1]).strip(), "order": int(m.group(1)) if m else 0,
                        "yield_pct": tr_number(cells[2][1]), "gross": tr_number(cells[3][1]), "gross_rate": tr_number(cells[4][1]),
                        "net_rate": tr_number(cells[5][1]), "total": tr_number(cells[6][1]), "payout": tr_number(cells[7][1]),
                        "planned": planned})
    seen, uniq = set(), []
    for d in sorted(out, key=lambda d: -d["order"]):
        k = (d["order"], d["gross"], d["planned"])
        if k not in seen:
            seen.add(k)
            uniq.append(d)
    return uniq


def parse_capital(body: dict) -> list[dict]:
    """GetSermayeArttirimlari yanıtı: {"d": "[...]"} (iç içe JSON metni)."""
    out = []
    for o in json.loads(body.get("d") or "[]"):
        ms = o.get("SHHE_TARIH") or 0
        if not ms:
            continue
        num = lambda k: float(o.get(k) or 0)  # noqa: E731
        cap = lambda k: (float(o[k]) if o.get(k) and float(o[k]) > 0 else None)  # noqa: E731
        out.append({"order": int((datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)).astimezone(IST).strftime("%Y%m%d")), "type": o.get("SHT_TANIMI") or "",
                    "bonus_pct": num("SHHE_BDSZ_IK_ORAN") + num("SHHE_BDSZ_TM_ORAN") + num("SHHE_BDSZ_BU_ORAN"),
                    "rights_pct": num("SHHE_BDLI_ORAN"), "cash_pct": num("SHHE_NAKIT_TM_ORAN"),
                    "cap_before": cap("HSP_BOLUNME_ONCESI_SERMAYE"), "cap_after": cap("HSP_BOLUNME_SONRASI_SERMAYE")})
    return sorted(out, key=lambda e: e["order"])


def fetch(ticker: str, force: bool = False, offline: bool = False) -> dict:
    """Temettü + sermaye geçmişi (önbellekli). Dönüş: {dividends, capital, fetched, error}."""
    t = ticker.upper()
    p = ROOT / f"{t}.json"
    cached = None
    if p.exists():
        try:
            cached = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
    if cached and not force and (offline or time.time() - cached.get("fetched", 0) < TTL):
        return cached
    if offline:
        return {"dividends": [], "capital": [], "fetched": None, "error": None}
    try:
        html = requests.get(CARD_URL.format(t), headers=UA, timeout=30)
        html.raise_for_status()
        divs = parse_dividends(html.text)
        cap = []
        try:
            r = requests.post(CAP_URL, json={"hisseKodu": t, "hisseTanimKodu": "", "yil": 0, "zaman": "HEPSI", "endeksKodu": "09",
                                             "sektorKodu": ""}, headers={**UA, "X-Requested-With": "XMLHttpRequest"}, timeout=30)
            r.raise_for_status()
            cap = parse_capital(r.json())
        except (requests.RequestException, ValueError):
            cap = (cached or {}).get("capital") or []
        res = {"dividends": divs, "capital": cap, "fetched": time.time(), "error": None}
        ROOT.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(f".{threading.get_ident()}.tmp")  # aynı anda iki süreç yazarsa dosya bozulmasın
        tmp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return res
    except requests.RequestException as e:
        if cached:
            return {**cached, "error": f"güncellenemedi, eski veri: {e}"}
        return {"dividends": [], "capital": [], "fetched": None, "error": f"İş Yatırım'a ulaşılamadı: {e}"}


def _annual_and_base(periods) -> tuple[dict[int, M.Fin], M.Fin | None, str, float | None, int]:
    """Programın çeyreklik verisinden yıllık satış/brüt kâr/net kâr, son 4 çeyrek bazı ve yıl içi net kâr."""
    by_year: dict[int, list] = {}
    for p in periods:
        by_year.setdefault(p.year, []).append(p)
    annual = {y: M.Fin(sum(q.revenue for q in qs), sum(q.gross_profit for q in qs), sum(q.net_income for q in qs))
              for y, qs in by_year.items() if len(qs) == 4 and y >= M.FIRST_FY}
    if len(periods) < 4:
        y = max(annual, default=None)
        return annual, (annual[y] if y else None), f"{y} yıllık" if y else "", None, 12
    last4 = periods[-4:]
    lp = periods[-1]
    base = M.Fin(sum(q.revenue for q in last4), sum(q.gross_profit for q in last4), sum(q.net_income for q in last4))
    ytd = [q for q in periods if q.year == lp.year]
    ytd_net = sum(q.net_income for q in ytd) if len(ytd) == lp.quarter else None
    return annual, base, f"Son 4 çeyrek ({lp.year}/Ç{lp.quarter} dahil)", ytd_net, lp.quarter * 3


def dividend_view(ticker: str, periods, force: bool = False, today: date | None = None, offline: bool = False) -> dict:
    """Şirket sayfasındaki Temettü bölümünün verisi."""
    raw = fetch(ticker, force, offline)
    divs = [M.Dividend(**d) for d in raw["dividends"]]
    cap = M.Capital([M.CapitalEvent(**e) for e in raw["capital"]]) if raw["capital"] else None
    td = int((today or date.today()).strftime("%Y%m%d"))
    now_cap = cap.current if cap else None
    hist = []
    for d in divs:
        then = None if d.planned else (cap.at(d.order) if cap and d.order else None)
        hist.append({**d.__dict__, "net": d.net, "capital": then,
                     "gross_today": M.today_adjusted(d.gross, d, cap)})
    nxt = M.next_year(divs, cap, td)
    fut = None
    periods = sorted(periods, key=lambda p: p.period)
    annual, base, label, ytd_net, ytd_months = _annual_and_base(periods)
    if base is not None:
        up = [d for d in divs if (d.planned and (d.order == 0 or d.order >= td)) or (not d.planned and d.order > td)]
        announced = sum((d.total or (d.gross * now_cap if d.gross and now_cap else 0)) for d in up) or None
        fut = M.future(M.paid_by_year(divs, td), annual, base, label, td, announced, ytd_net, ytd_months)
        last = next((d for d in sorted(divs, key=lambda d: -d.order) if not d.planned), None)
        fut["net_factor"] = (last.net / last.gross) if last and last.net and last.gross else 0.85
        fut["per_share"] = fut["final_total"] / now_cap if now_cap else None
        fut["model_per_share"] = fut["model_total"] / now_cap if now_cap else None
        fut["estimate_per_share"] = fut["estimate"] / now_cap if now_cap else None
    changes = [e for e in (raw["capital"] or []) if e["bonus_pct"] > 0 or e["rights_pct"] > 0]
    return {
        "ticker": ticker.upper(), "error": raw.get("error"), "fetched": raw.get("fetched"),
        "capital_now": now_cap, "history": hist, "last_year": M.last_year_summary(divs, cap),
        "next_year": nxt, "future": fut, "capital_changes": sorted(changes, key=lambda e: -e["order"])[:10],
    }


# ---------------------------------------------------------------------------------------------------------------
#  Tüm hisseler (Hisseler listesindeki Temettü sütunları): arka planda şirket kartları toplanır, özet bellekte tutulur.
#  Yalnız son 3 yılda temettü ödemiş (nakit akımında ödenen temettü > 0) ya da bu programda finansalı olmayan/eksik
#  (banka, sigorta, veri eksik) şirketler çekilir; diğerleri "temettü yok" sayılır.
# ---------------------------------------------------------------------------------------------------------------

BULK_LAST = ROOT / ".bulk_last"
BULK_EVERY = TTL
_BULK = {"running": False, "done": 0, "total": 0, "error": None}
_SUM: dict = {"rows": None}
_LOCK = threading.Lock()


def _summary_row(v: dict) -> dict | None:
    if not v["history"]:
        return None
    ly, nx, f = v["last_year"], v["next_year"], v["future"]
    return {
        "div_next": nx["gross"] or 0.0, "div_next_net": nx["net"] or 0.0, "div_src": nx["source"],
        "div_year": ly["year"] if ly else None, "div_last": ly["gross"] if ly else None,
        "div_future": f["per_share"] if f else None, "div_future_year": f["target_year"] if f else None,
    }


def summaries(db) -> dict:
    """{ticker: özet} önbellekteki kartlardan (internete çıkmaz). Toplama yoksa/eskiyse arka planda başlatır."""
    maybe_bulk(db)
    with _LOCK:
        if _SUM["rows"] is not None:
            return {"rows": _SUM["rows"], "status": dict(_BULK)}
    rows = {}
    for c in db.companies():
        t = c["ticker"]
        if not (ROOT / f"{t}.json").exists():
            continue
        try:
            r = _summary_row(dividend_view(t, db.periods(t), offline=True))
        except Exception:  # noqa: BLE001 — tek hissenin bozuk verisi listeyi düşürmesin
            r = None
        if r:
            rows[t] = r
    with _LOCK:
        if not _BULK["running"]:
            _SUM["rows"] = rows
    return {"rows": rows, "status": dict(_BULK)}


def _candidates(db) -> list[str]:
    y0 = date.today().year - 3
    out = []
    for c in db.companies():
        ps = [p for p in db.periods(c["ticker"]) if p.year >= y0]
        # finansalı yok/eksik (ör. BASGZ'de tek çeyrek) → ödenen temettü bilinemez, kart yine çekilir
        if len(ps) < 10 or any((p.dividends_paid or 0) > 0 for p in ps):
            out.append(c["ticker"])
    return out


def _bulk(db_path) -> None:
    from .db import Database
    try:
        db = Database(db_path)
        todo = _candidates(db)
        _BULK.update(total=len(todo), done=0, error=None)  # noqa
        for t in todo:
            p = ROOT / f"{t}.json"
            fresh = p.exists() and time.time() - p.stat().st_mtime < TTL
            if not fresh:
                try:
                    fetch(t)
                except Exception as e:  # noqa: BLE001 — tek hissenin bozuk verisi toplamayı durdurmasın
                    _BULK["error"] = f"{t}: {e}"
                time.sleep(0.4)
            _BULK["done"] += 1
            if _BULK["done"] % 40 == 0:
                _SUM["rows"] = None  # ara sonuçlar listede görünsün
        ROOT.mkdir(parents=True, exist_ok=True)
        BULK_LAST.write_text(str(time.time()))
    except Exception as e:  # noqa: BLE001
        _BULK["error"] = str(e)
    finally:
        _BULK["running"] = False
        with _LOCK:
            _SUM["rows"] = None


def maybe_bulk(db) -> None:
    try:
        last = float(BULK_LAST.read_text())
    except (OSError, ValueError):
        last = 0
    if _BULK["running"] or time.time() - last < BULK_EVERY:
        return
    _BULK["running"] = True
    from .db import DEFAULT_DB
    threading.Thread(target=_bulk, args=(DEFAULT_DB,), daemon=True, name="temettu-toplu").start()
