#!/usr/bin/env python3
"""
Converte il JSON grezzo prodotto da scraper.py in un CSV apribile con Excel/Numbers.
Usa il file più recente in data/ se non specificato.
"""

import csv
import json
import sys
import logging
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

COLUMNS = [
    "circle_name", "username", "date", "caption",
    "url", "likes", "comments", "is_video",
]


def load_config(path="config.json"):
    with open(path) as f:
        return json.load(f)


def find_latest_raw(data_dir):
    files = sorted(Path(data_dir).glob("posts_raw_*.json"), reverse=True)
    if not files:
        raise FileNotFoundError(f"Nessun file posts_raw_*.json in {data_dir}")
    return files[0]


def main(raw_path=None):
    config = load_config()
    data_dir = Path(config.get("data_dir", "data"))

    if raw_path is None:
        raw_path = find_latest_raw(data_dir)
    else:
        raw_path = Path(raw_path)

    with open(raw_path, encoding="utf-8") as f:
        posts = json.load(f)

    today = datetime.now().strftime("%Y-%m-%d")
    csv_path = data_dir / f"posts_{today}.csv"

    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for post in sorted(posts, key=lambda p: p["datetime"], reverse=True):
            writer.writerow(post)

    log.info(f"CSV salvato: {csv_path} ({len(posts)} righe)")
    return csv_path


if __name__ == "__main__":
    raw = sys.argv[1] if len(sys.argv) > 1 else None
    main(raw)
