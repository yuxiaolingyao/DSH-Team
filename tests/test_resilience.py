"""Fault-injection and bounded parallelism with local deterministic child processes."""

import json, os, sys, subprocess, threading, time, tempfile, unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from pathlib import Path
import engine, guardian, team, ledger, policy
from contextlib import contextmanager


@contextmanager
def isolated():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with patch.object(engine, "HOME", root / "data"), patch.object(engine, "CLI", Path(sys.executable)):
            with patch.dict(os.environ, DSH_TEAM_HOME=str(engine.HOME), DSH_TEAM_CLI=sys.executable):
                yield root


def batch(root, count):
    tasks = [dict(name="job" + str(i), prompt="local") for i in range(count)]
    with patch("team.subprocess.Popen"):
        return team.team_run(str(root), "local", tasks, parallel=6)["id"]


def run_pressure(batches, width):
    with isolated() as root:
        ids = [batch(root, width) for _ in range(batches)]
        code = """import time,sys,json
sys.stdin.read()
start=time.time_ns()
time.sleep(.08)
print(json.dumps(dict(type='final',text=str(start)+','+str(time.time_ns()))))
"""
        started = time.monotonic()
        with patch.object(engine, "command", return_value=[sys.executable, "-c", code]):
            with ThreadPoolExecutor(min(8, batches)) as pool:
                list(pool.map(team.work, ids))
        ticks = []
        for key in ids:
            report = team.team_report(key)
            if report["state"] != "review":
                raise AssertionError(report["state"])
            for job in report["jobs"].values():
                begin, end = map(int, job["summary"].split(","))
                ticks.extend([(begin, 1), (end, -1)])
        peak = live = 0
        for _, delta in sorted(ticks):
            live += delta
            peak = max(live, peak)
        return dict(
            jobs=len(ticks) // 2, batches=batches, peak=peak, seconds=round(time.monotonic() - started, 2)
        )


class Recovery(unittest.TestCase):
    def test_guardian_with_actual_crash(self):
        with isolated() as root:
            key = batch(root, 1)
            real = subprocess.Popen
            commands = iter(
                [
                    "import os;os._exit(11)",
                    """import sys,engine,team
engine.command=lambda:[sys.executable,'-c','import sys;sys.stdin.read();print(\\'{"type":"final","text":"recovered"}\\')']
team.work(sys.argv[1])""",
                ]
            )

            def launch(args, **kwargs):
                return real([sys.executable, "-c", next(commands), key], **kwargs)

            with patch("guardian.subprocess.Popen", side_effect=launch):
                guardian.supervise(key, engine.read(key)["started"])
            report = team.team_report(key)
            self.assertEqual(report["recoveries"], 1)
            self.assertEqual(report["jobs"]["job0"]["summary"], "recovered")

    def test_step_boundary(self):
        with isolated() as root:
            key = batch(root, 1)
            command = [
                sys.executable,
                "-c",
                "import sys;sys.stdin.read();print("
                + repr(json.dumps(dict(type="status", phase="step_start", step=21)))
                + ")",
            ]
            with patch.object(engine, "command", return_value=command):
                team.work(key)
            self.assertIn("step limit", team.team_report(key)["jobs"]["job0"]["error"])

    def test_negative_review(self):
        with isolated() as root:
            with patch("team.subprocess.Popen"):
                key = team.team_run(str(root), "verify", [dict(name="audit", prompt="review", role="review")])[
                    "id"
                ]
            with patch.object(engine, "execute", return_value=("FAIL missing evidence", 1, "session")):
                team.work(key)
            self.assertEqual(team.task_status(key)["tasks"]["audit"], "blocked")

    def test_interrupt_process(self):
        with isolated() as root:
            key = batch(root, 1)

            def interrupt():
                deadline = time.monotonic() + 10
                while not ledger.metrics(key) and time.monotonic() < deadline:
                    time.sleep(0.05)
                team.team_pause(key, interrupt=True)

            caller = threading.Thread(target=interrupt)
            caller.start()
            command = [sys.executable, "-c", "import time;time.sleep(30)"]
            with patch.object(engine, "command", return_value=command):
                team.work(key)
            caller.join()
            self.assertEqual(team.task_status(key)["state"], "paused")
            self.assertEqual(team.task_status(key)["tasks"]["job0"], "interrupted")

    def test_readonly_and_failed_reason(self):
        with isolated() as root:
            key = batch(root, 1)
            command = [
                sys.executable,
                "-c",
                "import sys;sys.stdin.read();assert 'read-only' in sys.argv;print('{}')",
                "headless",
                "workspace-write",
            ]
            command[2] = command[2].replace(
                "{}", json.dumps({"type": "final", "reason": {"kind": "failed"}, "text": "false positive"})
            )
            with patch.object(engine, "command", side_effect=lambda: command.copy()):
                team.work(key)
            self.assertIn("DSH failed (0)", team.team_report(key)["jobs"]["job0"]["error"])

    def test_symlink_detection_without_privilege(self):
        with isolated() as root:
            (root / "example").write_text("example")
            real = policy._is_link
            with patch("policy._is_link", side_effect=lambda p: Path(p).name == "example" or real(p)):
                self.assertRaises(ValueError, policy.snapshot, root)


if __name__ == "__main__":
    result = run_pressure(12, 12)
    print(json.dumps(result))
    assert 1 < result["peak"] <= 6 and result["jobs"] == 144
