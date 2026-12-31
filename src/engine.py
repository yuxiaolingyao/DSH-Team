import graphlib, json, os, re, shutil, sqlite3, subprocess, time
import supervisor, artifacts, runtime
import policy, coordination, safeguards, live
from pathlib import Path
from contextlib import closing

BASE = Path(__file__).resolve().parent
if BASE.name == "src":
    BASE = BASE.parent
HOME = Path(os.environ.get("DSH_TEAM_HOME", Path.home() / ".dsh-team")).resolve()
CLI = Path(os.environ.get("DSH_TEAM_CLI", shutil.which("dsh.cmd") or "dsh.cmd"))
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def query(sql, *params):
    HOME.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(HOME / "tasks.db", timeout=20)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS teams(id TEXT PRIMARY KEY,data TEXT,stop INTEGER DEFAULT 0)")
        return db.execute(sql, params).fetchall()


def path_at(root, name):
    if not isinstance(name, str) or not name or Path(name).anchor or ":" in name:
        raise ValueError("Expected relative path")
    if os.path.isreserved(name) or any(
        part.lower().startswith((".env", ".credentials")) or part.lower() in (".git", ".ssh")
        for part in Path(name).parts
    ):
        raise ValueError("Reserved or sensitive path")
    relative = policy._normalize_rel(name)
    if policy._is_sensitive_path(relative) or any(
        part.casefold() in ("__pycache__", ".pytest_cache") for part in Path(relative).parts
    ):
        raise ValueError("Restricted task path")
    path = (root / name).resolve()
    if (
        path != (root / name).absolute()
        or not path.is_relative_to(root)
        or path == root
        or ".." in Path(name).parts
    ):
        raise ValueError("Path outside workspace")
    return path


def validate(root, tasks):
    if not root.is_dir() or not isinstance(tasks, list) or not 1 <= len(tasks) <= 30:
        raise ValueError("Invalid workspace or batch")
    graph = {}
    for task in tasks:
        name = task["name"]
        if (
            not re.fullmatch("[A-Za-z0-9_-]{1,48}", name)
            or name.casefold() in {key.casefold() for key in graph}
            or os.path.isreserved(name)
        ):
            raise ValueError("Invalid or duplicate name")
        if name in {"lease", "slots", "board"}:
            raise ValueError("Reserved name")
        if not isinstance(task["prompt"], str) or not 1 <= len(task["prompt"].strip()) <= 32000:
            raise ValueError("Invalid task")
        for key in ("inputs", "outputs", "needs"):
            if not isinstance(task.get(key, []), list):
                raise ValueError(key)
        for file in task.get("inputs", []):
            if not path_at(root, file).is_file():
                raise ValueError(file)
        for file in task.get("outputs", []):
            path_at(root, file)
        graph[name] = task.get("needs", [])
    if any(dep not in graph for deps in graph.values() for dep in deps):
        raise ValueError("Unknown dependency")
    return list(graphlib.TopologicalSorter(graph).static_order())


def save(team):
    changed = query(
        "UPDATE teams SET data=? WHERE id=? AND json_extract(data,'$.started')=? RETURNING id",
        json.dumps(team),
        team["id"],
        team["started"],
    )
    if not changed:
        raise RuntimeError("Batch superseded")


def read(team_id):
    rows = query("SELECT data FROM teams WHERE id=?", team_id)
    if not rows:
        raise ValueError("Unknown team")
    team = json.loads(rows[0][0])
    if team.get("state") == "running" and time.time() - team.get("heartbeat", team["started"]) > 60:
        team["state"] = "interrupted"
    return team


def stopped(team_id):
    return control(team_id) in (1, 3)


def control(team_id):
    return query("SELECT stop FROM teams WHERE id=?", team_id)[0][0]


def prepare(team, job, folder):
    folder.mkdir(parents=True, exist_ok=False)
    sources = [(Path(team["root"]), job.get("inputs", []))]
    for dep in job.get("needs", []):
        other = team["jobs"][dep]
        artifacts.check_integrity(other)
        sources.append((Path(other["folder"]), other.get("outputs", [])))
    for source, files in sources:
        for file in files:
            dest = path_at(folder, file)
            if dest.exists():
                raise ValueError("Conflicting inputs: " + file)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path_at(source, file), dest)


def command():
    if not CLI.is_file():
        raise FileNotFoundError(CLI)
    return [
        str(CLI),
        "headless",
        "--patch",
        str(BASE / "account.yml"),
        "--json",
        "--permission-mode",
        "workspace-write",
        "--approval-policy",
        "never",
        "-",
    ]


def execute(team, folder, prompt):
    return runtime.run(team, folder, prompt)


def parse(out, err, code):
    tokens = 0
    final = {}
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        tokens += (event.get("usage") or {}).get("totalTokens", 0)
        if event.get("type") == "final":
            final = event
    if code or not final or final.get("reason") in ("error", "cancelled", "aborted"):
        codes = re.findall(rb"\b[A-Z][A-Z_]{5,}\b", err)
        raise RuntimeError("DSH failed: " + str(code) + " " + str(codes[-3:]))
    return final.get("text", ""), tokens, final.get("sessionId")


def verify(folder, job):
    for name in job.get("outputs", []):
        file = path_at(folder, name)
        if not file.is_file() or not file.stat().st_size:
            raise ValueError("Missing output: " + name)
        if file.suffix.lower() == ".py":
            compile(file.read_bytes(), name, "exec")
        if file.suffix.lower() == ".json":
            json.loads(file.read_bytes())


def attempt(team, job):
    import workspace
    return workspace.run(team, job, execute_attempt)


def execute_attempt(team, job, folder, baseline, session_id):
    inherited = job.get("inherited") if job["attempts"]==1 else None
    session_id = inherited or session_id
    team = dict(team, resume_id=session_id)
    prompt = supervisor.brief(team, job)
    result = dict(folder=str(folder), manifest={}, state="failed", error="", summary="", session=None, continuation=False)
    try:
        if db_input_changed(team, job, folder):
            raise RuntimeError("Project inputs changed. Replan from current sources.")
        prompt += "\n" + coordination.prompt(team, job)
        if inherited:
            prompt += "\n已接单。前一任务已结束，仅回答本次新分工，禁止重复以前的指令。"
        elif session_id:
            prompt += "\n原会话续接。检查上轮遗留文件，修复不完整内容，按最新反馈交付。"
        text, tokens, session = execute(team, folder, prompt)
        if session_id and session != session_id:
            raise RuntimeError("DSH resumed a different session")
        result.update(summary=text[:900], tokens=job["tokens"] + tokens, session=session)
        try:
            policy.check_scope(folder, baseline, job.get("outputs", []))
        except ValueError as exc:
            raise RuntimeError("Scope violation: " + str(exc)) from exc
        if not text.strip() and not job.get("outputs"):
            raise ValueError("No deliverable")
        if text.strip().upper().startswith("BLOCKED") or (
            job.get("role") in ("review", "test") and re.match(r"^FAIL\b", text.strip(), re.I)
        ):
            result.update(state="blocked", error=text[:400])
            return result
        if (job.get("repair") or job.get("group_review")) and not re.match(r"^PASS\b", text.strip(), re.I):
            result.update(state="blocked", error="Independent reviewer did not return explicit PASS")
            return result
        result["manifest"] = artifacts.verify(folder, job)
        safeguards.quality(folder, job)
        import extensions
        extensions.validate(job,result["manifest"])
        result["state"] = "review" if job.get("checkpoint") else "done"
    except live.YieldTask:
        result.update(state="pending", continuation=True)
    except InterruptedError as exc:
        result.update(state="interrupted", continuation=True, error=str(exc))
    except safeguards.BudgetStop:
        result.update(state="interrupted", error="Token threshold reached")
    except Exception as exc:
        result["error"] = str(exc)[:400]
        if isinstance(exc, (SyntaxError, ValueError)) and job["attempts"] < 2:
            result["state"] = "pending"
    return result


def db_input_changed(team, job, folder):
    return any(
        artifacts.digest(path_at(folder, name)) != expected
        for name, expected in job.get("snapshot", {}).items()
    )
