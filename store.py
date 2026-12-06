"""Local SQLite store: every post you collect, and every application you make.

status (where a post is in the pipeline):
    queued -> skipped | failed | need_email | drafted | form | sent | dismissed
data["stage"] (where an application is, for status sent/form):
    To apply -> Applied -> Replied -> Interview -> Offer   (or Rejected / Ghosted / Bounced / Withdrawn)
"""
import hashlib
import json
import re
import sqlite3
from datetime import date, datetime

from config import DATA_DIR

DB_PATH = DATA_DIR / "state.db"


def _conn():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS items (
        fp TEXT PRIMARY KEY, source TEXT, text TEXT, received TEXT,
        status TEXT, data TEXT DEFAULT '{}', created_at TEXT, updated_at TEXT, sent_at TEXT)""")
    return c


def fingerprint(text: str) -> str:
    t = re.sub(r"https?://\S+", "", text.lower())        # tracking links differ between copies
    t = re.sub(r"[^a-z0-9@]+", " ", t).strip()
    return hashlib.sha1(t[:600].encode()).hexdigest()[:16]


def add_item(text: str, source: str = "paste", received: str | None = None) -> bool:
    """Queue a post. Returns False if the same post was already collected before."""
    text = text.strip()
    if not text:
        return False
    now = datetime.now().isoformat(timespec="seconds")
    with _conn() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO items (fp, source, text, received, status, created_at, updated_at) "
            "VALUES (?,?,?,?, 'queued', ?, ?)",
            (fingerprint(text), source, text, received or date.today().isoformat(), now, now))
        return cur.rowcount == 1


def get_items(*statuses: str) -> list[dict]:
    q, args = "SELECT * FROM items", ()
    if statuses:
        q += f" WHERE status IN ({','.join('?' * len(statuses))})"
        args = statuses
    with _conn() as c:
        rows = c.execute(q + " ORDER BY created_at", args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["data"] = json.loads(d["data"] or "{}")
        out.append(d)
    return out


def update(fp: str, status: str | None = None, **data) -> None:
    with _conn() as c:
        row = c.execute("SELECT data FROM items WHERE fp=?", (fp,)).fetchone()
        if row is None:
            return
        merged = {**json.loads(row["data"] or "{}"), **data}
        now = datetime.now().isoformat(timespec="seconds")
        c.execute("UPDATE items SET data=?, updated_at=?, status=COALESCE(?, status), "
                  "sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END WHERE fp=?",
                  (json.dumps(merged), now, status, status, now, fp))


def sent_today() -> int:
    """Emails sent today, applications + follow-ups (for the daily cap)."""
    today = date.today().isoformat()
    with _conn() as c:
        return c.execute(
            "SELECT (SELECT COUNT(*) FROM items WHERE status='sent' AND substr(sent_at,1,10)=?) + "
            "(SELECT COUNT(*) FROM items WHERE substr(json_extract(data,'$.followup_at'),1,10)=?)",
            (today, today)).fetchone()[0]


def counts() -> dict:
    with _conn() as c:
        return {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM items GROUP BY status")}
