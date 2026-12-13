"""Fonların hisse pozisyonları: KAP'taki aylık "Portföy Dağılım Raporu" PDF'lerinden.

Her yatırım/emeklilik fonu ayda bir KAP'a standart (Takasbank şablonlu) bir portföy raporu koyar;
"FON PORTFÖY DEĞERİ TABLOSU"nun "HİSSE SENETLERİ" bölümünde her hisse için nominal (lot) ve
borsa değeri vardır. Bu modül raporları listeler, PDF'leri indirip ayrıştırır, sonucu
~/.bist_analiz/funds/ altında rapor başına bir JSON olarak saklar (bir kez indirilen tekrar indirilmez)
ve hisse bazında "hangi fon ne kadar tutuyor" görünümünü üretir.

Komut satırı:  python -m bist_analiz.data.fund_holdings [--days 45]
"""
from __future__ import annotations

import io
import json
import re
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import requests

ROOT = Path.home() / ".bist_analiz" / "funds"
REPORTS = ROOT / "reports"
KAP = "https://www.kap.org.tr/tr/api"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept": "application/json", "Referer": "https://www.kap.org.tr/tr/bildirim-sorgu"}
SUBJECT = "Portföy Dağılım Raporu"
# hisse tutmayan fon türleri: indirmeye gerek yok (ad üzerinden; hisse fonu, değişken, karma, serbest, endeks, emeklilik hisse… kalır)
SKIP_TITLE = re.compile(r"PARA PİYASASI|BORÇLANMA ARAÇ|KİRA SERTİFİKA|ALTIN|KIYMETLİ MADEN|EUROBOND|DÖVİZ|LİKİT|KISA VADELİ|"
                        r"TAHVİL|BONO|GÜMÜŞ|FON SEPETİ|STANDART FON|KATKI FONU|BAŞLANGIÇ|KAMU|GELİR AMAÇLI|MUTLAK GETİRİ HEDEFLİ BORÇ",
                        re.I)
MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]

# hisse senedi bölümünün başı / sonu (şablondan şablona büyük-küçük harf ve noktalı-noktasız İ değişiyor)
EQ_START = re.compile(r"H[İI]SSE SENETLER[İI]|^\s*A\s*[.)]\s*PAY\b", re.I)
EQ_END = re.compile(r"^\s*GRUP TOPLAMI", re.I)
TRADES = re.compile(r"ALIŞ|SATIŞ|ALIS|SATIS|ALIM", re.I)  # ay içi işlem listeleri (portföy değil)
NAV = re.compile(r"TOPLAM DE[ĞG]ER[İI]?(?:\s*/\s*NET(?:\s*VARLIK DE[ĞG]ER[İI])?)?\s*:?\s*(?:\(TL\))?\s*:?\s*(-?[\d.,]+\d)", re.I)
TITLE_RE = re.compile(r"FONUN ADI\s*:\s*(.+)", re.I)
TOKEN = re.compile(r"[A-ZÇĞİÖŞÜ0-9]{3,6}(?:\.E)?")
NUMTOK = re.compile(r"(?<![\w/])-?\d[\d.,]*\d(?![\w/])|(?<![\w/.,])\d(?![\w/.,])")


def _locale(text: str) -> str:
    """'tr' (1.234,56) ya da 'en' (1,234.56): sayı biçimlerini sayarak (bölünmüş sayı parçaları yanıltmasın diye
    yalnız tam biçimli olanlar: binlik ayraçlı ondalıklılar ağırlıklı, yalın ondalıklılar yardımcı)."""
    tr = en = 0
    for t in NUMTOK.findall(text):
        t = t.lstrip("-")
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", t):
            tr += 3
        elif re.fullmatch(r"\d{1,3}(?:,\d{3})+\.\d+", t):
            en += 3
        elif re.fullmatch(r"\d+,\d+", t):
            tr += 1
        elif re.fullmatch(r"\d+\.\d+", t):
            en += 1
    return "en" if en > tr else "tr"


def _to_num(s: str, loc: str) -> float | None:
    try:
        if loc == "tr":
            return float(s.replace(".", "").replace(",", "."))
        return float(s.replace(",", ""))
    except ValueError:
        return None


def _row_values(nums: list[float], ref: float | None) -> tuple[float, float] | None:
    """Satırdaki sayılardan (nominal, değer). Önce değer ≈ nominal × fiyat üçlüsü aranır (tarih, oran, sözleşme no
    bu kurala uymaz); fiyat sütunu olmayan şablonlarda değer/nominal oranı hissenin bilinen fiyatına yakın olan ikili."""
    best = None
    for i, n in enumerate(nums):
        if abs(n) < 1:
            continue
        for j, pr in enumerate(nums):
            if j == i or pr <= 0:
                continue
            target = n * pr
            for k, v in enumerate(nums):
                if k in (i, j) or v == 0:
                    continue
                if abs(target - v) <= max(1.0, abs(v) * 0.005) and (best is None or abs(v) > abs(best[1])):
                    best = (n, v)
    if best or not ref:
        return best
    for i, n in enumerate(nums):
        if abs(n) < 1:
            continue
        for k, v in enumerate(nums):
            if k != i and v and (v > 0) == (n > 0) and 0.4 <= v / n / ref <= 2.5 and (best is None or abs(v) > abs(best[1])):
                best = (n, v)
    return best


def _section(lines: list[str]) -> list[str]:
    """Portföy değeri tablosunun hisse bölümü (ilk başlıktan ilk "GRUP TOPLAMI"na); başlık yoksa tümü.
    Başlık sayılmayanlar: "Hisse Senedi : 94,2" gibi özet satırları ve alış/satış listeleri."""
    for i, l in enumerate(lines):
        if EQ_START.search(l) and not re.search(r":\s*-?\d", l) and not TRADES.search(l):
            out = []
            for x in lines[i + 1:]:
                if EQ_END.search(x):
                    break
                out.append(x)
            return out
    return lines


def _scan(lines: list[str], prices: dict[str, float | None], loc: str) -> dict[str, dict]:
    stocks: dict[str, dict] = {}
    for l in lines:
        if len(l) > 400:  # tablo tek hücre okunmuş (tüm sayfa): satır değil
            continue
        known = {t[:-2] if t.endswith(".E") else t for t in TOKEN.findall(l)} & prices.keys()
        if len(known) > 2:  # birden çok hissenin satırı birleşmiş
            continue
        code = None
        for t in TOKEN.findall(l):
            t = t[:-2] if t.endswith(".E") else t
            if t in prices:
                code = t
                break
        if not code:
            continue
        nums = [x for x in (_to_num(t, loc) for t in NUMTOK.findall(l.replace("%", " "))) if x is not None]
        rv = _row_values(nums, prices.get(code))
        if not rv:
            continue
        st = stocks.setdefault(code, {"lots": 0.0, "value": 0.0})
        st["lots"] += rv[0]
        st["value"] += rv[1]
    return {k: v for k, v in stocks.items() if v["value"] >= 1}


def parse_report_text(text: str, prices: dict[str, float | None], table_rows: list[str] | None = None) -> dict:
    """Portföy raporundan net varlık değeri ve hisse pozisyonları. Şablondan bağımsız: hisse bölümündeki satırlarda
    bilinen bir hisse kodu ve tutarlı (nominal, değer) aranır. Aynı hisse birden çok satırdaysa (farklı alışlar,
    açığa satış) toplanır. `table_rows` (PDF tablolarından, hücreleri birleşik satırlar) verilirse ikisinden toplamı
    büyük olan seçilir: dar sütunlu şablonlarda düz metin sayıları satır satır böler."""
    loc = _locale("\n".join(table_rows)) if table_rows else _locale(text)  # tablo hücreleri bölünmemiş sayı verir
    nav_m = NAV.search(text)
    nav = None
    if nav_m:  # NAV satırı tam biçimli: biçimi kendinden anlaşılır (gövdedeki bölünmüş sayılar locale'i yanıltabilir)
        v = nav_m.group(1)
        nav = _to_num(v, "en" if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", v) else "tr" if "," in v or v.count(".") > 1 else loc)
    title = TITLE_RE.search(text)
    stocks = _scan(_section(text.splitlines()), prices, loc)
    if table_rows:
        alt = _scan(_section(table_rows), prices, loc)
        if len(alt) > len(stocks) or (len(alt) == len(stocks) and
                                      sum(v["value"] for v in alt.values()) > sum(v["value"] for v in stocks.values()) * 1.02):
            stocks = alt
    total = sum(v["value"] for v in stocks.values())
    if nav is not None and nav < total * 0.98:  # şablon kaymasıyla yanlış sayı okunduysa kullanma
        nav = None
    for v in stocks.values():
        v["weight"] = v["value"] / nav if nav else None
    return {"nav": nav, "title": title.group(1).strip() if title else None, "stocks": stocks}


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(UA)
    return s


MIN_GAP = 0.8  # saniye: KAP sık istekte 429 döndürüyor
_RL = {"lock": threading.Lock(), "last": 0.0}


def _req(sess: requests.Session, method: str, url: str, **kw) -> requests.Response:
    """Hız sınırlı istek; 429/5xx'te artan beklemeyle yeniden dener."""
    for attempt in range(6):
        with _RL["lock"]:
            wait = _RL["last"] + MIN_GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            _RL["last"] = time.time()
        r = sess.request(method, url, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(min(240, 20 * 2 ** attempt))
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    raise requests.HTTPError(f"{url}: {r.status_code}")


def list_reports(days: int = 45, end: date | None = None, sess: requests.Session | None = None) -> list[dict]:
    """Son `days` günde KAP'a konan portföy dağılım raporları (gün gün sorgu: API tek seferde en çok 2000 kayıt döner)."""
    sess = sess or _session()
    end = end or date.today()
    body = {"fundTypeList": [], "mkkMemberOidList": [], "fundOidList": [], "passiveFundOidList": [], "disclosureClass": "",
            "isLate": "", "subjectList": [], "discIndex": [], "fromSrc": False, "srcCategory": ""}
    out: dict[int, dict] = {}
    for i in range(days):
        d = (end - timedelta(days=i)).isoformat()
        r = _req(sess, "POST", f"{KAP}/disclosure/funds/byCriteria", json={**body, "fromDate": d, "toDate": d}, timeout=60)
        for x in r.json() or []:
            if x.get("subject") == SUBJECT:
                out[x["disclosureIndex"]] = {"index": x["disclosureIndex"], "fund": x.get("fundCode") or "",
                                             "title": x.get("kapTitle") or "", "published": x.get("publishDate")}
    return sorted(out.values(), key=lambda x: x["index"])


def _pdf_content(raw: bytes, tables: bool = False) -> tuple[str, list[str]]:
    """PDF'in düz metni ve (istenirse) tablo satırları (hücre içi satır sonları birleştirilmiş). Ay içi alış/satış
    listelerinin başladığı sayfadan sonrası tabloya alınmaz (yalnız portföy tablosu lazım; uzun raporlarda hız)."""
    import pdfplumber  # yalnız fon verisi güncellenirken gerekli
    i = raw.find(b"%PDF")  # KAP dosyayı Java serileştirme başlığıyla sarıyor
    if i < 0:
        raise ValueError("PDF değil")
    texts, rows, trades = [], [], False
    with pdfplumber.open(io.BytesIO(raw[i:])) as pdf:
        for pg in pdf.pages:
            t = pg.extract_text() or ""
            texts.append(t)
            if not tables or trades:
                continue
            for tb in pg.extract_tables():
                for r in tb:
                    rows.append(" ".join((c or "").replace("\n", "") for c in r if c))
            if re.search(r"PORTFÖYE ALI|PORTFÖYDEN SATI|ALIŞLAR|SATIŞLAR", t, re.I):
                trades = True
    return "\n".join(texts), rows


def _asof(basic: dict, text: str = "") -> str | None:
    """Raporun ait olduğu tarih: aylık raporda ay sonu, haftalıkta haftanın cuması (metinde dönem yazıyorsa o)."""
    y, d = basic.get("year"), basic.get("donem")
    if not y or not d:
        return None
    if basic.get("period") == "HB" or d > 12:
        m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})\s*-\s*(\d{2})\.(\d{2})\.(\d{4})", text)
        if m:
            return f"{m[6]}-{m[5]}-{m[4]}"
        try:
            return date.fromisocalendar(y, d, 5).isoformat()
        except ValueError:
            return None
    nxt = date(y + (d == 12), d % 12 + 1, 1)
    return (nxt - timedelta(days=1)).isoformat()


EQ_SHARE = re.compile(r"Hisse Senet(?:leri|i)\s*:\s*%?\s*(\d+(?:[.,]\d+)?)", re.I)


def _needs_tables(text: str, p: dict) -> bool:
    """Düz metinden çıkan hisse toplamı, raporun kendi özetindeki "hisse senedi %" ile tutmuyorsa tablo okuması gerekir."""
    total = sum(v["value"] for v in p["stocks"].values())
    m = EQ_SHARE.search(text)
    share = float(m.group(1).replace(",", ".")) / 100 if m else None
    if p["nav"] and share and share > 0.02:
        return total < 0.6 * share * p["nav"]
    return len(p["stocks"]) < 3


def fetch_report(rep: dict, prices: dict[str, float | None], sess: requests.Session | None = None) -> dict:
    """Bir raporu indirip ayrıştırır, REPORTS/<index>.json'a yazar. Birden çok PDF eki varsa (ör. ayrı işlem listesi)
    en çok hisse değeri çıkan kullanılır."""
    sess = sess or _session()
    det = _req(sess, "GET", f"{KAP}/notification/attachment-detail/{rep['index']}", timeout=60)
    d = (det.json() or [{}])[0]
    basic = (d.get("disclosure") or {}).get("disclosureBasic") or {}
    res = {**rep, "fund_type": basic.get("fundType"), "kind": basic.get("period"), "asof": _asof(basic),
           "nav": None, "stocks": {}, "error": None}
    pdfs = [a for a in d.get("attachments") or [] if (a.get("fileExtension") or "").lower() == "pdf"]
    if not pdfs:
        res["error"] = "PDF eki yok"
    best, errs = None, []
    for a in pdfs[:3]:
        try:
            raw = _req(sess, "GET", f"{KAP}/file/download/{a['objId']}", timeout=120).content
            text, _ = _pdf_content(raw)
            p = parse_report_text(text, prices)
            if text.strip() and _needs_tables(text, p):  # dar sütunlu şablon olabilir: tablolarla bir daha (yavaş)
                text, rows = _pdf_content(raw, tables=True)
                p = parse_report_text(text, prices, rows)
            p["asof"] = _asof(basic, text)
            if not text.strip():
                errs.append("taranmış (metinsiz) PDF")
            if best is None or sum(v["value"] for v in p["stocks"].values()) > sum(v["value"] for v in best["stocks"].values()):
                best = p
        except requests.RequestException:  # ağ/hız sınırı: kayıt yazılmasın, sonraki güncellemede yeniden denensin
            raise
        except Exception as e:  # bozuk/şablon dışı PDF: kaydı yine tut, tekrar indirilmesin
            errs.append(f"ayrıştırılamadı: {e}")
    if best:
        res.update(nav=best["nav"], stocks=best["stocks"], asof=best["asof"] or res["asof"])
        if best["title"] and not res["title"]:
            res["title"] = best["title"]
    if not res["stocks"] and errs:
        res["error"] = "; ".join(errs)
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"{rep['index']}.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return res


STATUS: dict = {"running": False, "done": 0, "total": 0, "error": None, "finished": None}
_LOCK = threading.Lock()


def _prices() -> dict[str, float | None]:
    """Bilinen hisse kodları ve son fiyatları (fiyat sütunu olmayan şablonlarda nominal/değer eşleştirmesi için)."""
    from .db import Database, DEFAULT_DB
    db = Database(DEFAULT_DB)
    return {c["ticker"]: db.latest_price(c["ticker"]) for c in db.companies()}


def _pub(r: dict) -> date:
    try:
        return date(int(r["published"][6:10]), int(r["published"][3:5]), int(r["published"][:2]))
    except (TypeError, ValueError, KeyError):
        return date.min


def _needed(reps: list[dict]) -> list[dict]:
    """Fon başına gereken raporlar: en yenisi ve ondan en az 25 gün önce yayımlanmış en yenisi (aylık değişim için).
    Haftalık rapor veren serbest fonların aradaki raporları indirilmez."""
    by: dict[str, list[dict]] = defaultdict(list)
    for r in reps:
        if not SKIP_TITLE.search(r["title"]):
            by[r["fund"]].append(r)
    out = []
    for lst in by.values():
        lst.sort(key=lambda r: (_pub(r), r["index"]), reverse=True)
        out.append(lst[0])
        older = [r for r in lst[1:] if (_pub(lst[0]) - _pub(r)).days >= 25]
        if older:
            out.append(older[0])
    return sorted(out, key=lambda r: -r["index"])  # yeniler önce: yarıda kalırsa en güncel veri hazır olsun


LOCK = ROOT / ".updating"   # başka süreç (komut satırı / ikinci sunucu) indiriyorsa ikinci kez başlama
LAST = ROOT / ".last_update"
AUTO_EVERY = 20 * 3600     # saniye: şirket sayfası açılınca en çok bu sıklıkta kendiliğinden güncellenir


def update(days: int = 45, workers: int = 2, log=print) -> dict:
    """Yeni raporları indirir (öncekiler atlanır). Dönüş: durum."""
    with _LOCK:
        if STATUS["running"]:
            return STATUS
        if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 3 * 3600:
            STATUS["error"] = "başka bir güncelleme sürüyor"
            return STATUS
        ROOT.mkdir(parents=True, exist_ok=True)
        LOCK.write_text(str(time.time()))
        STATUS.update(running=True, done=0, total=0, error=None)
    try:
        import pdfplumber  # noqa: F401  (kurulu değilse anlaşılır hata)
        sess = _session()
        prices = _prices()
        reps = [r for r in _needed(list_reports(days, sess=sess)) if not (REPORTS / f"{r['index']}.json").exists()]
        STATUS["total"] = len(reps)
        _beat()
        log(f"{len(reps)} yeni portföy raporu indirilecek")

        def one(r):
            for attempt in range(3):
                try:
                    return fetch_report(r, prices, _session())
                except Exception as e:
                    if attempt == 2:
                        log(f"{r['fund']} ({r['index']}): {e}")
                    time.sleep(5 * (attempt + 1))
            return None

        with ThreadPoolExecutor(workers) as ex:
            for _ in ex.map(one, reps):
                STATUS["done"] += 1
                _beat()  # canlı olduğunu ve ilerlemeyi göster (diğer süreçler okur)
        LAST.write_text(str(time.time()))
        _INDEX["mtime"] = None  # bir sonraki sorguda yeniden kur
    except ImportError:
        STATUS["error"] = "pdfplumber kurulu değil: pip install pdfplumber"
    except Exception as e:
        STATUS["error"] = str(e)
        log(f"fon verisi güncellenemedi: {e}")
    finally:
        LOCK.unlink(missing_ok=True)
        STATUS.update(running=False, finished=time.time())
    return STATUS


def start_update(days: int = 45) -> dict:
    if not STATUS["running"]:
        threading.Thread(target=update, kwargs={"days": days, "log": lambda *_: None}, daemon=True).start()
        time.sleep(0.05)
    return status()


def maybe_auto_update() -> None:
    """Son güncellemeden bu yana AUTO_EVERY geçtiyse arka planda güncelle (yeni ayın raporları kendiliğinden gelsin)."""
    last = LAST.stat().st_mtime if LAST.exists() else 0
    if time.time() - last > AUTO_EVERY and not STATUS["running"] and not (LOCK.exists() and time.time() - LOCK.stat().st_mtime < 3 * 3600):
        start_update()


def _beat() -> None:
    LOCK.write_text(json.dumps({"t": time.time(), "done": STATUS["done"], "total": STATUS["total"]}))


def status() -> dict:
    other = LOCK.exists() and time.time() - LOCK.stat().st_mtime < 3 * 3600 and not STATUS["running"]
    prog = {}
    if other:  # başka süreç indiriyor: ilerlemesi kilit dosyasında
        try:
            j = json.loads(LOCK.read_text())
            prog = {"done": j.get("done", 0), "total": j.get("total", 0)} if isinstance(j, dict) else {}
        except (OSError, ValueError):
            pass
    return {**STATUS, **prog, "running": STATUS["running"] or other,
            "reports": len(list(REPORTS.glob("*.json"))) if REPORTS.exists() else 0,
            "last_update": LAST.stat().st_mtime if LAST.exists() else None}


# ---------- hisse bazında görünüm ----------
_INDEX: dict = {"mtime": None, "by_stock": {}, "latest": None}


def _load_reports() -> list[dict]:
    out = []
    for p in REPORTS.glob("*.json") if REPORTS.exists() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out


def _build() -> None:
    mt = max((p.stat().st_mtime for p in REPORTS.glob("*.json")), default=0) if REPORTS.exists() else 0
    if _INDEX["mtime"] == mt:
        return
    per_fund: dict[str, dict[str, dict]] = defaultdict(dict)  # fon → rapor tarihi → rapor (düzeltme varsa en yeni bildirim)
    for r in _load_reports():
        if r.get("error") or not r.get("asof"):
            continue
        cur = per_fund[r["fund"]].get(r["asof"])
        if cur is None or r["index"] > cur["index"]:
            per_fund[r["fund"]][r["asof"]] = r
    latest = max((a for v in per_fund.values() for a in v), default=None)
    cutoff = (date.fromisoformat(latest) - timedelta(days=62)).isoformat() if latest else None
    by_stock: dict[str, list] = defaultdict(list)
    for fund, reps in per_fund.items():
        a = max(reps)
        if a < cutoff:  # iki aydan eski: fon kapanmış ya da rapor vermiyor
            continue
        r = reps[a]
        older = [x for x in reps if x <= (date.fromisoformat(a) - timedelta(days=25)).isoformat()]
        prev = reps[max(older)] if older else None  # yaklaşık bir ay önceki rapor
        base = {"fund": fund, "title": r["title"], "type": r.get("fund_type"), "asof": a, "nav": r.get("nav"),
                "url": f"https://www.kap.org.tr/tr/Bildirim/{r['index']}", "prev_asof": prev["asof"] if prev else None}
        for code, st in r["stocks"].items():
            pl = prev["stocks"].get(code, {}).get("lots", 0.0) if prev else None
            by_stock[code].append({**base, "lots": st["lots"], "value": st["value"], "weight": st.get("weight"), "prev_lots": pl})
        if prev:  # önceki raporda tutup bu raporda tamamen satanlar
            for code, st in prev["stocks"].items():
                if code not in r["stocks"] and st["lots"] > 0:
                    by_stock[code].append({**base, "lots": 0.0, "value": 0.0, "weight": 0.0, "prev_lots": st["lots"]})
    _INDEX.update(mtime=mt, by_stock=dict(by_stock), latest=latest)


def _period_label(asof: str | None) -> str | None:
    if not asof:
        return None
    d = date.fromisoformat(asof)
    return f"{MONTHS[d.month - 1]} {d.year}"


def holdings(ticker: str, shares_outstanding: float | None = None) -> dict:
    """Hissenin fonlardaki pozisyonları: en büyük önce, toplam lot ve (hisse sayısı verilirse) sermayeye oranı."""
    _build()
    rows = sorted(_INDEX["by_stock"].get(ticker.upper(), []), key=lambda x: -x["value"])
    held = [x for x in rows if x["lots"] > 0]
    total = sum(x["lots"] for x in held)
    prev_total = sum(x["prev_lots"] or 0 for x in rows)
    return {
        "ticker": ticker.upper(),
        # çoğunluk aylık raporların ayı (haftalık rapor veren birkaç fonun tarihi değil)
        "period": _period_label(Counter(x["asof"][:7] + "-01" for x in held).most_common(1)[0][0]) if held else None,
        "rows": rows,
        "funds": len(held),
        "total_lots": total,
        "total_value": sum(x["value"] for x in held),
        "prev_total_lots": prev_total,
        "float_pct": total / shares_outstanding if shares_outstanding else None,
        "status": status(),
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="KAP portföy dağılım raporlarından fon hisse pozisyonlarını günceller")
    ap.add_argument("--days", type=int, default=45)
    a = ap.parse_args()
    print(update(a.days))
