# BIST Analiz · Codespaces

Program kendiliğinden başlar ve yeni sekmede açılır. Açılmazsa:

1. Alttaki panelde **PORTS** (Bağlantı noktaları) sekmesine geç.
2. **8765 · BIST Analiz** satırındaki 🌐 (Open in Browser) simgesine tıkla.

Sayfa açılmıyorsa programı elle başlat: alttaki **TERMINAL** sekmesine şunu yaz:

```bash
bash .devcontainer/start.sh
```

İlk açılışta veritabanı boştur: arayüzde **Verileri güncelle** düğmesine bas (bir kez, biraz sürer).

- Adres yalnızca senin GitHub hesabınla açılır (port "Private" kalsın, "Public" yapma).
- 📌 / 🔔 değişiklikleri doğrudan GitHub'a gider; Telegram bildirimleri aynen çalışır.
- Codespace 30 dk kullanılmazsa durur; https://github.com/codespaces adresinden yeniden açılır, veriler kalır.
