"""Uygulamadaki sistemler. Her ikisi de research/RAPOR.md'deki araştırmada son testten önce kayda geçirilip
tek seferlik son testle doğrulandı.
"""
import json
from pathlib import Path

from .system import Exit, SystemSpec

_D = Path(__file__).resolve().parent.parent / "data"


def _load(name):
    f = _D / name
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


ACTIVE = SystemSpec(
    name="★ BIST Momentum (günlük)",
    base="MACDx",
    filters=("adx", "cmf"),
    exit=Exit(stop=3.0, signal="st", hold=120),
    description=("Trend gücü (ADX) ve para girişi (CMF) olan hissede MACD momentumu pozitife dönünce girer; "
                 "Supertrend(10,3) aşağı dönünce ya da 3 ATR zarar-kes tetiklenince çıkar. Kazancın çoğu az sayıdaki "
                 "büyük trendden gelir: işlemlerin yarıdan fazlası küçük zararla kapanabilir."),
)

SHORT = SystemSpec(
    name="⚡ BIST Kısa Vade (2 saat)",
    base="K20h2",
    filters=("rs10", "strong"),
    exit=Exit(stop=3.0, trail=2.0, be=1.5, hold=120),
    description=("2 saatlik mumda son 20 mumun zirvesi, ortalamanın 2 katı hacimle kırılır; hisse son 3 ayda BIST 100'den "
                 "%10+ güçlü ve mum gücünün üst %30'unda kapanır. Stop 3 ATR; fiyat 1,5 ATR yükselince stop başabaşa çekilir, "
                 "ardından en yüksekten 2 ATR geriden izler. Ortalama işlem ~3 gün."),
    rule_names=("Son 20 mumun (≈40 saat) zirvesi kırıldı", "Mum hacmi ≥ 2 × son 20 mum ortalaması",
                "Göreli güç: son 63 günde BIST 100'den %10+ fazla getiri", "Güçlü kapanış (mum aralığının üst %30'u)"),
)

AT1H = SystemSpec(
    name="◆ Teyitli AlphaTrend (1 saat)",
    base="ATF",
    filters=("sma200", "near_at", "rs10"),
    exit=Exit(stop=None, signal="atf", hold=100000),
    description=("1 saatlik mumda AlphaTrend (1, 14) AL sinyali, ancak trend yukarıysa (fiyat 200 mum ortalamasının üstünde), "
                 "giriş henüz uzamamışsa (kapanış AlphaTrend çizgisine en çok 1,5 ATR uzakta) ve hisse son 3 ayda BIST 100'den "
                 "%10+ güçlüyse alınır. Çıkış AlphaTrend SAT sinyali (iz süren stop denendi, daha kötü çıktı). Medyan işlem ~5 gün."),
    rule_names=("AlphaTrend (1, 14) AL sinyali", "Fiyat 200 mum (≈22 gün) ortalamasının üstünde",
                "Kapanış AlphaTrend çizgisine ≤ 1,5 ATR yakın", "Göreli güç: son 63 günde BIST 100'den %10+ fazla getiri"),
    exit_text="AlphaTrend SAT sinyalinde (mum kapanışı)",
)

DIP1H = SystemSpec(
    name="◆ Dip Dönüşü + AlphaTrend (1 saat)",
    base="ATF",
    filters=("wtdip5",),
    exit=Exit(stop=None, signal="atf", hold=100000),
    description=("Günlükte düşüşün bittiği an: son 5 gün içinde günlük WaveTrend −40'ın altından yukarı kesti. Bu pencerede "
                 "1 saatlik AlphaTrend (1, 14) AL ile girilir, AlphaTrend SAT ile çıkılır. DOĞRULANMADI: ilk iki dönemde "
                 "kârlı oran %47–50, PF ~2,1; düşüş yılı 2026'daki son testte kârlı oran %29, PF 1,05 (başabaş). İzlemede."),
    rule_names=("1 saatlik AlphaTrend (1, 14) AL sinyali", "Günlük WaveTrend −40 altından yukarı kesti (son 5 gün)"),
    exit_text="AlphaTrend (1, 14) SAT sinyalinde (1 saatlik mum kapanışı)",
)

SYSTEMS = {
    "daily": {"spec": ACTIVE, "tf": "D", "research": _load("system_research.json")},
    "short": {"spec": SHORT, "tf": "2h", "research": _load("system_research_short.json")},
    "at1h": {"spec": AT1H, "tf": "1h", "research": _load("system_research_at1h.json")},
    "dip1h": {"spec": DIP1H, "tf": "1h", "research": _load("system_research_dip1h.json")},
}
RESEARCH_STATS: dict = SYSTEMS["daily"]["research"]
