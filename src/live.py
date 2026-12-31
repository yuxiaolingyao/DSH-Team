"""Durable, generation-scoped control signals and DSH session checkpoints."""
import json
import re
import time
import engine
import ledger
import strategy


class YieldTask(Exception):
    pass


def initialize():
    engine.query("""CREATE TABLE IF NOT EXISTS commands(
        seq INTEGER PRIMARY KEY, batch TEXT, generation REAL, task TEXT, attempt INTEGER,
        kind TEXT, value TEXT, state TEXT DEFAULT 'queued')""")
    engine.query("""CREATE TABLE IF NOT EXISTS checkpoints(
        batch TEXT, task TEXT, attempt INTEGER, session TEXT, at REAL,
        PRIMARY KEY(batch,task,attempt))""")


def checkpoint(key, session):
    if not isinstance(session, str) or not re.fullmatch(r"session-[a-zA-Z0-9_-]{1,100}", session):
        raise ValueError("Invalid DSH session identity")
    engine.query("INSERT OR REPLACE INTO checkpoints VALUES(?,?,?,?,?)", *key, session, time.time())


def previous(key):
    row = engine.query("SELECT session FROM checkpoints WHERE batch=? AND task=? AND attempt=?", *key)
    return row[0][0] if row else None


def submit(team_id, task, kind, value):
    initialize()
    team = engine.read(team_id)
    job = team["jobs"].get(task)
    state = "pending" if kind == "priority" else "running"
    if team["state"] != "running" or not job or job["state"] != state or engine.control(team_id):
        raise ValueError("Target is no longer eligible")
    if kind == "steer" and job["attempts"] >= 2:
        raise ValueError("Attempt limit reached")
    rows = engine.query("""INSERT INTO commands(batch,generation,task,attempt,kind,value)
        SELECT ?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM commands WHERE
        batch=? AND generation=? AND task=? AND kind=? AND state='queued') RETURNING seq""",
        team_id, team["started"], task, job["attempts"], kind, value,
        team_id, team["started"], task, kind)
    if not rows:
        raise ValueError("Command already queued")
    ledger.event(team_id, kind + "_queued", task, str(rows[0][0]))
    return dict(command=rows[0][0], state="queued")


def team_steer(team_id: str, task: str, instruction: str):
    """Interrupt one running first attempt and resume in its validated workspace with a correction."""
    if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 1500:
        raise ValueError("Supply a correction of 1..1500 characters")
    return submit(team_id, task, "steer", instruction)


def team_priority(team_id: str, task: str, priority: int, preempt: bool = False):
    """Reorder pending work. Optional preemption uses a lower-ranked task's remaining attempt."""
    if type(priority) is not int or not 0 <= priority <= 100 or type(preempt) is not bool:
        raise ValueError("Invalid priority or preempt")
    return submit(team_id, task, "priority", json.dumps([priority, preempt]))


def finish(team, seq, task, status):
    engine.query("UPDATE commands SET state=? WHERE seq=?", status, seq)
    ledger.event(team["id"], status, task, str(seq))


def apply(team, active):
    rows = engine.query("""SELECT seq,task,kind,value,attempt FROM commands
        WHERE batch=? AND generation=? AND state='queued' ORDER BY seq""", team["id"], team["started"])
    for seq, name, kind, value, attempt in rows:
        job = team["jobs"][name]
        if job["attempts"] != attempt:
            finish(team, seq, name, "expired")
        elif kind == "priority" and job["state"] == "pending":
            priority, preempt = json.loads(value)
            job["priority"] = priority
            plan = strategy.plan(team["jobs"])
            team["order"] = plan["order"]
            finish(team, seq, name, "reprioritized")
            if preempt:
                preempt_one(team, active, plan, name)
        elif kind == "steer" and name in active and not active[name].done():
            if job.get("_yield"):
                finish(team, seq, name, "expired")
            else:
                job["_yield"] = dict(note=value, seq=seq)
                finish(team, seq, name, "steering")
        else:
            finish(team, seq, name, "expired")


def preempt_one(team, active, plan, name):
    jobs = team["jobs"]
    if len(active) < team["parallel"] or any(jobs[key].get("_yield") for key in active):
        return
    ready = next((key for key in plan["order"] if jobs[key]["state"] == "pending"
                  and all(jobs[parent]["state"] == "done" for parent in jobs[key].get("needs", []))), None)
    if not ready or plan["priority"][ready] < plan["priority"][name]:
        return
    choices = [key for key in active if jobs[key]["attempts"] < 2 and not active[key].done()
               and plan["priority"][key] < plan["priority"][ready]]
    if choices:
        victim = min(choices, key=plan["priority"].get)
        jobs[victim]["_yield"] = dict(note="高优先级工作已获调度，继续原任务。", seq=None)
        ledger.event(team["id"], "preempt", victim, ready)


def check(team, key):
    if team.get("jobs", {}).get(key[1], {}).get("_yield"):
        raise YieldTask()


def conclude(team, job, result):
    signal = job.pop("_yield", None)
    if not signal:
        return
    if result["state"] in ("done", "review", "blocked") and signal["seq"]:
        result.update(state="pending", continuation=True)
    if result["state"] == "pending":
        result.update(summary="", error=signal["note"], continuation=True)
        ledger.event(team["id"], "rescheduled", job["name"])
    if signal["seq"]:
        finish(team, signal["seq"], job["name"], "applied" if result["state"]=="pending" else "expired")


