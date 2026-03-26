#!/bin/bash
# Esegui ogni lunedì mattina per il digest settimanale dei circoli ARCI.
# Uso: ./run_weekly.sh
# Oppure pianifica con cron: 0 8 * * 1 /Users/francesconguyen/arci-monitor/run_weekly.sh

set -e
cd "$(dirname "$0")"

echo "=== ARCI Monitor — $(date '+%Y-%m-%d %H:%M') ==="

echo ""
echo "1/3 Scraping post Instagram..."
python3 scraper.py

echo ""
echo "2/3 Esportazione CSV..."
python3 export_csv.py

echo ""
echo "3/3 Estrazione eventi con Ollama..."
python3 extract_events.py

echo ""
echo "4/4 Generazione digest + calendario HTML..."
python3 report.py

TODAY=$(date '+%Y-%m-%d')
CAL_45="output/calendar_${TODAY}_4-5.html"
CAL_916="output/calendar_${TODAY}_9-16.html"
DIGEST="output/digest_${TODAY}.html"
CSV="data/posts_${TODAY}.csv"

echo ""
echo "=== Fatto! ==="
echo "  CSV:          $CSV"
echo "  Digest:       $DIGEST"
echo "  Calendario 4:5  → $CAL_45"
echo "  Calendario 9:16 → $CAL_916"
echo ""
echo "Apri i calendari per gli screenshot:"
open "$CAL_45" "$CAL_916" 2>/dev/null
