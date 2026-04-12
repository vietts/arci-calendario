#!/usr/bin/env python3
"""
Converte i file HTML del calendario in PNG usando browserless/chrome (Docker).
Fallback su Playwright locale se browserless non è disponibile.

Uso: python3 screenshot.py [data]   # data opzionale: YYYY-MM-DD (default: oggi)
"""

import os
import sys
import logging
import base64
from datetime import datetime
from pathlib import Path

import requests

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

BROWSERLESS_URL = os.environ.get("BROWSERLESS_URL", "http://localhost:3000")

FORMATS = {
    "4-5":  {"width": 1080, "height": 1350},
    "9-16": {"width": 1080, "height": 1920},
}


def screenshot_with_browserless(html: str, width: int, height: int) -> bytes:
    """Usa browserless/chromium per convertire HTML in PNG (API v2)."""
    resp = requests.post(
        f"{BROWSERLESS_URL}/chromium/screenshot",
        json={
            "html": html,
            "options": {
                "type": "png",
                "clip": {"x": 0, "y": 0, "width": width, "height": height},
            },
            "viewport": {"width": width, "height": height, "deviceScaleFactor": 1},
            "gotoOptions": {"waitUntil": "networkidle2"},
        },
        timeout=60,
    )
    resp.raise_for_status()
    return resp.content


def screenshot_with_playwright(html_path: Path, width: int, height: int) -> bytes:
    """Fallback: usa Playwright locale."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto(f"file://{html_path.resolve()}")
        page.wait_for_load_state("networkidle")
        try:
            page.wait_for_function("document.fonts.ready", timeout=3000)
        except Exception:
            pass
        png = page.screenshot(clip={"x": 0, "y": 0, "width": width, "height": height})
        browser.close()
    return png


def browserless_available() -> bool:
    try:
        r = requests.get(f"{BROWSERLESS_URL}/json/version", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


def screenshot_calendars(date_str: str = None) -> list:
    if date_str is None:
        date_str = datetime.now().strftime("%Y-%m-%d")

    output_dir = Path(__file__).parent / "output"
    results = []

    use_browserless = browserless_available()
    log.info(f"Backend: {'browserless/chrome' if use_browserless else 'Playwright locale'}")

    for ratio, dims in FORMATS.items():
        html_files = sorted(output_dir.glob(f"calendar_{date_str}_{ratio}_p*.html"))
        cta = output_dir / f"calendar_{date_str}_{ratio}_cta.html"
        if cta.exists():
            html_files.append(cta)

        if not html_files:
            log.warning(f"Nessun file calendar_{date_str}_{ratio}_p*.html trovato")
            continue

        for html_path in html_files:
            png_path = html_path.with_suffix(".png")
            try:
                if use_browserless:
                    html = html_path.read_text(encoding="utf-8")
                    png_bytes = screenshot_with_browserless(html, dims["width"], dims["height"])
                else:
                    png_bytes = screenshot_with_playwright(html_path, dims["width"], dims["height"])

                png_path.write_bytes(png_bytes)
                log.info(f"  ✓ {ratio} → {png_path.name} ({dims['width']}×{dims['height']})")
                results.append(png_path)
            except Exception as e:
                log.error(f"  ✗ {html_path.name}: {e}")

    return results


if __name__ == "__main__":
    date_arg = sys.argv[1] if len(sys.argv) > 1 else None
    paths = screenshot_calendars(date_arg)
    if paths:
        log.info(f"\n{len(paths)} immagini generate:")
        for p in paths:
            log.info(f"  {p}")
    else:
        log.error("Nessuna immagine generata.")
        sys.exit(1)
