"""Reversible local MCP registration and verified, credential-free code snapshots."""
import argparse, json, shutil, subprocess, sys, tempfile, hashlib
from pathlib import Path

BASE=Path(__file__).resolve().parent
SKILL=Path.home()/".codex/skills/dsh-team/SKILL.md"
SUFFIXES={".py",".js",".html",".css",".lock",".md"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def backup(target):
    target.mkdir(parents=True,exist_ok=False)
    files=[item for item in BASE.iterdir() if item.suffix in SUFFIXES and item.is_file()]
    if SKILL.is_file():
        files.append(SKILL)
    for item in files:
        shutil.copyfile(item,target/item.name)
    manifest={item.name:digest(item) for item in files}
    (target/"manifest.json").write_text(json.dumps(manifest,indent=2))
    return len(manifest)


def restore(source,target):
    manifest=json.loads((source/"manifest.json").read_text())
    if not manifest or target.exists():
        raise ValueError("Restore to a new directory only")
    for name,expected in manifest.items():
        item=source/name
        if (Path(name).name!=name or ":" in name or item.suffix not in SUFFIXES or item.is_symlink()
                or digest(item)!=expected):
            raise ValueError("Invalid snapshot member")
    target.mkdir(parents=True)
    for name in manifest:
        shutil.copyfile(source/name,target/name)
    return len(manifest)


def register(action):
    codex=shutil.which("codex.cmd")
    if not codex:
        raise RuntimeError("Install Codex CLI first")
    if action=="disable":
        subprocess.run([codex,"mcp","remove","dsh-team"],check=True)
        return
    if action not in ("install","upgrade"):
        raise ValueError("Unknown action")
    executable=BASE/".venv/Scripts/python.exe"
    if not executable.is_file():
        subprocess.run([sys.executable,"-m","venv",str(BASE/".venv")],check=True)
    subprocess.run([executable,"-m","pip","install","-r",str(BASE/"requirements.lock")],check=True)
    subprocess.run([executable,"-m","pip","check"],check=True)
    subprocess.run([codex,"mcp","add","dsh-team","--",str(executable),"-X","utf8",str(BASE/"team.py")],check=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["install","upgrade","disable","doctor","backup","restore"])
    parser.add_argument("paths",type=Path,nargs="*")
    args=parser.parse_args()
    if args.action=="doctor":
        import safeguards
        print(safeguards.team_health())
        subprocess.run([sys.executable,"-m","pip","check"],check=True)
    elif args.action=="backup":
        print(backup(*args.paths))
    elif args.action=="restore":
        print(restore(*args.paths))
    else:
        register(args.action)
