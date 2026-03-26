"""
Database SQLite per gli eventi ARCI.
File: data/events.db

Status possibili:
  upcoming  — evento futuro, non ancora postato
  posted    — postato su Instagram
  past      — data passata (auto-marcato dal cron)
"""

import sqlite3
from datetime import datetime, date
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "events.db"


def get_conn():
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                circle_name  TEXT NOT NULL,
                username     TEXT,
                title        TEXT NOT NULL,
                date         TEXT,
                time         TEXT,
                luogo        TEXT,
                description  TEXT,
                confidence   TEXT,
                post_url     TEXT,
                status       TEXT NOT NULL DEFAULT 'upcoming',
                first_seen   TEXT,
                updated_at   TEXT,
                UNIQUE(circle_name, date, title)
            )
        """)


def upsert_events(events: list) -> int:
    """Inserisce nuovi eventi, salta i duplicati (stesso circle+date+title).
    Restituisce il numero di eventi effettivamente inseriti."""
    init_db()
    now = datetime.now().isoformat()
    inserted = 0
    with get_conn() as conn:
        for ev in events:
            cur = conn.execute("""
                INSERT OR IGNORE INTO events
                    (circle_name, username, title, date, time, luogo,
                     description, confidence, post_url, status, first_seen, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'upcoming', ?, ?)
            """, (
                ev.get("circle_name", ""), ev.get("username", ""),
                ev.get("title", ""),       ev.get("date"),
                ev.get("time"),            ev.get("luogo"),
                ev.get("description"),     ev.get("confidence"),
                ev.get("post_url"),        now, now,
            ))
            inserted += cur.rowcount
    return inserted


def get_events(status: str = None) -> list:
    """Restituisce eventi filtrati per status (None = tutti)."""
    init_db()
    with get_conn() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM events WHERE status = ? ORDER BY date ASC, time ASC",
                (status,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY date ASC, time ASC"
            ).fetchall()
    return [dict(r) for r in rows]


def update_event(event_id: int, fields: dict):
    """Aggiorna i campi di un evento per ID."""
    init_db()
    fields = {k: v for k, v in fields.items() if k not in ("id", "first_seen")}
    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE events SET {set_clause} WHERE id = ?",
            list(fields.values()) + [event_id]
        )


def delete_event(event_id: int):
    init_db()
    with get_conn() as conn:
        conn.execute("DELETE FROM events WHERE id = ?", (event_id,))


def add_event(ev: dict) -> int:
    """Inserisce un evento manuale. Restituisce l'ID assegnato."""
    init_db()
    now = datetime.now().isoformat()
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO events
                (circle_name, username, title, date, time, luogo,
                 description, confidence, post_url, status, first_seen, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            ev.get("circle_name", ""), ev.get("username", ""),
            ev.get("title", ""),       ev.get("date"),
            ev.get("time"),            ev.get("luogo"),
            ev.get("description"),     ev.get("confidence", "manuale"),
            ev.get("post_url"),        ev.get("status", "upcoming"),
            now, now,
        ))
        return cur.lastrowid


def auto_mark_past():
    """Marca automaticamente come 'past' gli eventi con data < oggi e status 'upcoming'."""
    init_db()
    today = date.today().isoformat()
    now = datetime.now().isoformat()
    with get_conn() as conn:
        cur = conn.execute("""
            UPDATE events SET status = 'past', updated_at = ?
            WHERE status = 'upcoming' AND date IS NOT NULL AND date < ?
        """, (now, today))
        return cur.rowcount
