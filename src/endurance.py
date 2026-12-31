"""Exercise the installed scheduler with isolated SQLite databases and synthetic workers."""
import json, os, sys, time, tempfile, threading, subprocess
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import engine, team, live, strategy, ledger


def exercise(count):
    lock = threading.Lock()
    seen = set()
    current = peak = 0
    gate = threading.Barrier(6,timeout=10)
    def worker(batch, job):
        nonlocal current, peak
        with lock:
            identity = (batch["id"], job["name"])
            assert identity not in seen
            seen.add(identity)
            current += 1
            peak = max(current, peak)
        if int(job["name"][1:]) < 6:
            gate.wait()
        time.sleep(0.003)
        with lock:
            current -= 1
        return dict(state="done", summary="OK", tokens=1)
    with tempfile.TemporaryDirectory() as tmp, patch.object(engine,"HOME",Path(tmp)/"db"):
        live.initialize()
        ledger.initialize()
        with patch.object(engine,"attempt",worker), ThreadPoolExecutor(6) as pool:
            for batch in range(count):
                simulate(tmp, batch, pool)
    assert peak == 6 and len(seen) == count*30
    return dict(tasks=len(seen), peak=peak)


def simulate(tmp, index, pool):
    specs = [dict(name=f"w{i}",prompt="test",needs=[f"w{i-6}"] if i>=6 else []) for i in range(30)]
    jobs = team.supervisor.init_jobs(Path(tmp),specs)
    batch = dict(id=str(index),jobs=jobs,order=strategy.plan(jobs)["order"],state="running",
                 parallel=6,started=time.time(),root=tmp)
    engine.query("INSERT INTO teams(id,data) VALUES(?,?)",batch["id"],json.dumps(batch))
    active={}
    while batch["state"]=="running":
        team.schedule(batch,pool,active)
        engine.save(batch)
        time.sleep(.002)
    assert engine.read(str(index))["state"]=="done"


def monitor(path):
    start = last = time.monotonic()
    while True:
        now = time.monotonic()
        row = dict(time=time.time(),elapsed=now-start,gap=now-last,pid=os.getpid())
        run = subprocess.run([sys.executable,__file__,"cycle"],capture_output=True,timeout=45)
        row.update(ok=run.returncode==0,report=run.stdout.decode().strip(),error=run.stderr.decode(errors="replace")[-500:])
        with path.open("a",encoding="utf8") as output:
            print(json.dumps(row),file=output,flush=True)
        if not row["ok"] or now-start>=86400:
            break
        last=now
        time.sleep(max(0,60-(time.monotonic()-now)))


if __name__=="__main__":
    if sys.argv[1]=="monitor":
        monitor(Path(sys.argv[2]))
    else:
        print(json.dumps(exercise(34 if sys.argv[1]=="stress" else 1)))
