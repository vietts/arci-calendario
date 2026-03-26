#!/bin/bash
# Esegui pipeline completa sul Mac e sincronizza i risultati sul VPS.
# Cron Mac (launchd): ogni lunedì alle 8:00

set -e
cd "$(dirname "$0")"

VPS="root@178.104.93.82"
VPS_DIR="/root/arci-monitor"

echo "=== ARCI Monitor — $(date '+%Y-%m-%d %H:%M') ==="

echo "1/3 Scraping Instagram…"
python3 scraper.py

echo "2/3 Estrazione eventi (Groq)…"
python3 extract_events.py

echo "3/4 Generazione calendari…"
python3 report.py

echo "4/4 Screenshot PNG…"
python3 screenshot.py

echo "Sync → VPS…"
rsync -az --exclude='__pycache__' --exclude='*.pyc' \
  *.py *.json templates/ assets/ "$VPS:$VPS_DIR/"
rsync -az data/ "$VPS:$VPS_DIR/data/"
rsync -az output/ "$VPS:$VPS_DIR/output/"

echo "=== Fatto — $(date '+%H:%M') ==="
