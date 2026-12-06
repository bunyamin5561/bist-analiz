# BIST Analiz

BIST şirketleri için bilanço analizi, kâr tahmini ve değerleme aracı (Windows masaüstü, Python + PySide6).

> Analiz aracıdır; yatırım tavsiyesi değildir.

## Çalıştırma

- **Web arayüzü:** `BIST Analiz Web.bat` (masaüstünde kısayolu var). Tarayıcıda http://127.0.0.1:8765 açılır; açık kalan küçük pencere sunucudur, kapatınca program kapanır.
- **Masaüstü penceresi:** `BIST Analiz.bat`.

Verileri güncellemek için arayüzdeki **Verileri güncelle** düğmesini veya komut satırını kullanın:

```powershell
$env:PYTHONPATH = "."; .\.venv\Scripts\python -m bist_analiz.data.sync            # tüm şirketler
$env:PYTHONPATH = "."; .\.venv\Scripts\python -m bist_analiz.data.sync THYAO ASELS # seçili şirketler
```

Veri kaynağı İş Yatırım'ın sitesidir (resmi API değil). Bankalar ve sigortalar şimdilik atlanır.
İlk açılışta veya sanal ortam çalışmıyorsa gerekli kütüphaneleri kendisi kurar.

"CSV içe aktar…" ile `sample_data/ornek_sirket.csv` dosyasını yükleyin (kurgusal şirket).

## ◆ AlphaTrend en iyi ayar → tarama → Telegram bildirimi

Portföy Takip (Android) uygulamasındaki akışın aynısı; hesap telefondaki kodla birebir aynı sonucu verir
(`bist_analiz/core/at_best.py`, veri Yahoo: günlük 10 yıl, saatlik 730 gün).

- **Grafik → ◆ AlphaTrend ayarı** (sağ panel): **🔍 En iyi ayarı bul** 448 ayarı dener
  (1S/2S/4S/G × çarpan 0,5–3 × periyot 5–28 × MFI/RSI; saatlik verinin başladığı tarihten bugüne, sinyalden sonraki mumun
  açılışında işlem, komisyon 0, skor = işlem cezalı getiri ya da risk). Satıra tıklayınca ayar uygulanır, **📌 Sabitle**
  hisseye kaydeder, **🔔** Telegram bildirimini açar. Sabit ayarlı hisse açılınca ayar ve periyot kendiliğinden uygulanır.
- **📡 AlphaTrend tarama** (http://127.0.0.1:8765/at): portföy (izleme listesi) / tüm hisseler / sabitler; her hisse
  için 📌 sabit ayar ya da ★ en iyi ayarla son AL/SAT sinyali. Filtre, sıralama, toplu 🔔 aç/kapat.
  En iyi ayarlar `~/.bist_analiz/at_best.json`'da 30 gün saklanır.
- **Bildirim:** sabit ayarlar `alerts/at_pins.json`'a yazılır ve **kendiliğinden GitHub'a gönderilir** (git push).
  GitHub Actions (`.github/workflows/telegram-alert.yml`) seans boyunca 15 dakikada bir 🔔 açık hisselerin kapanmış
  mumlarına bakar; yeni AL/SAT sinyalini Telegram'a yollar (bilgisayar kapalıyken de). Kod: `bist_analiz/alert.py`.
  Gerekli GitHub secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

## Grafik ve ★ BIST Momentum Sistemi

Grafik sayfası: ana sayfada hisse adına tıklayın ya da http://127.0.0.1:8765/chart?s=THYAO

- **★ BIST Sistemleri** (İndikatörler menüsü, varsayılan açık): **G** grafikte günlük sistem, **2s** grafikte kısa vade
  sistemi. Geçmiş GİR/ÇIK işlemleri, stop/hedef çizgileri, açık işlemin seviyeleri, son mumun şart listesi ve
  **Sistem backtest** penceresi. Yalnızca likit 200 hissede sinyal verir; aksi hâlde uyarı gösterir.
- **📡 Sistem tarayıcı** (sağ panel → Tara): likit 200 hisseyi iki sistemle tarar, GİR sinyallerini ve açık işlemleri
  listeler (~3 dk). Sunucu 18:20'den sonra ve işlem saatlerinde saatte bir kendiliğinden tarar.
  **🔔 Bildirim**: yeni sinyalde Windows bildirimi + ses (grafik sayfası açıkken).
- Kurallar: `bist_analiz/core/system_active.py`. Araştırma ve sonuçlar: `research/RAPOR.md`.
- Likit 200 listesini yenilemek (ayda bir önerilir; önce tüm fiyatları güncelleyip sonra listeyi hesaplar):

```powershell
$env:PYTHONPATH = "."; .\.venv\Scripts\python -m research.fetch_universe --top 200 --out universe200.json; .\.venv\Scripts\python -m research.update_liquidity
```

## Test

```powershell
$env:PYTHONPATH = "."; .\.venv\Scripts\python -m pytest -q
```

## Yapı

| Yol | İçerik |
| --- | --- |
| `bist_analiz/core/statements.py` | Normalize tablo şeması, TTM, kümülatif → çeyreklik |
| `bist_analiz/core/ratios.py` | Rasyolar, Piotroski F-Score |
| `bist_analiz/core/forecast.py` | Sürücü bazlı tahmin, senaryolar |
| `bist_analiz/core/valuation/` | DCF + WACC + duyarlılık, çarpanlar, banka (PD/DD, kalıntı gelir) |
| `bist_analiz/data/` | SQLite, CSV içe aktarma, TCMB EVDS istemcisi |
| `bist_analiz/ui/` | PySide6 arayüz |

## Veri kuralları

- Tüm tutarlar ve hisse adedi aynı ölçekte olmalı (ör. milyon TL ve milyon adet).
- CSV çeyreklik veri bekler. KAP'taki yıl içi kümülatif veri için `load_csv(path, cumulative=True)` kullanın.
- `capex` pozitif sayı girilir.
- EVDS için `EVDS_API_KEY` ortam değişkenini tanımlayın (`.env.example`).
