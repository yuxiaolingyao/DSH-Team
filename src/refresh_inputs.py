"""Preview source changes and invalidate only the downstream closure."""
import hashlib
import json
from pathlib import Path
import artifacts, engine, strategy, supervisor, ledger


def changes(batch):
    changed, affected = {}, []
    for name in strategy.plan(batch["jobs"])["order"]:
        job = batch["jobs"][name]
        for filename, old in job.get("snapshot", {}).items():
            source = engine.path_at(Path(batch["root"]), filename)
            current = artifacts.digest(source)
            if current != old:
                changed.setdefault(name, {})[filename] = [old, current]
        if name in changed or set(job.get("needs", [])) & set(affected):
            if job["attempts"] >= 2:
                raise ValueError("Attempt limit reached: " + name)
            affected.append(name)
        elif job["state"] in ("failed", "blocked", "interrupted", "cancelled", "running"):
            raise ValueError("Resolve unrelated failure first: " + name)
    return changed, affected


def team_refresh_inputs(team_id: str, note: str, confirmation: str = ""):
    """Preview changed input hashes. Echo preview token to invalidate affected jobs. Resume separately."""
    import team
    batch = team.editable(team_id)
    if batch["state"] not in ("paused","review","failed") or not 1 <= len(note.strip()) <= 1000:
        raise ValueError("Require paused, review or failed batch and rationale")
    changed, affected = changes(batch)
    if not changed:
        raise ValueError("No input changes")
    data = json.dumps([batch["_revision"], note, changed], sort_keys=True)
    token = hashlib.sha256(data.encode()).hexdigest()
    if not confirmation:
        return dict(preview=True, changes=changed, affected=affected, confirmation=token)
    if confirmation != token:
        raise ValueError("Stale preview")
    for name in affected:
        job = batch["jobs"][name]
        for filename, pair in changed.get(name, {}).items():
            job["snapshot"][filename] = pair[1]
        job.update(state="pending", manifest={}, summary="", session=None, continuation=False,
                   folder=None, error="Inputs revised. Rebuild from current sources.")
        for key in ("claim", "parents", "_yield", "started", "ended", "owner", "origin", "inherited"):
            job.pop(key, None)
    batch["state"] = "paused"
    supervisor.record(batch, "refresh_inputs", note)
    team.persist(batch)
    ledger.event(team_id, "refresh_inputs", detail=", ".join(affected))
    return dict(preview=False, affected=affected, state="paused")
