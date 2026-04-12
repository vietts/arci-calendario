#!/usr/bin/env python3
"""
ARCI Monitor — interfaccia di controllo
Avvia con: python3 app.py
Apri: http://localhost:5055
"""

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request, send_file
import db

app = Flask(__name__)
BASE = Path(__file__).parent

MONTH_NAMES = {
    "01": "GEN", "02": "FEB", "03": "MAR", "04": "APR",
    "05": "MAG", "06": "GIU", "07": "LUG", "08": "AGO",
    "09": "SET", "10": "OTT", "11": "NOV", "12": "DIC",
}


def find_latest(pattern):
    files = sorted((BASE / "data").glob(pattern), reverse=True)
    return files[0] if files else None


def load_circles():
    try:
        with open(BASE / "config.json") as f:
            cfg = json.load(f)
        return [c["name"] for c in cfg.get("circles", [])]
    except Exception:
        return []


# ── API ──────────────────────────────────────────────────────────────────────

@app.get("/api/events")
def api_get_events():
    status = request.args.get("status")  # ?status=upcoming|posted|past
    db.auto_mark_past()
    return jsonify(db.get_events(status=status))


@app.put("/api/events/<int:event_id>")
def api_update_event(event_id):
    fields = request.get_json()
    allowed = {"title", "date", "time", "luogo", "circle_name", "description", "status"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    db.update_event(event_id, fields)
    return jsonify({"ok": True})


@app.post("/api/events/<int:event_id>/status")
def api_set_status(event_id):
    data = request.get_json()
    status = data.get("status")
    if status not in ("upcoming", "posted", "past"):
        return jsonify({"ok": False, "error": "status non valido"}), 400
    db.update_event(event_id, {"status": status})
    return jsonify({"ok": True})


@app.delete("/api/events/<int:event_id>")
def api_delete_event(event_id):
    db.delete_event(event_id)
    return jsonify({"ok": True})


@app.post("/api/events")
def api_add_event():
    ev = request.get_json()
    new_id = db.add_event(ev)
    return jsonify({"ok": True, "id": new_id})


@app.post("/api/generate")
def api_generate():
    try:
        # 1. Genera HTML
        r1 = subprocess.run(
            [sys.executable, "report.py"],
            capture_output=True, text=True, cwd=BASE
        )
        # 2. Genera PNG
        r2 = subprocess.run(
            [sys.executable, "screenshot.py"],
            capture_output=True, text=True, cwd=BASE
        )
        today = datetime.now().strftime("%Y-%m-%d")
        out = BASE / "output"
        paths = {}
        for ratio_slug in ("4-5", "9-16"):
            ratio_key = ratio_slug.replace("-", ":")
            slides = sorted(p for p in out.glob(f"calendar_{today}_{ratio_slug}_p*.html"))
            if slides:
                paths[ratio_key] = [f"output/{p.stem}.png" for p in slides]
                cta_html = out / f"calendar_{today}_{ratio_slug}_cta.html"
                if cta_html.exists():
                    paths[ratio_key].append(f"output/calendar_{today}_{ratio_slug}_cta.png")
        log = r1.stdout + r2.stdout
        return jsonify({"ok": True, "paths": paths, "log": log})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


def stream_script(script):
    """Esegue uno script e fa lo streaming dell'output riga per riga (Server-Sent Events)."""
    from flask import Response
    def generate():
        proc = subprocess.Popen(
            [sys.executable, "-u", script],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, cwd=BASE
        )
        for line in proc.stdout:
            yield f"data: {line.rstrip()}\n\n"
        proc.wait()
        status = "ok" if proc.returncode == 0 else "error"
        yield f"data: __DONE__{status}\n\n"
    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/scrape")
def api_scrape():
    return stream_script("scraper.py")


@app.post("/api/extract")
def api_extract():
    return stream_script("extract_events.py")


# ── API sincrone per N8N ────────────────────────────────────────────────────

@app.get("/api/health")
def api_health():
    """Health check per N8N — verifica che l'app e il DB siano raggiungibili."""
    try:
        db.init_db()
        return jsonify({"status": "ok", "timestamp": datetime.now().isoformat()})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.post("/api/scrape-sync")
def api_scrape_sync():
    """Scraping sincrono — usato da N8N al posto dello streaming SSE.
    Restituisce il path del file generato e il conteggio dei post."""
    try:
        result = subprocess.run(
            [sys.executable, "-u", "scraper.py"],
            capture_output=True, text=True, cwd=BASE, timeout=300,
        )
        if result.returncode != 0:
            return jsonify({
                "ok": False,
                "error": "scraper failed",
                "log": result.stdout + result.stderr,
            }), 500

        # Trova il file appena generato
        today = datetime.now().strftime("%Y-%m-%d")
        raw_path = BASE / "data" / f"posts_raw_{today}.json"
        post_count = 0
        if raw_path.exists():
            with open(raw_path) as f:
                posts = json.load(f)
                post_count = len(posts)

        return jsonify({
            "ok": True,
            "file": str(raw_path.relative_to(BASE)),
            "post_count": post_count,
            "log": result.stdout,
        })
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "timeout (5 min)"}), 504
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/ingest-posts")
def api_ingest_posts():
    """Ricevi post da N8N (es. da Apify) e salvali come posts_raw JSON.
    Questo endpoint sostituisce lo scraper quando i dati arrivano da fonte esterna.

    Body JSON atteso:
    {
      "posts": [
        {
          "caption": "...",
          "date": "YYYY-MM-DD",
          "datetime": "ISO8601",
          "url": "https://instagram.com/p/...",
          "likes": 0,
          "comments": 0,
          "image_url": "...",
          "is_video": false,
          "circle_name": "Cas'Aupa",
          "username": "casaupa"
        }
      ]
    }
    """
    data = request.get_json()
    if not data or "posts" not in data:
        return jsonify({"ok": False, "error": "campo 'posts' mancante"}), 400

    posts = data["posts"]
    if not posts:
        return jsonify({"ok": False, "error": "nessun post ricevuto"}), 400

    today = datetime.now().strftime("%Y-%m-%d")
    data_dir = BASE / "data"
    data_dir.mkdir(exist_ok=True)
    out_path = data_dir / f"posts_raw_{today}.json"

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(posts, f, ensure_ascii=False, indent=2)

    return jsonify({
        "ok": True,
        "file": str(out_path.relative_to(BASE)),
        "post_count": len(posts),
    })


@app.post("/api/extract-sync")
def api_extract_sync():
    """Estrazione eventi sincrona — usato da N8N."""
    try:
        result = subprocess.run(
            [sys.executable, "-u", "extract_events.py"],
            capture_output=True, text=True, cwd=BASE, timeout=600,
        )
        if result.returncode != 0:
            return jsonify({
                "ok": False,
                "error": "extraction failed",
                "log": result.stdout + result.stderr,
            }), 500

        db.auto_mark_past()
        events = db.get_events(status="upcoming")
        return jsonify({
            "ok": True,
            "event_count": len(events),
            "events": events,
            "log": result.stdout,
        })
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "timeout (10 min)"}), 504
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/generate-sync")
def api_generate_sync():
    """Genera calendario HTML + PNG — sincrono per N8N."""
    try:
        # 1. Genera HTML
        r1 = subprocess.run(
            [sys.executable, "report.py"],
            capture_output=True, text=True, cwd=BASE, timeout=120,
        )
        # 2. Genera PNG
        r2 = subprocess.run(
            [sys.executable, "screenshot.py"],
            capture_output=True, text=True, cwd=BASE, timeout=180,
        )

        today = datetime.now().strftime("%Y-%m-%d")
        out = BASE / "output"

        # Raccogli tutti i PNG generati
        pngs = sorted(
            p for p in out.glob(f"calendar_{today}_*.png")
            if "_p" in p.stem or "_cta" in p.stem
        )
        png_paths = [str(p.relative_to(BASE)) for p in pngs]

        success = r1.returncode == 0 and r2.returncode == 0
        return jsonify({
            "ok": success,
            "images": png_paths,
            "image_count": len(png_paths),
            "log": r1.stdout + r2.stdout,
        }), 200 if success else 500

    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "timeout"}), 504
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.get("/api/events/summary")
def api_events_summary():
    """Riepilogo eventi per notifiche N8N — conteggi + dettagli."""
    db.auto_mark_past()
    upcoming = db.get_events(status="upcoming")
    posted = db.get_events(status="posted")

    # Raggruppa per circolo
    by_circle = {}
    for ev in upcoming:
        c = ev.get("circle_name", "Altro")
        by_circle.setdefault(c, []).append(ev)

    # Eventi da revisionare: confidence "media"
    needs_review = [e for e in upcoming if e.get("confidence") == "media"]

    return jsonify({
        "upcoming_count": len(upcoming),
        "posted_count": len(posted),
        "needs_review_count": len(needs_review),
        "circles_count": len(by_circle),
        "by_circle": {k: len(v) for k, v in by_circle.items()},
        "upcoming": upcoming,
        "needs_review": needs_review,
    })


@app.get("/preview/<path:filename>")
def preview(filename):
    path = BASE / filename
    if not path.exists():
        return "File non trovato", 404
    return send_file(path)


@app.get("/download/<path:filename>")
def download(filename):
    path = BASE / filename
    if not path.exists():
        return "File non trovato", 404
    return send_file(path, mimetype="image/png")


@app.get("/api/images")
def api_images():
    """Restituisce la lista dei PNG generati, raggruppati per data."""
    out = BASE / "output"
    today = datetime.now().strftime("%Y-%m-%d")
    # Solo file paginati (_p1, _p2, _cta) — esclude i vecchi non-paginati
    pngs = sorted(p for p in out.glob(f"calendar_{today}_*.png")
                  if "_p" in p.stem or "_cta" in p.stem)
    return jsonify([
        {"name": p.name, "path": f"output/{p.name}"}
        for p in pngs
    ])


# ── UI ───────────────────────────────────────────────────────────────────────

@app.get("/")
def index():
    db.auto_mark_past()
    events = db.get_events(status="upcoming")
    circles = load_circles()
    return render_template_string(UI_TEMPLATE,
        events=json.dumps(events, ensure_ascii=False),
        circles=json.dumps(circles, ensure_ascii=False),
        month_names=json.dumps(MONTH_NAMES),
        today=datetime.now().strftime("%Y-%m-%d"),
    )


# ── TEMPLATE HTML ─────────────────────────────────────────────────────────────

UI_TEMPLATE = r"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ARCI Monitor — Controllo Calendario</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700;800&display=swap">
<style>
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

:root {
  --red:    #E30613;
  --black:  #1A1A1A;
  --bg:     #111111;
  --card:   #1E1E1E;
  --border: rgba(255,255,255,0.08);
  --muted:  rgba(255,255,255,0.35);
  --white:  #FFFFFF;
  --green:  #22C55E;
  --yellow: #F59E0B;
}

body {
  font-family: 'DM Sans', sans-serif;
  background: var(--bg);
  color: var(--white);
  min-height: 100vh;
  font-size: 14px;
}

/* ─ Header ─ */
.topbar {
  background: var(--red);
  padding: 0 32px;
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  position: sticky;
  top: 0;
  z-index: 100;
}
.topbar-left { display: flex; align-items: center; gap: 16px; }
.topbar-logo { font-size: 1.6rem; font-weight: 900; letter-spacing: -1px; color: white; }
.topbar-sep { width: 1px; height: 24px; background: rgba(255,255,255,0.3); }
.topbar-title { font-size: 0.8rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.1em; color: rgba(255,255,255,0.85); }
.topbar-right { display: flex; gap: 8px; align-items: center; }

/* ─ Buttons ─ */
.btn {
  border: none;
  border-radius: 8px;
  font-family: inherit;
  font-size: 0.78rem;
  font-weight: 700;
  cursor: pointer;
  padding: 8px 16px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: opacity .15s, transform .1s;
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.btn:hover { opacity: .85; }
.btn:active { transform: scale(.97); }
.btn-white  { background: white; color: var(--red); }
.btn-ghost  { background: rgba(255,255,255,0.15); color: white; }
.btn-red    { background: var(--red); color: white; }
.btn-green  { background: var(--green); color: white; }
.btn-danger { background: transparent; color: rgba(255,80,80,.7); border: 1px solid rgba(255,80,80,.3); padding: 5px 10px; font-size: 0.72rem; }
.btn-danger:hover { background: rgba(255,80,80,.1); opacity: 1; }
.btn:disabled { opacity: .4; cursor: not-allowed; }

/* ─ Layout ─ */
.main { max-width: 1100px; margin: 0 auto; padding: 28px 24px 60px; }

/* ─ Toolbar ─ */
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}
.toolbar-left { display: flex; gap: 8px; align-items: center; }
.event-count {
  font-size: 0.78rem;
  color: var(--muted);
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

/* ─ Log console ─ */
.log-box {
  background: #0a0a0a;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 16px;
  font-family: 'SF Mono', 'Fira Mono', monospace;
  font-size: 0.72rem;
  color: #7fff7f;
  max-height: 140px;
  overflow-y: auto;
  margin-bottom: 20px;
  white-space: pre-wrap;
  display: none;
}
.log-box.visible { display: block; }

/* ─ Events table ─ */
.events-list { display: flex; flex-direction: column; gap: 8px; }

.event-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 12px;
  display: grid;
  grid-template-columns: 68px 1fr auto;
  gap: 0;
  overflow: hidden;
  transition: border-color .2s;
}
.event-card:focus-within { border-color: rgba(227,6,19,.5); }
.event-card.dirty { border-color: var(--yellow); }

.event-date-col {
  background: rgba(227,6,19,.08);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  padding: 12px 6px;
  border-right: 1px solid var(--border);
  flex-shrink: 0;
}
.event-day  { font-size: 1.8rem; font-weight: 900; color: var(--red); line-height: 1; }
.event-mon  { font-size: 0.65rem; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: .1em; }

.event-body { padding: 12px 16px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }

.event-meta { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }

.event-actions { padding: 12px 12px 12px 0; display: flex; align-items: center; gap: 6px; flex-shrink: 0; }

/* ─ Inline fields ─ */
.field {
  background: rgba(255,255,255,0.05);
  border: 1px solid transparent;
  border-radius: 6px;
  color: var(--white);
  font-family: inherit;
  font-size: 0.8rem;
  padding: 4px 8px;
  outline: none;
  transition: border-color .15s, background .15s;
  width: 100%;
}
.field:focus { border-color: var(--red); background: rgba(255,255,255,0.08); }
.field.title-field { font-size: 0.95rem; font-weight: 700; }
.field.small { font-size: 0.75rem; color: var(--muted); }
.field-row { display: flex; gap: 8px; }
.field-wrap { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
.field-label { font-size: 0.62rem; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; color: rgba(255,255,255,0.25); padding-left: 2px; }
.field-wrap.narrow { flex: 0 0 110px; }
.field-wrap.xnarrow { flex: 0 0 80px; }

/* Circolo badge */
.post-link {
  font-size: 0.68rem;
  font-weight: 700;
  color: var(--muted);
  text-decoration: none;
  text-transform: uppercase;
  letter-spacing: .06em;
  transition: color .15s;
}
.post-link:hover { color: var(--white); }

.circle-tag {
  display: inline-block;
  background: rgba(227,6,19,.15);
  color: var(--red);
  border-radius: 4px;
  padding: 3px 8px;
  font-size: 0.68rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: .08em;
  flex-shrink: 0;
}

/* ─ Add event ─ */
.add-row {
  border: 1px dashed rgba(255,255,255,0.15);
  border-radius: 12px;
  padding: 14px 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  cursor: pointer;
  font-size: 0.78rem;
  font-weight: 700;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: .08em;
  transition: border-color .2s, color .2s;
}
.add-row:hover { border-color: var(--red); color: var(--red); }

/* ─ Preview section ─ */
.preview-section { margin-top: 32px; }
.preview-header { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }
.preview-title { font-size: 0.78rem; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); }
.preview-tabs { display: flex; gap: 6px; }
.tab-btn {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--muted);
  font-family: inherit;
  font-size: 0.75rem;
  font-weight: 700;
  cursor: pointer;
  padding: 5px 12px;
  transition: all .15s;
}
.tab-btn.active { background: var(--red); border-color: var(--red); color: white; }
.preview-frame-wrap {
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: hidden;
  background: #000;
  display: flex;
  justify-content: center;
  align-items: flex-start;
  min-height: 200px;
}
.preview-frame-wrap.empty {
  min-height: 160px;
  align-items: center;
  justify-content: center;
  color: var(--muted);
  font-size: 0.8rem;
}
iframe.preview-frame {
  border: none;
  transform-origin: top center;
  display: block;
}

/* ─ Toast ─ */
.toast {
  position: fixed;
  bottom: 24px;
  right: 24px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 18px;
  font-size: 0.82rem;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 8px;
  box-shadow: 0 8px 32px rgba(0,0,0,.4);
  z-index: 999;
  opacity: 0;
  transform: translateY(8px);
  transition: all .25s;
  pointer-events: none;
}
.toast.show { opacity: 1; transform: translateY(0); }
.toast.ok  { border-color: var(--green); }
.toast.err { border-color: var(--red); }

/* ─ Spinner ─ */
.spin { display: inline-block; animation: spin .7s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

/* ─ Status badge ─ */
.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border-radius: 4px;
  padding: 2px 8px;
  font-size: 0.65rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: .08em;
  flex-shrink: 0;
}
.status-upcoming { background: rgba(34,197,94,.15); color: #22C55E; }
.status-posted   { background: rgba(99,102,241,.15); color: #818CF8; }
.status-past     { background: rgba(255,255,255,.06); color: rgba(255,255,255,.3); }

/* ─ Filter tabs ─ */
.filter-tabs { display: flex; gap: 4px; }
.filter-tab {
  background: transparent;
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--muted);
  font-family: inherit;
  font-size: 0.72rem;
  font-weight: 700;
  cursor: pointer;
  padding: 5px 12px;
  transition: all .15s;
  text-transform: uppercase;
  letter-spacing: .06em;
}
.filter-tab.active { background: var(--card); border-color: rgba(255,255,255,.2); color: var(--white); }

/* ─ Empty state ─ */
.empty-state {
  text-align: center;
  padding: 60px 20px;
  color: var(--muted);
}
.empty-state p { font-size: 0.9rem; margin-top: 8px; }
</style>
</head>
<body>

<div class="topbar">
  <div class="topbar-left">
    <div class="topbar-logo">ARCI</div>
    <div class="topbar-sep"></div>
    <div class="topbar-title">Controllo Calendario · UD PN</div>
  </div>
  <div class="topbar-right">
    <button class="btn btn-ghost" id="btn-scrape">⬇ Scraping</button>
    <button class="btn btn-ghost" id="btn-extract">🤖 Estrai eventi</button>
    <button class="btn btn-white" id="btn-generate">▶ Genera grafica</button>
  </div>
</div>

<div class="main">
  <div class="log-box" id="log-box"></div>

  <div class="toolbar">
    <div class="toolbar-left">
      <div class="filter-tabs">
        <button class="filter-tab active" data-status="upcoming">Prossimi</button>
        <button class="filter-tab" data-status="posted">Postati</button>
        <button class="filter-tab" data-status="">Tutti</button>
      </div>
      <span class="event-count" id="event-count"></span>
    </div>
    <button class="btn btn-ghost" id="btn-add">+ Aggiungi evento</button>
  </div>

  <div class="events-list" id="events-list"></div>

  <div class="preview-section" id="preview-section" style="display:none">
    <div class="preview-header">
      <span class="preview-title">Anteprima</span>
      <div class="preview-tabs">
        <button class="tab-btn active" data-ratio="4:5">4:5</button>
        <button class="tab-btn" data-ratio="9:16">9:16</button>
      </div>
    </div>
    <div class="preview-frame-wrap" id="preview-frame-wrap"></div>
  </div>

  <div class="download-section" id="download-section" style="margin-top:28px;display:none">
    <div style="font-size:.78rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:rgba(255,255,255,.35);margin-bottom:12px">
      Scarica immagini PNG
    </div>
    <div id="download-list" style="display:flex;flex-wrap:wrap;gap:8px"></div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const MONTH = {{ month_names|safe }};
const CIRCLES = {{ circles|safe }};
let events = {{ events|safe }};
let previewPaths = {};
let activeRatio = '4:5';
let activeStatus = 'upcoming';

// ─ Render ─────────────────────────────────────────────────────────────────
function render() {
  const list = document.getElementById('events-list');
  const count = document.getElementById('event-count');
  count.textContent = `${events.length} event${events.length === 1 ? 'o' : 'i'}`;

  if (!events.length) {
    list.innerHTML = `<div class="empty-state">
      <div style="font-size:2rem">📅</div>
      <p>Nessun evento. Lancia lo scraping o aggiungi un evento manuale.</p>
    </div>`;
    return;
  }

  list.innerHTML = '';
  events.forEach((ev, i) => {
    const day  = ev.date ? ev.date.slice(8, 10) : '—';
    const mon  = ev.date ? (MONTH[ev.date.slice(5, 7)] || '') : '';
    const statusClass = `status-${ev.status || 'upcoming'}`;
    const statusLabel = {'upcoming':'Prossimo','posted':'Postato','past':'Passato'}[ev.status] || ev.status;
    const isPosted = ev.status === 'posted';
    const card = document.createElement('div');
    card.className = 'event-card';
    card.dataset.id = ev.id;
    card.innerHTML = `
      <div class="event-date-col">
        <div class="event-day">${day}</div>
        <div class="event-mon">${mon}</div>
      </div>
      <div class="event-body">
        <div class="event-meta">
          <span class="circle-tag">${esc(ev.circle_name || '')}</span>
          <span class="status-badge ${statusClass}">${statusLabel}</span>
          ${ev.post_url ? `<a class="post-link" href="${esc(ev.post_url)}" target="_blank" rel="noopener">↗ Post originale</a>` : ''}
        </div>
        <input class="field title-field" data-field="title" value="${esc(ev.title || '')}" placeholder="Titolo evento" ${isPosted ? 'disabled' : ''}>
        <div class="field-row">
          <div class="field-wrap xnarrow">
            <div class="field-label">Data</div>
            <input class="field small" type="date" data-field="date" value="${ev.date || ''}" ${isPosted ? 'disabled' : ''}>
          </div>
          <div class="field-wrap xnarrow">
            <div class="field-label">Ora</div>
            <input class="field small" data-field="time" value="${esc(ev.time || '')}" placeholder="es. 21:00" ${isPosted ? 'disabled' : ''}>
          </div>
          <div class="field-wrap">
            <div class="field-label">Luogo</div>
            <input class="field small" data-field="luogo" value="${esc(ev.luogo || '')}" placeholder="Nome spazio / indirizzo" ${isPosted ? 'disabled' : ''}>
          </div>
          <div class="field-wrap">
            <div class="field-label">Circolo</div>
            <input class="field small" list="circles-list" data-field="circle_name" value="${esc(ev.circle_name || '')}" placeholder="Circolo" ${isPosted ? 'disabled' : ''}>
          </div>
        </div>
        <div class="field-wrap">
          <div class="field-label">Note</div>
          <input class="field small" data-field="description" value="${esc(ev.description || '')}" placeholder="Descrizione breve (opzionale)" ${isPosted ? 'disabled' : ''}>
        </div>
      </div>
      <div class="event-actions">
        ${!isPosted ? `<button class="btn btn-green" style="font-size:.7rem;padding:6px 10px" data-action="posted" data-id="${ev.id}">✓ Postato</button>` : `<button class="btn btn-ghost" style="font-size:.7rem;padding:6px 10px;opacity:.5" data-action="unpost" data-id="${ev.id}">↩</button>`}
        <button class="btn btn-danger" data-action="delete" data-id="${ev.id}">✕</button>
      </div>`;

    // Live update → salva sul DB con debounce (input) + immediatamente su blur/change
    const saveField = (() => {
      const timers = {};
      return (field, value, immediate) => {
        clearTimeout(timers[field]);
        ev[field] = value;
        if (field === 'date') updateDateCol(card, value);
        const doSave = async () => {
          await fetch(`/api/events/${ev.id}`, {
            method: 'PUT',
            headers: {'Content-Type':'application/json'},
            body: JSON.stringify({[field]: value})
          });
          toast('Salvato ✓', 'ok');
        };
        if (immediate) doSave();
        else timers[field] = setTimeout(doSave, 600);
      };
    })();
    card.querySelectorAll('[data-field]').forEach(input => {
      input.addEventListener('input', e => saveField(e.target.dataset.field, e.target.value, false));
      input.addEventListener('change', e => saveField(e.target.dataset.field, e.target.value, true));
    });

    card.querySelector('[data-action="delete"]').addEventListener('click', async () => {
      if (!confirm('Eliminare questo evento?')) return;
      await fetch(`/api/events/${ev.id}`, { method: 'DELETE' });
      events.splice(i, 1);
      render();
      toast('Eliminato', 'ok');
    });

    const postedBtn = card.querySelector('[data-action="posted"]');
    if (postedBtn) postedBtn.addEventListener('click', async () => {
      await setStatus(ev.id, 'posted');
      await reloadEvents();
      toast('Segnato come postato ✓', 'ok');
    });

    const unpostBtn = card.querySelector('[data-action="unpost"]');
    if (unpostBtn) unpostBtn.addEventListener('click', async () => {
      await setStatus(ev.id, 'upcoming');
      await reloadEvents();
      toast('Rimosso da postati', 'ok');
    });

    list.appendChild(card);
  });

  if (!document.getElementById('circles-list')) {
    const dl = document.createElement('datalist');
    dl.id = 'circles-list';
    CIRCLES.forEach(c => { const o = document.createElement('option'); o.value = c; dl.appendChild(o); });
    document.body.appendChild(dl);
  }
}

function updateDateCol(card, dateStr) {
  card.querySelector('.event-day').textContent = dateStr ? dateStr.slice(8, 10) : '—';
  card.querySelector('.event-mon').textContent = dateStr ? (MONTH[dateStr.slice(5, 7)] || '') : '';
}

function esc(s) { return String(s).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;'); }

async function setStatus(id, status) {
  await fetch(`/api/events/${id}/status`, {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({status})
  });
}

async function reloadEvents() {
  const url = activeStatus ? `/api/events?status=${activeStatus}` : '/api/events';
  const data = await fetch(url).then(r => r.json());
  events = data;
  render();
}

// ─ Filter tabs ─────────────────────────────────────────────────────────────
document.querySelectorAll('.filter-tab').forEach(tab => {
  tab.addEventListener('click', async () => {
    document.querySelectorAll('.filter-tab').forEach(t => t.classList.remove('active'));
    tab.classList.add('active');
    activeStatus = tab.dataset.status;
    await reloadEvents();
  });
});

// ─ Add event ───────────────────────────────────────────────────────────────
document.getElementById('btn-add').addEventListener('click', async () => {
  const res = await fetch('/api/events', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ title: '', date: new Date().toISOString().slice(0,10), circle_name: '', status: 'upcoming', confidence: 'manuale' })
  });
  const data = await res.json();
  await reloadEvents();
  setTimeout(() => {
    const cards = document.querySelectorAll('.event-card');
    if (cards.length) cards[cards.length-1].querySelector('.title-field')?.focus();
  }, 50);
});

// ─ Stream helper ───────────────────────────────────────────────────────────
function runStream(endpoint, btnEl, labelIdle, labelRunning, onDone) {
  btnEl.disabled = true;
  btnEl.innerHTML = `<span class="spin">⟳</span> ${labelRunning}`;
  showLog('');

  // POST per avviare, poi SSE in GET — usiamo fetch con ReadableStream
  fetch(endpoint, { method: 'POST' })
    .then(res => {
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';

      function read() {
        reader.read().then(({ done, value }) => {
          if (done) return;
          buf += decoder.decode(value, { stream: true });
          const lines = buf.split('\n');
          buf = lines.pop();
          lines.forEach(line => {
            if (!line.startsWith('data: ')) return;
            const text = line.slice(6);
            if (text.startsWith('__DONE__')) {
              const ok = text === '__DONE__ok';
              btnEl.disabled = false;
              btnEl.innerHTML = labelIdle;
              toast(ok ? `${labelIdle} completato ✓` : 'Errore', ok ? 'ok' : 'err');
              if (ok && onDone) onDone();
            } else {
              appendLog(text);
            }
          });
          read();
        });
      }
      read();
    })
    .catch(e => {
      appendLog(e.toString());
      btnEl.disabled = false;
      btnEl.innerHTML = labelIdle;
      toast('Errore di connessione', 'err');
    });
}

// ─ Scrape ──────────────────────────────────────────────────────────────────
document.getElementById('btn-scrape').addEventListener('click', function() {
  runStream('/api/scrape', this, '⬇ Scraping', 'Scraping…', null);
});

// ─ Extract ─────────────────────────────────────────────────────────────────
document.getElementById('btn-extract').addEventListener('click', function() {
  runStream('/api/extract', this, '🤖 Estrai eventi', 'Estrazione…', () => {
    fetch('/api/events').then(r => r.json()).then(data => {
      events = data;
      render();
      toast(`${events.length} eventi estratti ✓`, 'ok');
    });
  });
});

// ─ Generate ────────────────────────────────────────────────────────────────
document.getElementById('btn-generate').addEventListener('click', async function() {
  this.disabled = true;
  this.innerHTML = '<span class="spin">⟳</span> Generazione…';
  try {
    const res = await fetch('/api/generate', { method: 'POST' });
    const data = await res.json();
    if (data.ok) {
      previewPaths = data.paths;
      showPreview(activeRatio);
      loadDownloads();
      toast('Grafica generata ✓', 'ok');
    } else {
      toast('Errore generazione', 'err');
    }
  } catch(e) { toast('Errore', 'err'); }
  finally { this.disabled = false; this.innerHTML = '▶ Genera grafica'; }
});

// ─ Preview ─────────────────────────────────────────────────────────────────
let previewSlideIdx = 0;

function showPreview(ratio) {
  activeRatio = ratio;
  const slides = previewPaths[ratio];
  if (!slides || !slides.length) return;
  previewSlideIdx = Math.min(previewSlideIdx, slides.length - 1);

  const section = document.getElementById('preview-section');
  const wrap = document.getElementById('preview-frame-wrap');
  section.style.display = '';

  const is916 = ratio === '9:16';
  const srcW  = 1080;
  const srcH  = is916 ? 1920 : 1350;
  const scale = is916 ? 0.28 : 0.40;
  const displayH = Math.round(srcH * scale);

  const navHtml = slides.length > 1 ? `
    <div style="display:flex;gap:8px;align-items:center;justify-content:center;padding:10px;background:#111">
      <button onclick="changeSlide(-1)" style="background:rgba(255,255,255,.1);border:none;color:white;padding:4px 12px;border-radius:4px;cursor:pointer;font-size:1rem">‹</button>
      <span style="color:rgba(255,255,255,.5);font-size:.75rem;font-family:monospace">${previewSlideIdx+1} / ${slides.length}</span>
      <button onclick="changeSlide(1)"  style="background:rgba(255,255,255,.1);border:none;color:white;padding:4px 12px;border-radius:4px;cursor:pointer;font-size:1rem">›</button>
    </div>` : '';

  wrap.style.height = (displayH + (slides.length > 1 ? 44 : 0)) + 'px';
  wrap.innerHTML = `
    <div style="width:${Math.round(srcW*scale)}px">
      <iframe class="preview-frame" src="/preview/${slides[previewSlideIdx]}"
        width="${srcW}" height="${srcH}"
        style="transform:scale(${scale});transform-origin:top left;width:${srcW}px;height:${srcH}px;display:block"></iframe>
      ${navHtml}
    </div>`;

  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.ratio === ratio));
}

function changeSlide(dir) {
  const slides = previewPaths[activeRatio] || [];
  previewSlideIdx = (previewSlideIdx + dir + slides.length) % slides.length;
  showPreview(activeRatio);
}

document.querySelectorAll('.tab-btn').forEach(b => {
  b.addEventListener('click', () => showPreview(b.dataset.ratio));
});

// ─ Log ────────────────────────────────────────────────────────────────────
function showLog(text) {
  const box = document.getElementById('log-box');
  box.textContent = text;
  box.classList.toggle('visible', !!text);
  box.scrollTop = box.scrollHeight;
}
function appendLog(line) {
  const box = document.getElementById('log-box');
  box.classList.add('visible');
  box.textContent += line + '\n';
  box.scrollTop = box.scrollHeight;
}

// ─ Toast ──────────────────────────────────────────────────────────────────
let toastTimer;
function toast(msg, type = 'ok') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = `toast show ${type}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 3000);
}

// ─ Download images ────────────────────────────────────────────────────────
async function loadDownloads() {
  const imgs = await fetch('/api/images').then(r => r.json());
  const section = document.getElementById('download-section');
  const list = document.getElementById('download-list');
  if (!imgs.length) { section.style.display = 'none'; return; }

  section.style.display = '';
  list.innerHTML = '';
  imgs.forEach(img => {
    const label = img.name
      .replace(/^calendar_\d{4}-\d{2}-\d{2}_/, '')
      .replace('.png', '')
      .replace('4-5', '4:5')
      .replace('9-16', '9:16')
      .replace(/_p(\d+)/, ' slide $1')
      .replace('_cta', ' CTA');
    const btn = document.createElement('a');
    btn.href = `/download/${img.path}`;
    btn.target = "_blank";
    btn.download = img.name;
    btn.className = 'btn btn-ghost';
    btn.style.cssText = 'text-decoration:none;font-size:.72rem';
    btn.innerHTML = `⬇ ${label}`;
    list.appendChild(btn);
  });
}

// ─ Init ───────────────────────────────────────────────────────────────────
render();
loadDownloads();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    import os
    os.chdir(BASE)
    print("ARCI Monitor → http://localhost:5055")
    app.run(host="0.0.0.0", port=5055, debug=False)
