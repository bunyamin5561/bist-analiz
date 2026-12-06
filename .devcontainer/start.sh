#!/usr/bin/env bash
# Codespace her başladığında BIST Analiz sunucusunu arka planda başlatır (zaten çalışıyorsa dokunmaz).
# setsid: postStartCommand bitince Codespaces'in süreç grubunu kapatması sunucuyu öldürmesin.
cd "$(dirname "$0")/.." || exit 1
if curl -s -o /dev/null http://127.0.0.1:8765/; then
  echo "BIST Analiz zaten çalışıyor"
  exit 0
fi
PYTHONPATH=. setsid nohup python -m bist_analiz.web.server --no-browser > /tmp/bist_analiz.log 2>&1 < /dev/null &
sleep 3
if curl -s -o /dev/null http://127.0.0.1:8765/; then
  echo "BIST Analiz başlatıldı: Bağlantı Noktaları (Ports) sekmesinde 8765"
else
  echo "BIST Analiz başlamadı, log:"; cat /tmp/bist_analiz.log
fi
