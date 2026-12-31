import json, sys, tempfile, pathlib, unittest, time
from unittest.mock import patch
import engine, team, workflows, ledger, runtime, board, artifacts


class Operations(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = pathlib.Path(directory.name).resolve()
        self.enterContext(patch.object(engine, "HOME", self.root / "data"))
        self.enterContext(patch.object(engine, "CLI", pathlib.Path(sys.executable)))
        self.here = str(self.root)

    def start(self, **kwargs):
        with patch("team.subprocess.Popen"):
            return team.team_run(self.here, "verify", **kwargs)["id"]

    def run_local(self, key, body):
        with patch.object(engine, "command", return_value=[sys.executable, "-c", body]):
            team.work(key)
        return team.team_report(key)

    def test_real_process(self):
        spec = dict(
            name="summary",
            prompt="test",
            outputs=["a.json"],
            checks=[dict(file="a.json", kind="json_equals", value=[1])],
        )
        key = self.start(tasks=[spec])
        body = """import sys
sys.stdin.read()
open("a.json","w").write("[1]")
print('{"type":"thinking","text":"private"}')
print('{"type":"status","usage":{"totalTokens":23,"cacheReadTokens":11}}')
print('{"type":"final","text":"<script>alert(1)</script>"}')
"""
        report = self.run_local(key, body)
        self.assertEqual(report["state"], "review")
        self.assertEqual(report["totalTokens"], 23)
        self.assertEqual(report["usage"][0]["cached"], 11)
        self.assertRaises(ValueError, artifacts.team_export, key)
        self.assertIn("+[1]", artifacts.team_diff(key, "summary", "a.json")["diff"])
        team.team_decide(key, "accept", "verified")
        exported = artifacts.team_export(key)
        self.assertEqual((pathlib.Path(exported["folder"]) / "a.json").read_text(), "[1]")
        html = pathlib.Path(board.team_board(key)["path"]).read_text(encoding="utf8")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        events = ledger.team_events(key)
        self.assertFalse(ledger.team_events(key, events["cursor"])["events"])
        self.assertNotIn("private", json.dumps([report, events]))
        (pathlib.Path(report["jobs"]["summary"]["folder"]) / "a.json").write_text("[]")
        self.assertRaises(ValueError, artifacts.team_export, key)

    def test_failed_process(self):
        key = self.start()
        report = self.run_local(key, "import sys;sys.stdin.read();sys.exit(7)")
        self.assertEqual(report["state"], "failed")
        self.assertIn("7", report["jobs"]["worker"]["error"])

    def test_timeout(self):
        folder = self.root / "task" / "1"
        folder.mkdir(parents=True)
        start = time.monotonic()
        with patch.object(engine, "command", return_value=[sys.executable, "-c", "import time;time.sleep(50)"]):
            self.assertRaises(TimeoutError, runtime.run, {"timeout": 1}, folder, "task")
        self.assertLess(time.monotonic() - start, 10)

    def test_memory(self):
        ledger.team_memory(self.here, "format", "JSON")
        self.assertEqual(ledger.team_memory(self.here), {"format": "JSON"})
        key = self.start(notes=["format"])
        self.assertIn("JSON", engine.read(key)["context"])
        ledger.team_memory(self.here, "format", "")
        self.assertRaises(ValueError, ledger.context, self.here, ["format"])
        self.assertRaises(ValueError, ledger.team_memory, self.here, "", "bad")

    def test_workflow(self):
        for mode, size in (("direct", 1), ("development", 2), ("crosscheck", 2), ("research", 3)):
            result = workflows.team_dispatch(self.here, "goal", mode, outputs=["a", "b"], preview=True)
            self.assertEqual(len(result["tasks"]), size)
        self.assertRaises(ValueError, workflows.team_dispatch, self.here, "x", "development")
        self.assertRaises(ValueError, workflows.team_dispatch, self.here, "x", "other")
        workflows.team_template(self.here, "two", result["tasks"])
        self.assertIn("two", workflows.team_template(self.here)["names"])
        self.assertEqual(workflows.team_template(self.here, "two")["tasks"], result["tasks"])
        with patch("team.subprocess.Popen"):
            batch = workflows.team_template(self.here, "two", goal="sample")
            self.assertEqual(batch["state"], "running")
            self.assertIn("id", workflows.team_dispatch(self.here, "work"))

    def test_input_drift(self):
        path = self.root / "input.txt"
        path.write_text("before")
        key = self.start(inputs=[path.name])
        path.write_text("after")
        with patch.object(engine, "execute") as call:
            team.work(key)
            call.assert_not_called()
        self.assertEqual(team.task_status(key)["state"], "failed")

    def test_rules(self):
        (self.root / "f").write_text("OK")
        for kind, value in (("contains", "O"), ("excludes", "X"), ("equals", "OK"), ("min_bytes", 2)):
            spec = dict(outputs=["f"], checks=[dict(file="f", kind=kind, value=value)])
            artifacts.validate_checks(spec)
            self.assertIn("f", artifacts.verify(self.root, spec))
        spec["checks"][0]["value"] = 3
        self.assertRaises(ValueError, artifacts.verify, self.root, spec)
        spec["checks"][0]["kind"] = "shell"
        self.assertRaises(ValueError, artifacts.validate_checks, spec)
        self.assertRaises(ValueError, artifacts.validate_checks, dict(checks=[{}]))

    def test_slots(self):
        with runtime.slot(self.root, 1) as first:
            with runtime.slot(self.root, 1) as second:
                self.assertTrue(first)
                self.assertFalse(second)
