"""One local guardian per run. No service installation or startup registration."""

import time, sys, subprocess, json
from pathlib import Path
import engine as db
import ledger, supervisor


def recover(team_id, generation):
    row = db.query("SELECT data,stop FROM teams WHERE id=?", team_id)[0]
    team = json.loads(row[0])
    if team["state"] != "running" or team["started"] != generation:
        return False
    exhausted = False
    for job in team["jobs"].values():
        if job["state"] != "running":
            continue
        exhausted |= job["attempts"] >= 2
        job["state"] = "interrupted" if job["attempts"] >= 2 else "pending"
        signal = job.pop("_yield", {})
        job["continuation"] = True
        job["error"] = signal.get("note", "") + "Worker stopped before a result was verified. Re-check requirements."
    if row[1]:
        team["state"] = {1: "cancelled", 4: "budget"}.get(row[1], "paused")
    elif exhausted or team.get("recoveries", 0) >= 1:
        team["state"] = "interrupted"
    else:
        team["recoveries"] = team.get("recoveries", 0) + 1
    team["heartbeat"] = time.time()
    supervisor.record(team, "worker_exit", team["state"])
    updated = db.query(
        "UPDATE teams SET data=? WHERE id=? AND data=? AND stop=? RETURNING id",
        json.dumps(team),
        team_id,
        row[0],
        row[1],
    )
    if updated:
        ledger.event(team_id, "worker_exit", detail=team["state"])
    return bool(updated) and team["state"] == "running"


def supervise(team_id, generation):
    while True:
        current = db.read(team_id)
        if current.get("started") != generation or current.get("state") != "running":
            return
        child = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("team.py")), "worker", team_id, str(generation)],
            creationflags=db.FLAGS,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while child.poll() is None:
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    state = db.read(team_id)
                    if state["state"] == "interrupted" and state["started"] == generation:
                        child.kill()
                        child.wait()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        if not recover(team_id, generation):
            return


if __name__ == "__main__":
    supervise(sys.argv[1], float(sys.argv[2]))
