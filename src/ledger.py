"""Project-scoped event history and live metrics. Never persist the reasoning stream."""

import json
import time
from pathlib import Path
import engine as db


def initialize():
    db.query("""CREATE TABLE IF NOT EXISTS events(
        seq INTEGER PRIMARY KEY, team TEXT, at REAL, task TEXT, kind TEXT, detail TEXT)""")
    db.query("CREATE INDEX IF NOT EXISTS by_team ON events(team,seq)")
    db.query("""CREATE TABLE IF NOT EXISTS progress(
        team TEXT, task TEXT, attempt INTEGER, at REAL, step INTEGER, tokens INTEGER,
        cached INTEGER, phase TEXT, PRIMARY KEY(team,task,attempt))""")
    db.query("""CREATE TABLE IF NOT EXISTS notes(
        root TEXT, label TEXT, body TEXT, updated REAL, PRIMARY KEY(root,label))""")


def event(team_id, kind, task="", detail=""):
    db.query(
        "INSERT INTO events(team,at,task,kind,detail) VALUES(?,?,?,?,?)",
        team_id,
        time.time(),
        task,
        kind,
        str(detail)[:500],
    )


def team_events(team_id: str, after: int = 0, seconds: int = 0):
    """Long poll changes after a cursor. No raw tool payloads or chain of thought."""
    initialize()
    deadline = time.monotonic() + min(max(seconds, 0), 120)
    while True:
        rows = db.query(
            "SELECT seq,at,task,kind,detail FROM events WHERE team=? AND seq>? ORDER BY seq LIMIT 100",
            team_id,
            after,
        )
        state = db.read(team_id)["state"]
        if rows or state != "running" or time.monotonic() >= deadline:
            return dict(
                cursor=rows[-1][0] if rows else after,
                state=state,
                events=[dict(zip(("seq", "at", "task", "kind", "detail"), r)) for r in rows],
            )
        time.sleep(0.5)


def meter(key, step, tokens, cached, phase):
    db.query(
        "INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?,?,?)",
        *key,
        time.time(),
        step,
        tokens,
        cached,
        phase[:60],
    )


def metrics(team_id):
    rows = db.query("SELECT task,attempt,at,step,tokens,cached,phase FROM progress WHERE team=?", team_id)
    return [dict(zip(("task", "attempt", "at", "step", "tokens", "cached", "phase"), r)) for r in rows]


def usage(team, entries):
    amounts = {}
    for row in entries:
        name = row["task"]
        amounts[name] = amounts.get(name, 0) + row["tokens"]
    return sum(max(j["tokens"], amounts.get(name, 0)) for name, j in team["jobs"].items())


def team_memory(root: str, label: str = "", body: str | None = None):
    """Read confirmed project conventions, save one, or remove one with an empty body."""
    initialize()
    path = Path(root)
    if not path.is_absolute() or not path.is_dir() or len(label) > 80:
        raise ValueError("Invalid project or label")
    root = str(path.resolve())
    if body is not None:
        if not label.strip() or len(body) > 2000:
            raise ValueError("Invalid note")
        if body:
            db.query("INSERT OR REPLACE INTO notes VALUES(?,?,?,?)", root, label, body, time.time())
        else:
            db.query("DELETE FROM notes WHERE root=? AND label=?", root, label)
    if label:
        return dict(db.query("SELECT label,body FROM notes WHERE root=? AND label=?", root, label))
    return dict(db.query("SELECT label,body FROM notes WHERE root=? ORDER BY updated DESC LIMIT 10", root))


def context(root, labels):
    if not isinstance(labels, list) or len(labels) > 5:
        raise ValueError("Select at most five project notes")
    notes = {}
    for label in labels:
        if not label or not isinstance(label, str):
            raise ValueError("Invalid project note")
        notes.update(team_memory(root, label))
        if label not in notes:
            raise ValueError("Unknown project note")
    return json.dumps(notes, ensure_ascii=False) if notes else ""
