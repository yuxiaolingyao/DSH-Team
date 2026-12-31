"""Single scheduler owns claims. No extra workers for serial execution."""
from concurrent.futures import Future
import re
from pathlib import Path
import engine, strategy, supervisor


class Serial:
    def __enter__(self):
        return self

    def __exit__(self, *exception):
        return False

    def submit(self, function, *arguments):
        self.request = function, arguments
        self.future = Future()
        return self.future

    def flush(self):
        function, arguments = self.request
        self.future.set_result(function(*arguments))


def queue(batch):
    jobs = batch["jobs"]
    order = strategy.plan(jobs)["order"]
    ready, waiting, assigned = [], {}, {}
    for name in order:
        job = jobs[name]
        if job["state"] == "running":
            assigned[name] = job.get("claim")
        if job["state"] != "pending":
            continue
        parents = [key for key in job.get("needs", []) if jobs[key]["state"] != "done"]
        if parents:
            waiting[name] = parents
        else:
            ready.append(name)
    return dict(ready=ready, waiting=waiting, assigned=assigned)


def team_pool(team_id: str):
    """Dependency readiness only. Pause, hard limits and approvals still override dispatch."""
    batch = engine.read(team_id)
    return dict(state=batch["state"], parallel=batch["parallel"], **queue(batch))


def claim(batch, job):
    job["claim"] = f'{batch["id"]}/{job["name"]}/{job["attempts"]}'
    job["parents"] = {name: batch["jobs"][name]["attempts"] for name in job.get("needs", [])}


def validate_result(batch, job, result):
    if result["state"] not in ("review", "done"):
        return
    try:
        stale = engine.db_input_changed(batch, job, Path(batch["root"]))
    except (ValueError, OSError):
        stale = True
    for name, version in job.get("parents", {}).items():
        parent = batch["jobs"].get(name)
        if not parent or parent["state"] != "done" or parent["attempts"] != version:
            stale = True
    if stale:
        result.update(state="blocked", manifest={}, summary="", error="Inputs changed during execution")


def gate(batch, stop):
    reason = supervisor.hold(batch, stop)
    if stop or reason != "failed" or batch["parallel"] != 1 or not batch.get("supervised"):
        return reason
    # Only an explicit negative verdict can leave unrelated work eligible.
    jobs = batch["jobs"]
    failures = {name for name, job in jobs.items() if job["state"] in ("failed","blocked")}
    excluded = set()
    for name in strategy.plan(jobs)["order"]:
        job = jobs[name]
        if any(parent in excluded for parent in job.get("needs", [])):
            excluded.add(name)
        elif name in failures:
            if (job["state"] != "blocked" or job["role"] not in ("review","test")
                    or not re.match(r"^FAIL\b", job.get("summary","").strip(), re.I)):
                return reason
            excluded.add(name)
    others = {key:value for key,value in jobs.items() if key not in excluded}
    if not any(job["state"] in ("pending","running") for job in others.values()):
        return reason
    others.update({key: dict(jobs[key], state="excluded") for key in excluded})
    return supervisor.hold(dict(batch, jobs=others), stop)


def prioritize(batch):
    ready = queue(batch)["ready"]
    if not ready:
        return batch['order']
    # Prefer finishing interrupted work within the same inherited priority band.
    plan = strategy.plan(batch["jobs"])
    eligible = [name for name in ready if plan["priority"][name] == plan["priority"][ready[0]]]
    first = max(eligible, key=lambda name: bool(batch["jobs"][name].get("continuation")))
    return [first] + [name for name in plan["order"] if name != first]
