"""Bounded DSH runner for Windows. The Job object owns the complete child tree."""

import json, queue, re, subprocess, threading, time
from contextlib import contextmanager
import msvcrt
import win32api, win32job
import engine as db
import ledger, safeguards, live, fleet


@contextmanager
def slot(root, count=6):
    root.mkdir(exist_ok=True, parents=True)
    for index in range(count):
        with (root / f"{index}.lock").open("a+b") as stream:
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                continue
            yield True
            return
    yield False


@contextmanager
def owned(command, folder):
    handle = win32job.CreateJobObject(None, "")
    try:
        level = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(handle, level)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(handle, level, info)
        process = subprocess.Popen(command, cwd=folder, stdin=-1, stdout=-1, stderr=-1, creationflags=db.FLAGS)
        try:
            win32job.AssignProcessToJobObject(handle, int(process._handle))
            yield process
        finally:
            win32job.TerminateJobObject(handle, 1)
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            for stream in (process.stdout, process.stderr, process.stdin):
                stream.close()
    finally:
        win32api.CloseHandle(handle)


def pump(stream, messages, errors):
    try:
        for line in stream:
            if errors is not None:
                errors.extend(re.findall(rb"\b[A-Z][A-Z_]{5,}\b", line))
                del errors[:-3]
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("type") in ("session", "status", "final"):
                messages.put(item)
    finally:
        if errors is None:
            messages.put(None)


def monitor(team, key, process, messages, deadline):
    offset = team.get("offset",{})
    tokens, cached, step = (offset.get(field,0) for field in ("tokens","cached","step"))
    final = None
    last = time.monotonic()
    while True:
        live.check(team, key)
        fleet.heartbeat(team,key)
        now = time.monotonic()
        safeguards.enforce(team)
        if "id" in team and db.stopped(team["id"]):
            raise InterruptedError("Stopped by supervisor")
        if now > deadline or now - last > team.get("stall", 300):
            raise TimeoutError("Task timeout or missing DSH progress")
        try:
            item = messages.get(timeout=0.5)
        except queue.Empty:
            continue
        if item is None:
            break
        last = now
        if item.get("type") == "session":
            if team.get("resume_id") and item.get("sessionId") != team["resume_id"]:
                raise RuntimeError("Wrong session identity")
            live.checkpoint(key, item.get("sessionId"))
            continue
        if item.get("type") == "final":
            final = item
            continue
        usage = item.get("usage") or {}
        tokens += int(usage.get("totalTokens", 0))
        cached += int(usage.get("cacheReadTokens", 0))
        step = offset.get("step",0)+item["step"] if item.get("step") else step
        ledger.meter(key, step, tokens, cached, str(item.get("phase", "")))
        if item.get("phase") == "step_start" and step > team.get("step_limit", 20):
            raise RuntimeError("Worker step limit reached. Inspect work and narrow the task.")
    process.wait(timeout=max(0.1, deadline - time.monotonic()))
    return tokens, final


def run(team, folder, prompt):
    ledger.initialize()
    live.initialize()
    key = (team.get("id", "test"), folder.parent.name, int(folder.name) if folder.name.isdigit() else 1)
    if folder.name == "workspace" and folder.parent.name in team.get("jobs", {}):
        key = (*key[:2], team["jobs"][key[1]]["attempts"])
    import dialogue
    return dialogue.run(team,key,folder,prompt,invoke)


def invoke(team,key,folder,prompt):
    with fleet.ticket(team,key) as token:
        return queued(dict(team,_ticket=token),key,folder,prompt)


def queued(team,key,folder,prompt):
    limit = time.monotonic() + team["timeout"]
    while time.monotonic() < limit:
        live.check(team, key)
        safeguards.enforce(team)
        if "id" in team and db.stopped(team["id"]):
            raise InterruptedError("Stopped while queued")
        if not fleet.eligible(team["_ticket"]):
            time.sleep(.2)
            continue
        with slot(db.HOME / "slots") as acquired:
            if acquired:
                fleet.activate(team["_ticket"])
                return launch(team, key, folder, prompt, limit)
        time.sleep(0.5)
    raise TimeoutError("Global concurrency queue timed out")


def launch(team, key, folder, prompt, deadline):
    messages = queue.Queue()
    errors = []
    import extensions
    job = team.get("jobs", {}).get(key[1], {})
    command=extensions.command(job,db.command)
    if not job.get("outputs") and "workspace-write" in command:
        command[command.index("workspace-write")] = "read-only"
    if team.get("resume_id"):
        command[-1:-1] = ["--session-id", team["resume_id"]]
    import initiative
    with initiative.launch_at(team,job,folder) as actual, owned(command, actual) as process:
        if not team.get("offset"):
            ledger.meter(key, 0, 0, 0, "launch")
        threads = [
            threading.Thread(target=pump, args=(stream, messages, target), daemon=True)
            for stream, target in ((process.stdout, None), (process.stderr, errors))
        ]
        for thread in threads:
            thread.start()
        process.stdin.write(prompt.encode("utf-8"))
        process.stdin.close()
        tokens, final = monitor(team, key, process, messages, deadline)
        for thread in threads:
            thread.join(timeout=1)
        reason = final.get("reason") if final else None
        kind = reason.get("kind") if isinstance(reason, dict) else reason
        if process.returncode or not final or (kind != "completed" and "headless" in command):
            raise RuntimeError(f"DSH failed ({process.returncode}) {errors[-3:]}")
        return final.get("text", ""), tokens, final.get("sessionId")
