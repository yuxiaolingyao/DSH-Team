"""A stable DSH cwd per batch/task, with sealed, numbered attempt directories."""
import json
import shutil
import os
import engine as db
import ledger, live, policy, runtime


def initialize():
    live.initialize()
    ledger.initialize()
    db.query("""CREATE TABLE IF NOT EXISTS workspaces(
        batch TEXT, task TEXT, attempt INTEGER, cwd TEXT, baseline TEXT, manifest TEXT,
        PRIMARY KEY(batch,task,attempt))""")


def archive(folder, key, baseline):
    policy.check_scope(folder, baseline, db.read(key[0])["jobs"][key[1]].get("outputs", []))
    manifest = policy.snapshot(folder)
    destination = folder.with_name(str(key[2]))
    if os.path.lexists(destination):
        raise RuntimeError("Snapshot already exists")
    import versions
    versions.save(key,folder,manifest)
    folder.rename(destination)
    db.query("UPDATE workspaces SET manifest=? WHERE batch=? AND task=? AND attempt=?",
             json.dumps(manifest), *key)
    return destination


def reconcile(folder,snapshot,key):
    # The worker can exit after the atomic rename but before committing its manifest.
    row=db.query("SELECT cwd,manifest FROM workspaces WHERE batch=? AND task=? AND attempt=?",*key)
    if not row or row[0][1] is not None:
        return
    import versions
    saved=db.query("SELECT manifest FROM versions WHERE batch=? AND task=? AND attempt=?",*key)
    if row[0][0]!=str(folder) or not saved or policy.snapshot(snapshot)!=json.loads(saved[0][0]):
        raise RuntimeError("Unverified snapshot after interrupted archive")
    db.query("UPDATE workspaces SET manifest=? WHERE batch=? AND task=? AND attempt=? AND manifest IS NULL",
             saved[0][0],*key)
    ledger.event(key[0],"archive_reconciled",key[1],str(key[2]))


def recover_orphan(folder, key):
    if not os.path.lexists(folder):
        snapshot=folder.with_name(str(key[2]))
        if key[2]>0 and os.path.lexists(snapshot):
            reconcile(folder,snapshot,key)
        return
    rows = db.query("SELECT cwd,baseline,manifest FROM workspaces WHERE batch=? AND task=? AND attempt=?", *key)
    if not rows or rows[0][0] != str(folder) or rows[0][2] is not None:
        raise RuntimeError("Unexpected workspace. Preserved for inspection.")
    archive(folder, key, json.loads(rows[0][1]))


def restore(folder, job, previous, baseline):
    rows = db.query("SELECT cwd,baseline,manifest FROM workspaces WHERE batch=? AND task=? AND attempt=?", *previous)
    if not rows or not rows[0][2] or not live.previous(previous):
        ledger.event(previous[0], "fresh_no_checkpoint", previous[1])
        return None
    cwd, original, saved = rows[0]
    snapshot = folder.with_name(str(previous[2]))
    if cwd != str(folder) or json.loads(original) != baseline or policy.snapshot(snapshot) != json.loads(saved):
        raise RuntimeError("Snapshot or dependencies changed; refusing session reuse")
    for name in job.get("outputs", []):
        source = db.path_at(snapshot, name)
        if source.is_file():
            target = db.path_at(folder, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    if policy.snapshot(folder) != json.loads(saved):
        raise RuntimeError("Restored files differ from checkpoint")
    return live.previous(previous)


def run(team, job, execute):
    key = team["id"], job["name"], job["attempts"]
    try:
        initialize()
        root = db.path_at(db.HOME.resolve(), key[0] + "/" + key[1])
        with runtime.slot(db.HOME / "workspace-locks" / key[0] / key[1], 1) as acquired:
            if not acquired:
                raise RuntimeError("Task workspace is busy")
            import integration
            integration.provision(team,job,root)
            return locked(team, job, execute, key, root / "workspace")
    except Exception as error:
        return dict(state="failed", error=str(error)[:400], folder=None, manifest={}, session=None,
                    continuation=False, summary="")


def locked(team, job, execute, key, folder):
    previous = (*key[:2], key[2]-1)
    recover_orphan(folder, previous)
    db.prepare(team, job, folder)
    baseline = policy.snapshot(folder)
    db.query("INSERT INTO workspaces VALUES(?,?,?,?,?,NULL)", *key, str(folder), json.dumps(baseline))
    import versions
    for name in job.get("outputs",[]):
        digest=baseline.get(name.replace(chr(92),"/"))
        if digest:
            versions.store_file(db.path_at(folder,name),digest)
    session = None
    if job.get("continuation") and key[2] == 2:
        session = restore(folder, job, previous, baseline)
    if session:
        ledger.event(key[0], "resume_requested", key[1])
    result = execute(team, job, folder, baseline, session)
    result["folder"] = str(archive(folder, key, baseline))
    if session and result.get("session") == session:
        ledger.event(key[0], "resume_verified", key[1])
    return result
