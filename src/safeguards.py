"""Deterministic quality gates, deduplication, admission controls and recovery."""

import ast, csv, hashlib, json, os, sys
import engine as db
import ledger


class BudgetStop(RuntimeError):
    pass


def identity(root, request_id):
    if not isinstance(request_id, str) or len(request_id) > 120 or not request_id.strip():
        raise ValueError("Invalid request ID")
    return hashlib.sha256((os.path.normcase(str(root)) + "\0" + request_id).encode()).hexdigest()[:32]


def insert(team):
    raw = team.pop("_revision")
    team["fingerprint"] = hashlib.sha256(raw.encode()).hexdigest()
    team["_revision"] = json.dumps(team)
    rows = db.query(
        "INSERT OR IGNORE INTO teams(id,data) VALUES(?,?) RETURNING id", team["id"], team["_revision"]
    )
    if not rows and db.read(team["id"]).get("fingerprint") != team["fingerprint"]:
        raise ValueError("Request ID belongs to a different assignment or changed inputs")
    return bool(rows)


def enforce(team):
    if not team.get("hard_budget") or not team.get("budget"):
        return
    batch = team["id"]
    if db.control(batch) == 4:
        raise BudgetStop()
    if ledger.usage(team, ledger.metrics(batch)) >= team["budget"]:
        changed = db.query("UPDATE teams SET stop=4 WHERE id=? AND stop=0 RETURNING id", batch)
        if changed:
            ledger.event(batch, "budget", detail="Stopped after reported usage reached limit")
        raise BudgetStop()


def validate(spec):
    checks = spec.get("quality", [])
    if not isinstance(checks, list) or not set(checks) <= {"python", "csv", "json", "markdown"}:
        raise ValueError("Unknown quality profile")
    outputs = spec.get("outputs", [])
    for kind in checks:
        suffix = {"python": ".py", "markdown": ".md"}.get(kind, "." + kind)
        if not any(f.lower().endswith(suffix) for f in outputs):
            raise ValueError("Missing output type " + kind)


def python_gate(text):
    if len(text.splitlines()) > 500:
        raise ValueError("Python file exceeds 500 lines")
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.end_lineno - node.lineno >= 50:
            raise ValueError(f"{node.name} exceeds 50 lines")


def csv_gate(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if not header or len(set(header)) != len(header) or not all(s.strip() for s in header):
            raise ValueError("CSV header missing or duplicated")
        if not all(len(row) == len(header) for row in reader) or reader.line_num < 2:
            raise ValueError("CSV has no rows or inconsistent width")


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("JSON contains duplicate keys")
    return dict(pairs)


def invalid_constant(name):
    raise ValueError("Non-finite JSON value " + name)


def quality(folder, job):
    checks = job.get("quality", [])
    for name in job.get("outputs", []):
        file = db.path_at(folder, name)
        suffix = file.suffix.lower()
        if suffix == ".csv" and "csv" in checks:
            csv_gate(file)
        elif suffix == ".py" and "python" in checks:
            python_gate(file.read_text(encoding="utf-8-sig"))
        elif suffix == ".json" and "json" in checks:
            json.loads(file.read_bytes(), object_pairs_hook=unique, parse_constant=invalid_constant)
        elif suffix == ".md" and "markdown" in checks:
            text = file.read_text(encoding="utf-8-sig")
            if not text.strip() or text.count(chr(96) * 3) % 2:
                raise ValueError("Empty Markdown or incomplete code fence")


def team_health():
    """Report installation, storage integrity and active or orphaned batches without reading credentials."""
    active = db.query("SELECT id FROM teams WHERE json_extract(data,'$.state')='running'")
    return dict(
        cli=db.CLI.is_file(),
        python=sys.version.split()[0],
        database=db.query("PRAGMA quick_check")[0][0],
        active={r[0]: db.read(r[0])["state"] for r in active},
        profile=(db.BASE / "account.yml").is_file(),
        version=7,
    )


def team_recover(team_id: str):
    """Explicit recovery after host restart. Never silently redispatch cancelled or live work."""
    import team, runtime

    batch = db.read(team_id)
    if batch["state"] != "interrupted" or db.control(team_id):
        raise ValueError("Only orphaned batches without a pending stop can be recovered")
    with runtime.slot(db.HOME / team_id / "lease", 1) as free:
        if not free:
            raise ValueError("Worker still active")
    return team.team_resume(team_id)
