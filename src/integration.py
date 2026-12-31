"""Execute below private Git worktrees and merge accepted edits without touching project files."""
import os, subprocess,uuid,shutil,json
from pathlib import Path
import engine,versions,artifacts,ledger


def provision(team,job,root):
    if not (Path(team["root"])/".git").exists():
        return
    repo=engine.path_at(engine.HOME.resolve(),"git-runs/"+team["id"]+"/"+job["name"])
    marker=root/".git"
    if root.exists():
        if not repo.is_dir() or not marker.is_file() or marker.is_symlink():
            raise RuntimeError("Unknown execution worktree")
        expected=repo/".git"/"worktrees"
        actual=Path(marker.read_text().strip().removeprefix("gitdir: ")).resolve()
        if actual.parent!=expected.resolve():
            raise RuntimeError("Mismatched Git worktree")
        return
    repo.mkdir(parents=True,exist_ok=False)
    versions.git(repo,"init","-q")
    versions.git(repo,"-c","user.name=DSH Team","-c","user.email=local@example.invalid",
                 "commit","--allow-empty","-m","初始化隔离执行目录")
    root.parent.mkdir(parents=True,exist_ok=True)
    versions.git(repo,"worktree","add","--detach",str(root),"HEAD")
    ledger.event(team["id"],"worktree_ready",job["name"])


def merge_file(base,current,proposed):
    if current==base or current==proposed:
        return proposed
    if proposed==base:
        return current
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        paths=[Path(d)/name for name in ("current","base","proposed")]
        for path,data in zip(paths,(current,base,proposed)):
            path.write_bytes(data)
        result=subprocess.run(["git","merge-file","-p",*paths],capture_output=True,timeout=15)
        if result.returncode:
            raise ValueError("Overlapping edits or binary conflict")
        return result.stdout


def combine(batch,task_names):
    files={}
    for task in task_names:
        job=batch["jobs"][task]
        artifacts.check_integrity(job)
        for name in job.get("manifest",{}):
            root=Path(batch["root"])
            path=engine.path_at(root,name)
            proposed=engine.path_at(Path(job["folder"]),name).read_bytes()
            current=path.read_bytes() if path.exists() else b""
            rows=engine.query("SELECT baseline FROM workspaces WHERE batch=? AND task=? AND attempt=?",
                              batch["id"],task,job["attempts"])
            digest=json.loads(rows[0][0]).get(name.replace(chr(92),"/")) if rows else None
            if digest:
                base=engine.path_at(engine.HOME/"objects",digest).read_bytes()
                if artifacts.hashlib.sha256(base).hexdigest()!=digest:
                    raise ValueError("Base integrity failed")
            elif path.exists() and proposed!=current:
                raise ValueError("Existing file has no verified base: "+name)
            else:
                base=b""
            prior=files.get(name.casefold(),(name,current))[1]
            files[name.casefold()]=(name,merge_file(base,prior,proposed))
    return files


def team_merge(team_id: str,tasks: list[str] | None=None,preview: bool=True):
    """Merge into a new staging tree. Never modify the original project or auto-resolve conflicts."""
    batch=engine.read(team_id)
    if batch["state"]!="accepted" or type(preview) is not bool:
        raise ValueError("Accepted batches only")
    files=combine(batch,tasks or batch["order"])
    if not files:
        raise ValueError("No changes")
    if preview:
        return dict(files=[name for name,_ in files.values()])
    root=engine.HOME/team_id
    stage=root/("merge-"+uuid.uuid4().hex)
    stage.mkdir()
    try:
        for name,data in files.values():
            dest=engine.path_at(stage,name)
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(data)
        final=root/("merged-"+uuid.uuid4().hex)
        stage.rename(final)
    finally:
        if stage.exists() and stage.resolve().parent==root.resolve():
            shutil.rmtree(stage)
    ledger.event(team_id,"merged",detail=str(final))
    return dict(folder=str(final),files=len(files))
