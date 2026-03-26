#!/usr/bin/env python3
"""
Genera due output:
  1. digest HTML con tutti i post della settimana
  2. calendario HTML (4:5 e 9:16) con gli eventi estratti — per screenshot Instagram
"""

import base64
import json
import sys
import logging
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
import db

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

MONTH_NAMES = {
    "01": "GEN", "02": "FEB", "03": "MAR", "04": "APR",
    "05": "MAG", "06": "GIU", "07": "LUG", "08": "AGO",
    "09": "SET", "10": "OTT", "11": "NOV", "12": "DIC",
}

# ── Configurazioni formato ─────────────────────────────────────────────────
# Soglie minime leggibilità Instagram: titolo ≥28px, testo secondario ≥18px.
# fs_logo_tag = font "ARCI" fallback se il logo non carica
FORMATS = {
    "4:5": {
        "width": 1080, "height": 1350,
        "pad_x": 64,   "pad_y": 32,
        "header_h": 148, "footer_h": 68,
        "event_py": 20,  "date_col_w": 82,
        "fs_logo_tag": 48, "fs_fed": 28,
        "fs_label": 20,    "fs_week": 17,
        "fs_day": 54,      "fs_month": 17,
        "fs_circle": 17,   "fs_time": 17,
        "fs_title": 30,    "fs_desc": 20,
        "fs_footer": 17,
        "max_events": 7,
    },
    "9:16": {
        "width": 1080, "height": 1920,
        "pad_x": 72,   "pad_y": 44,
        "header_h": 196, "footer_h": 88,
        "event_py": 30,  "date_col_w": 98,
        "fs_logo_tag": 60, "fs_fed": 34,
        "fs_label": 24,    "fs_week": 21,
        "fs_day": 66,      "fs_month": 21,
        "fs_circle": 21,   "fs_time": 21,
        "fs_title": 38,    "fs_desc": 24,
        "fs_footer": 20,
        "max_events": 10,
    },
}


def load_config(path="config.json"):
    with open(path) as f:
        return json.load(f)


def find_latest(data_dir, pattern):
    files = sorted(Path(data_dir).glob(pattern), reverse=True)
    if not files:
        raise FileNotFoundError(f"Nessun file {pattern} in {data_dir}")
    return files[0]


def load_logo_b64(logo_path):
    """Legge il logo e lo restituisce come stringa base64 da incorporare inline."""
    path = Path(logo_path)
    if not path.exists():
        return None
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


CTA_FORMATS = {
    "4:5": {
        "width": 1080, "height": 1350,
        "pad_x": 64, "header_h": 148,
        "fs_fed": 28, "fs_label": 20,
        "fs_cta": 58, "fs_sub": 22,
        "badge_h": 56, "badge_gap": 24,
        "title_w": 88, "center_gap": 0,
        "bottom_pad": 72, "cta_gap": 20,
    },
    "9:16": {
        "width": 1080, "height": 1920,
        "pad_x": 72, "header_h": 196,
        "fs_fed": 34, "fs_label": 24,
        "fs_cta": 72, "fs_sub": 28,
        "badge_h": 72, "badge_gap": 32,
        "title_w": 92, "center_gap": 0,
        "bottom_pad": 96, "cta_gap": 28,
    },
}


def generate_cta_slides(output_dir: Path, today_str: str, logo_b64: str, env) -> dict:
    """Genera la slide CTA tessera ARCI per ogni formato."""
    assets = Path("assets/tessera")
    required = ["bg-new.jpg", "title.png", "download-app-store.png", "download-google-play.png"]
    for f in required:
        if not (assets / f).exists():
            log.warning(f"Asset CTA mancante: {f} — slide CTA non generata")
            return {}

    def b64(filename):
        with open(assets / filename, "rb") as fh:
            return base64.b64encode(fh.read()).decode()

    bg_b64        = b64("bg-new.jpg")
    title_b64     = b64("title.png")
    appstore_b64  = b64("download-app-store.png")
    googleplay_b64 = b64("download-google-play.png")

    template = env.get_template("cta.html.j2")
    paths = {}

    for ratio, dims in CTA_FORMATS.items():
        slug = ratio.replace(":", "-")
        html = template.render(
            logo_b64=logo_b64,
            bg_b64=bg_b64,
            title_b64=title_b64,
            appstore_b64=appstore_b64,
            googleplay_b64=googleplay_b64,
            **dims,
        )
        path = output_dir / f"calendar_{today_str}_{slug}_cta.html"
        path.write_text(html, encoding="utf-8")
        paths[ratio] = path
        log.info(f"Slide CTA {ratio}: {path}")

    return paths


def main(raw_path=None, events_path=None):
    config = load_config()
    data_dir = Path(config.get("data_dir", "data"))
    output_dir = Path(config.get("output_dir", "output"))
    output_dir.mkdir(exist_ok=True)

    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    week_label = today.strftime("%-d %b").upper() + " " + today.strftime("%Y")

    env = Environment(loader=FileSystemLoader("templates"))

    # ── 1. Digest post ────────────────────────────────────────────────────
    if raw_path is None:
        raw_path = find_latest(data_dir, "posts_raw_*.json")
    with open(raw_path, encoding="utf-8") as f:
        posts = json.load(f)

    posts_sorted = sorted(posts, key=lambda p: p["datetime"], reverse=True)
    circles_summary = {}
    for p in posts_sorted:
        key = p["username"]
        if key not in circles_summary:
            circles_summary[key] = {"name": p["circle_name"], "count": 0}
        circles_summary[key]["count"] += 1

    digest_html = env.get_template("digest.html.j2").render(
        posts=posts_sorted,
        circles_summary=circles_summary,
        generated_on=today_str,
        days_back=config.get("days_back", 7),
        total_posts=len(posts_sorted),
        total_circles=len(circles_summary),
    )
    digest_path = output_dir / f"digest_{today_str}.html"
    digest_path.write_text(digest_html, encoding="utf-8")
    log.info(f"Digest:    {digest_path}")

    # ── 2. Calendario eventi (4:5 e 9:16) ────────────────────────────────
    # Legge dal DB gli eventi upcoming; fallback al JSON se il DB è vuoto
    db.auto_mark_past()
    events = db.get_events(status="upcoming")
    if not events:
        try:
            if events_path is None:
                events_path = find_latest(data_dir, "events_*.json")
            with open(events_path, encoding="utf-8") as f:
                events = json.load(f)
            log.warning("DB vuoto — uso fallback JSON")
        except FileNotFoundError:
            log.warning("Nessun evento trovato — calendario vuoto. Lancia prima extract_events.py")

    circles_count = len({e["circle_name"] for e in events})

    # Logo inline base64 — funziona ovunque (browser locale, VPS, ecc.)
    logo_b64 = load_logo_b64("assets/logo_arci_white_bg.png") or load_logo_b64("assets/logo_arci.png") or ""

    calendar_template = env.get_template("calendar.html.j2")
    calendar_paths = {}

    for ratio, dims in FORMATS.items():
        max_ev = dims.pop("max_events")
        slug = ratio.replace(":", "-")

        # Rimuovi slide obsolete di oggi prima di rigenerare
        for old in output_dir.glob(f"calendar_{today_str}_{slug}_p*.html"):
            old.unlink()
        for old in output_dir.glob(f"calendar_{today_str}_{slug}_p*.png"):
            old.unlink()

        # Suddividi eventi in pagine
        chunks = [events[i:i + max_ev] for i in range(0, max(len(events), 1), max_ev)]
        total_pages = len(chunks)
        paths_for_ratio = []

        for page_num, chunk in enumerate(chunks, 1):
            html = calendar_template.render(
                events=chunk,
                week_label=week_label,
                month_names=MONTH_NAMES,
                circles_count=circles_count,
                total_events=len(events),
                logo_b64=logo_b64,
                page_num=page_num,
                total_pages=total_pages,
                **dims,
            )
            path = output_dir / f"calendar_{today_str}_{slug}_p{page_num}.html"
            path.write_text(html, encoding="utf-8")
            paths_for_ratio.append(path)
            log.info(f"Calendario {ratio} p{page_num}/{total_pages}: {path}")

        calendar_paths[ratio] = paths_for_ratio
        dims["max_events"] = max_ev  # ripristina per eventuali chiamate successive

    # ── 3. Slide CTA tessera ──────────────────────────────────────────────
    generate_cta_slides(output_dir, today_str, logo_b64, env)

    return digest_path, calendar_paths


if __name__ == "__main__":
    raw = sys.argv[1] if len(sys.argv) > 1 else None
    main(raw)
