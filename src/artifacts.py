"""Deterministic checks and immutable delivery manifests. No project overwrite."""

import difflib, hashlib, json, shutil, tempfile
from pathlib import Path
import engine as db


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate_checks(spec):
    checks = spec.get("checks", [])
    if not isinstance(checks, list) or len(checks) > 50:
        raise ValueError("Invalid checks")
    for rule in checks:
        if not isinstance(rule, dict) or rule.get("file") not in spec.get("outputs", []):
            raise ValueError("Checks require a declared output")
        if set(rule) != {"file", "kind", "value"}:
            raise ValueError("Each check needs file, kind and value")
        if rule["kind"] not in ("contains", "excludes", "equals", "json_equals", "min_bytes"):
            raise ValueError("Unknown check")
        value = rule["value"]
        if rule["kind"] == "min_bytes":
            if type(value) != int or value < 1:
                raise ValueError("Invalid minimum")
        elif rule["kind"] != "json_equals" and (not isinstance(value, str) or not value):
            raise ValueError("Expected a non-empty string")


def verify(folder, job):
    db.verify(folder, job)
    for rule in job.get("checks", []):
        path = db.path_at(folder, rule["file"])
        kind, value = rule["kind"], rule["value"]
        if kind == "min_bytes":
            valid = path.stat().st_size >= value
        else:
            text = path.read_text(encoding="utf-8-sig")
            if kind == "json_equals":
                valid = json.dumps(json.loads(text), sort_keys=True) == json.dumps(value, sort_keys=True)
            else:
                valid = {
                    "contains": value in text,
                    "excludes": value not in text,
                    "equals": text.strip() == value,
                }[kind]
        if not valid:
            raise ValueError(f"Check failed: {path.name} {kind}")
    return {name: digest(db.path_at(folder, name)) for name in job.get("outputs", [])}


def check_integrity(job):
    if "manifest" not in job:
        return
    for name, expected in job["manifest"].items():
        if digest(db.path_at(Path(job["folder"]), name)) != expected:
            raise ValueError("Artifact changed after validation: " + name)


def team_diff(team_id: str, task: str, file: str):
    """Preview one declared output against the project. No writes."""
    team = db.read(team_id)
    job = team["jobs"][task]
    if file not in job.get("outputs", []):
        raise ValueError("Not a declared output")
    check_integrity(job)
    old = db.path_at(Path(team["root"]), file)
    new = db.path_at(Path(job["folder"]), file)
    result = dict(size=new.stat().st_size, sha256=digest(new), exists=old.is_file())
    if result["size"] > 300000 or (old.exists() and old.stat().st_size > 300000):
        return result
    try:
        before = old.read_text(encoding="utf-8-sig").splitlines() if old.exists() else []
        after = new.read_text(encoding="utf-8-sig").splitlines()
        diff = "\n".join(
            difflib.unified_diff(before, after, "project/" + file, "candidate/" + file, lineterm="")
        )
        result.update(diff=diff[:6000], truncated=len(diff) > 6000)
    except UnicodeError:
        result["binary"] = True
    return result


def team_export(team_id: str, tasks: list[str] | None = None):
    """Assemble selected accepted outputs under the batch, never overwrite a project."""
    team = db.read(team_id)
    if team["state"] != "accepted":
        raise ValueError("Acceptance required")
    root = db.HOME / team_id
    root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=root))
    manifest = {}
    try:
        for name in tasks or team["order"]:
            job = team["jobs"][name]
            check_integrity(job)
            for file, expected in job.get("manifest", {}).items():
                target = db.path_at(stage, file)
                if target.exists():
                    raise ValueError("Select one author per file: " + file)
                target.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(db.path_at(Path(job["folder"]), file), target)
                if digest(target) != expected:
                    raise ValueError("Source changed during export")
                manifest[file] = expected
        if not manifest:
            raise ValueError("No verified files")
        final = root / ("delivery-" + stage.name)
        stage.rename(final)
        return dict(folder=str(final), files=manifest)
    finally:
        if stage.exists() and stage.resolve().parent == root:
            shutil.rmtree(stage)
