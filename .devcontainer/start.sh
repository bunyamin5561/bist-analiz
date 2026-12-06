#!/usr/bin/env bash
# Codespace her başladığında BIST Analiz sunucusunu arka planda başlatır (zaten çalışıyorsa dokunmaz).
cd "$(dirname "$0")/.." || exit 1
if curl -s -o /dev/null http://127.0.0.1:8765/; then
  echo "BIST Analiz zaten çalışıyor"
  exit 0
fi
PYTHONPATH=. nohup python -m bist_analiz.web.server --no-browser > /tmp/bist_analiz.log 2>&1 &
disown
echo "BIST Analiz başlatıldı: Ports sekmesinde 8765 (log: /tmp/bist_analiz.log)"
