"""One loopback-only console per view, scoped to one batch, with idle shutdown."""

import json, secrets, time, subprocess, sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import engine as db
import coordination


def action(key, request):
    import team

    name = request.get("action")
    task = request.get("task", "")
    note = request.get("note", "")
    if not isinstance(note, str) or len(note) > 2000 or not isinstance(task, str):
        raise ValueError("Invalid input")
    if name in ("pause", "interrupt", "cancel"):
        return team.team_pause(key, interrupt=name == "interrupt", cancel=name == "cancel")
    if name=="expedite":
        return team.fleet.team_expedite(key,task,True)
    if name == "steer":
        return team.live.team_steer(key, task, note)
    if name == "priority":
        return team.live.team_priority(key, task, 100, True)
    if name == "message":
        if not note.strip():
            raise ValueError("Message required")
        return coordination.team_message(key, task, note)
    if name == "revise":
        return team.team_decide(key, "revise", feedback={task: note})
    if name in ("approve", "accept", "resume"):
        return team.team_decide(key, name, note)
    raise ValueError("Unknown action")


def payload(key):
    import team

    result = team.team_report(key)
    rows = db.query("SELECT at,task,kind,detail FROM events WHERE team=? ORDER BY seq DESC LIMIT 100", key)
    events = [dict(zip(("at", "task", "kind", "detail"), row)) for row in reversed(rows)]
    import strategy
    return dict(graph=strategy.plan(result["jobs"]), team=result, events=events, messages=coordination.recent(key))


def page():
    root = Path(__file__).parent
    if root.name == "src":
        root = root.parent / "assets"
    template = (root / "console.html").read_text(encoding="utf8")
    for filename in ("studio.css", "studio.js"):
        template = template.replace("/*" + filename + "*/", (root / filename).read_text(encoding="utf8"))
    return template.encode()


def portfolio():
    import fleet
    rows=db.query("""SELECT id,json_extract(data,'$.root'),json_extract(data,'$.state'),
        json_extract(data,'$.mode'),json_extract(data,'$.started') FROM teams ORDER BY rowid DESC""")
    return dict(batches=[dict(zip(("id","root","state","mode","started"),r)) for r in rows],
                queue=fleet.team_queue())


def view(batch, selected):
    if batch!="global":
        return payload(batch)
    summary=portfolio()
    available=[item["id"] for item in summary["batches"]]
    if not available:
        return dict(portfolio=summary,team={})
    key=selected if selected in available else available[0]
    item=payload(key)
    item["portfolio"]=summary
    return item


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, code, data):
        html = isinstance(data, bytes)
        raw = data if html else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'",
        )
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        if self.headers.get("Host") != self.server.host:
            return False
        if self.headers.get("Origin", "http://" + self.server.host) != "http://" + self.server.host:
            return False
        return secrets.compare_digest(self.headers.get("X-Team-Key", "").encode(), self.server.token.encode())

    def do_GET(self):
        if self.path == "/" and self.headers.get("Host") == self.server.host:
            return self.reply(200, page())
        if self.path=="/frames" and self.allowed():
            import journal
            batch=self.headers.get("X-Batch") if self.server.batch=="global" else self.server.batch
            try:
                return self.reply(200,journal.team_frames(batch,int(self.headers.get("X-Frame","0"))))
            except (ValueError,RuntimeError):
                return self.reply(400,dict(error="Invalid frame"))
        if self.path != "/api" or not self.allowed():
            return self.reply(403, {"error": "Forbidden"})
        self.server.last = time.monotonic()
        self.reply(200, view(self.server.batch,self.headers.get("X-Batch")))

    def do_POST(self):
        if (
            self.path != "/action"
            or not self.allowed()
            or self.headers.get_content_type() != "application/json"
        ):
            return self.reply(403, {"error": "Forbidden"})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16000:
                raise ValueError("Invalid length")
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict):
                raise ValueError("Expected object")
            batch=self.server.batch
            if batch=="global":
                batch=self.headers.get("X-Batch")
                db.read(batch)
            action(batch, request)
        except (ValueError, KeyError, RuntimeError, OSError, TypeError) as error:
            return self.reply(400, dict(ok=False, error=str(error)[:300]))
        self.reply(200, dict(ok=True))


def create_server(team_id):
    if team_id!="global":
        db.read(team_id)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 2
    server.host = f"127.0.0.1:{server.server_port}"
    server.last = time.monotonic()
    server.token = secrets.token_urlsafe(32)
    server.batch = team_id
    return server


def team_console(team_id: str):
    """Open one batch or pass global for the local portfolio. URL contains an ephemeral access key; do not share."""
    if team_id!="global":
        db.read(team_id)
    child = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), team_id],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=db.FLAGS,
    )
    with child.stdout:
        url = child.stdout.readline().decode().strip()
    if not url:
        raise RuntimeError("Could not start local console")
    return dict(url=url, idleMinutes=30)


if __name__ == "__main__":
    with create_server(sys.argv[1]) as server:
        print("http://" + server.host + "/#" + server.token, flush=True)
        while time.monotonic() - server.last < 1800:
            server.handle_request()
