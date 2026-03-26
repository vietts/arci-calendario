#!/usr/bin/env python3
"""
Estrae eventi strutturati dalle caption dei post Instagram usando Ollama (locale, gratuito).
Input:  data/posts_raw_YYYY-MM-DD.json
Output: data/events_YYYY-MM-DD.json
"""

import json
import logging
import re
import sys
import time
from datetime import datetime, date
from pathlib import Path

import requests
import db

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

OLLAMA_URL  = "http://localhost:11434/api/generate"
GROQ_URL    = "https://api.groq.com/openai/v1/chat/completions"

PROMPT_TEMPLATE = """Sei un assistente preciso che estrae dati strutturati da post Instagram di circoli culturali italiani.

Analizza la caption qui sotto e rispondi SOLO con JSON valido, senza testo aggiuntivo.

REGOLE STRICT:
1. Rispondi {{"is_event": false}} se la caption è: un recap/foto passata, un comunicato senza data, una richiesta di informazioni, un post su tessere/iscrizioni, o qualsiasi cosa che NON annunci un evento futuro specifico.
2. Per ogni evento trovato compila TUTTI i campi. Se un campo non è esplicitamente presente nel testo, metti null — NON inventare date, orari o luoghi.
3. Il campo "confidence" vale:
   - "alta"  = nome evento + data + ora tutti presenti nella caption
   - "media" = nome evento + data presenti, ora assente
   - "bassa" = manca la data O il nome è generico (es. "una serata", "nuovo appuntamento") — questi eventi verranno scartati
4. "title" deve essere il NOME SPECIFICO dell'evento come scritto nella caption (concerto, spettacolo, laboratorio, ecc.). Se non c'è un nome specifico, metti null.
5. "date_str" SOLO se la data è esplicitamente scritta nella caption. Anno di riferimento se mancante: {year}.
6. UNA SERATA = UN EVENTO. Se la caption descrive una serata con più slot orari o momenti diversi (es. "ore 19 aperitivo, ore 21 concerto"), è comunque UN SOLO evento: usa il titolo principale e l'ora del primo slot. Non spezzare mai una serata in più eventi separati.

Schema risposta se è un evento:
{{
  "is_event": true,
  "events": [
    {{
      "title": "nome specifico dell'evento o null",
      "date_str": "GG/MM/YYYY oppure null",
      "time_str": "HH:MM oppure null",
      "luogo": "nome del luogo/spazio oppure null",
      "description": "max 90 caratteri di descrizione, oppure null",
      "confidence": "alta|media|bassa"
    }}
  ]
}}

Schema risposta se NON è un evento:
{{"is_event": false}}

Caption da analizzare:
---
{caption}
---

JSON:"""


def call_llm(caption: str, year: int, provider: str, model: str, api_key: str = None) -> dict:
    prompt = PROMPT_TEMPLATE.format(caption=caption, year=year)

    def parse_raw(raw):
        match = re.search(r"\{[\s\S]*\}", raw.strip())
        if not match:
            return {"is_event": False}
        return json.loads(match.group())

    try:
        if provider == "groq":
            for attempt in range(3):
                r = requests.post(
                    GROQ_URL,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                        "max_tokens": 512,
                    },
                    timeout=30,
                )
                if r.status_code == 429:
                    wait = 60
                    log.warning(f"  Groq rate limit, attendo {wait}s…")
                    time.sleep(wait)
                    continue
                r.raise_for_status()
                break
            raw = r.json()["choices"][0]["message"]["content"]

        else:  # ollama
            r = requests.post(
                OLLAMA_URL,
                json={"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0.1}},
                timeout=30,
            )
            r.raise_for_status()
            raw = r.json()["response"]

        return parse_raw(raw)

    except Exception as e:
        log.warning(f"  LLM error ({provider}): {e}")
        return {"is_event": False}


# Mantieni compatibilità con chiamate dirette (usato nei test)
def call_ollama(caption, year):
    return call_llm(caption, year, provider="ollama", model="llama3.1:8b")


def parse_date(date_str):
    if not date_str:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(date_str.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def find_latest_raw(data_dir: Path) -> Path:
    files = sorted(data_dir.glob("posts_raw_*.json"), reverse=True)
    if not files:
        raise FileNotFoundError(f"Nessun file posts_raw_*.json in {data_dir}")
    return files[0]


def load_config(path="config.json"):
    with open(path) as f:
        return json.load(f)


def main(raw_path=None):
    config = load_config()
    data_dir = Path(config.get("data_dir", "data"))

    if raw_path is None:
        raw_path = find_latest_raw(data_dir)
    else:
        raw_path = Path(raw_path)

    with open(raw_path, encoding="utf-8") as f:
        posts = json.load(f)

    if not posts:
        log.info("Nessun post da analizzare.")
        return

    # Configurazione LLM
    llm_cfg  = config.get("llm", {})
    provider = llm_cfg.get("provider", "ollama")
    model    = llm_cfg.get("model", "llama3.1:8b" if provider == "ollama" else "llama-3.1-8b-instant")
    api_key  = llm_cfg.get("api_key")

    if provider == "ollama":
        try:
            requests.get("http://localhost:11434", timeout=3)
        except Exception:
            log.error("Ollama non risponde. Avvialo con: ollama serve")
            sys.exit(1)
    elif provider == "groq":
        if not api_key:
            log.error("Aggiungi 'llm.api_key' in config.json con la tua chiave Groq")
            sys.exit(1)

    log.info(f"Provider: {provider} · Modello: {model}")

    today = datetime.now()
    year = today.year
    events = []
    total = len(posts)

    log.info(f"Analizzo {total} post…")

    for i, post in enumerate(posts, 1):
        caption = post.get("caption", "").strip()
        circle = post.get("circle_name", post.get("username", ""))
        log.info(f"[{i}/{total}] {circle}: {caption[:60]}…")

        if not caption:
            log.info("  → caption vuota, skip")
            continue

        result = call_llm(caption, year, provider, model, api_key)

        # Rate limit: Groq free tier = 30 req/min
        if provider == "groq":
            time.sleep(2.5)

        if not result.get("is_event"):
            log.info("  → non è un evento")
            continue

        today_date = datetime.now().date()

        for ev in result.get("events", []):
            confidence = ev.get("confidence", "bassa")
            title = (ev.get("title") or "").strip()
            date_str = ev.get("date_str")

            # Scarta se confidence bassa
            if confidence == "bassa":
                log.info(f"  ✗ Scartato (confidence bassa): {title or '—'}")
                continue

            # Fallback title: usa description se il modello non ha trovato un nome
            if not title:
                fallback = (ev.get("description") or "").strip()
                if fallback:
                    title = fallback
                    log.info(f"  ⚠ Titolo assente, uso description come fallback: {title}")
                else:
                    log.info("  ✗ Scartato (titolo e description assenti)")
                    continue

            # Scarta se data assente
            if not date_str:
                log.info(f"  ✗ Scartato (data assente): {title}")
                continue

            parsed_date = parse_date(date_str)

            # Scarta eventi nel passato
            if parsed_date:
                try:
                    event_date = datetime.strptime(parsed_date, "%Y-%m-%d").date()
                    if event_date < today_date:
                        log.info(f"  ✗ Scartato (data passata {parsed_date}): {title}")
                        continue
                except ValueError:
                    pass
            events.append({
                "circle_name": circle,
                "username": post.get("username", ""),
                "title": title,
                "date": parsed_date,
                "date_str_raw": date_str,
                "time": ev.get("time_str"),
                "luogo": ev.get("luogo"),
                "description": ev.get("description"),
                "confidence": confidence,
                "post_url": post.get("url", ""),
                "post_date": post.get("date"),
            })
            log.info(f"  ✓ [{confidence}] {title} — {date_str} {ev.get('time_str') or ''} @ {ev.get('luogo') or '?'}")

    # Deduplica: stesso circolo + stessa data = una sola serata → tieni il primo orario
    seen = {}
    deduped = []
    for e in events:
        key = (e["circle_name"], e["date"] or "")
        if key not in seen:
            seen[key] = True
            deduped.append(e)
        else:
            log.info(f"  Dedup: rimosso duplicato '{e['title']}' ({e['circle_name']} {e['date']})")
    events = deduped

    # Ordina per data
    def sort_key(e):
        return e["date"] or "9999-99-99"

    events.sort(key=sort_key)

    today_str = today.strftime("%Y-%m-%d")
    out_path = data_dir / f"events_{today_str}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(events, f, ensure_ascii=False, indent=2)

    # Aggiorna DB: inserisce nuovi eventi, salta duplicati
    db.auto_mark_past()
    inserted = db.upsert_events(events)
    log.info(f"\nTrovati {len(events)} eventi → {out_path}")
    log.info(f"DB: {inserted} nuovi eventi inseriti (duplicati ignorati)")
    return out_path


if __name__ == "__main__":
    raw = sys.argv[1] if len(sys.argv) > 1 else None
    main(raw)
