"""Content-addressed checkpoints, non-destructive restore and detached Git delivery."""
import json, os, shutil, subprocess, uuid
from pathlib import Path
import artifacts, engine, policy, ledger


def save(key, directory, manifest):
    engine.query("""CREATE TABLE IF NOT EXISTS versions(
        batch TEXT, task TEXT, attempt INTEGER, manifest TEXT, PRIMARY KEY(batch,task,attempt))""")
    for name,digest in manifest.items():
        store_file(engine.path_at(directory,name),digest)
    engine.query("INSERT OR IGNORE INTO versions VALUES(?,?,?,?)",*key,json.dumps(manifest))
    stored=engine.query("SELECT manifest FROM versions WHERE batch=? AND task=? AND attempt=?",*key)
    if json.loads(stored[0][0])!=manifest:
        raise RuntimeError("Conflicting checkpoint for same attempt")


def team_restore(team_id: str, task: str, attempt: int):
    """Restore archived files to a new isolated directory. Never overwrite active work."""
    job=engine.read(team_id)["jobs"][task]
    if type(attempt) is not int or not 1<=attempt<=job["attempts"]:
        raise ValueError("Invalid version")
    rows=engine.query("SELECT manifest FROM versions WHERE batch=? AND task=? AND attempt=?",team_id,task,attempt)
    if not rows:
        raise ValueError("No archived objects for legacy version")
    manifest=json.loads(rows[0][0])
    target=engine.HOME/team_id/"restored"/uuid.uuid4().hex
    target.mkdir(parents=True)
    for name,digest in manifest.items():
        source=engine.path_at(engine.HOME/"objects",digest)
        dest=engine.path_at(target,name)
        dest.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(source,dest)
    if policy.snapshot(target)!=manifest:
        raise RuntimeError("Restored version failed integrity check")
    ledger.event(team_id,"restore",task,str(attempt))
    return dict(folder=str(target),files=manifest)


def git(root,*args):
    command=["git","-c","core.hooksPath=NUL","-c","core.fsmonitor=false","-C",str(root),*args]
    return subprocess.run(command,check=True,timeout=90,capture_output=True).stdout.decode("utf8").strip()


def team_worktree(team_id: str, preview: bool=True):
    """Stage verified, accepted artifacts in a new detached worktree of a trusted repository."""
    batch=engine.read(team_id)
    root=Path(batch["root"])
    if batch["state"]!="accepted" or type(preview) is not bool:
        raise ValueError("Accepted batches only")
    if Path(git(root,"rev-parse","--show-toplevel")).resolve()!=root.resolve():
        raise ValueError("Use repository root")
    base=git(root,"rev-parse","--verify","HEAD")
    files={}
    for job in batch["jobs"].values():
        artifacts.check_integrity(job)
        if engine.db_input_changed(batch,job,root):
            raise ValueError("Stale inputs")
        for name,digest in job.get("manifest",{}).items():
            if name.casefold() in files or git(root,"--literal-pathspecs","status","--porcelain","--",name):
                raise ValueError("Output conflict: "+name)
            files[name.casefold()]=(name,engine.path_at(Path(job["folder"]),name),digest)
    if not files:
        raise ValueError("No files")
    if preview:
        return dict(base=base,files=[item[0] for item in files.values()])
    target=engine.HOME/team_id/("delivery-"+uuid.uuid4().hex[:10])
    git(root,"worktree","add","--detach",str(target),base)
    for name,source,digest in files.values():
        dest=engine.path_at(target,name)
        dest.parent.mkdir(exist_ok=True,parents=True)
        temp=dest.parent/uuid.uuid4().hex
        shutil.copyfile(source,temp)
        if artifacts.digest(temp)!=digest:
            raise RuntimeError("Artifact changed")
        os.replace(temp,dest)
    ledger.event(team_id,"worktree",detail=str(target))
    return dict(folder=str(target),base=base,files=len(files))


def store_file(source,digest):
    store=engine.HOME/"objects"
    store.mkdir(exist_ok=True)
    blob=engine.path_at(store,digest)
    if not blob.exists():
        temp=store/uuid.uuid4().hex
        shutil.copyfile(source,temp)
        if artifacts.digest(temp)!=digest:
            raise RuntimeError("Snapshot source changed")
        os.replace(temp,blob)
    if artifacts.digest(blob)!=digest:
        raise RuntimeError("Damaged object")
