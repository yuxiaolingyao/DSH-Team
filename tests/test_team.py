import unittest, tempfile, graphlib, sys
from pathlib import Path
from unittest.mock import patch
import team, engine as e


class Suite(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.object(e, "HOME", self.root / "data"))
        self.enterContext(patch.object(e, "CLI", Path(sys.executable)))
        self.spec = [
            dict(name="a", prompt="write", outputs=["x.py"], inputs=["y.json"]),
            dict(name="b", prompt="test", needs=["a"]),
        ]
        (self.root / "y.json").write_text("{}")

    def submit(self):
        with patch("team.subprocess.Popen"):
            return team.team_create(str(self.root), self.spec)["id"]

    def simulate(self, key, callback):
        with patch.object(e, "execute", side_effect=callback), patch("team.time.sleep", return_value=None):
            team.work(key)
        return team.team_report(key)

    def test_flow(self):
        def run(batch, path, prompt):
            if path.parent.name == "a":
                self.assertTrue((path / "y.json").exists())
                (path / "x.py").write_text("x=1")
            self.assertEqual((path / "x.py").read_text(), "x=1")
            return "OK", 12, "s"

        key = self.submit()
        self.assertEqual(team.team_resume(key)["state"], "running")
        self.assertEqual(team.task_wait(key, 0)["state"], "running")
        self.assertEqual(self.simulate(key, run)["totalTokens"], 24)
        self.assertEqual(team.team_list(str(self.root))[0]["state"], "done")
        self.assertEqual(team.team_resume(key)["state"], "done")
        with patch("team.subprocess.Popen"):
            team.team_resume(key, {"a": "fix"})
        self.assertEqual(self.simulate(key, run)["jobs"]["b"]["attempts"], 2)
        self.assertRaises(ValueError, team.team_resume, key, {"a": "again"})

    def test_failure(self):
        key = self.submit()
        report = self.simulate(key, lambda *args: ("no output", 2, "s"))
        self.assertEqual(report["jobs"]["a"]["attempts"], 2)
        self.assertEqual(report["jobs"]["b"]["state"], "blocked")
        self.assertRaises(ValueError, team.team_resume, key, {"missing": "why"})

    def test_cancel(self):
        key = self.submit()
        team.task_cancel(key)
        self.assertEqual(self.simulate(key, None)["state"], "cancelled")
        self.assertRaises(ValueError, e.read, "unknown")

    def test_validation(self):
        for file in ["../x", "C:/x", "", "/temp"]:
            self.assertRaises(ValueError, e.path_at, self.root, file)
        self.assertRaises(ValueError, team.team_create, ".", [])
        self.assertRaises(ValueError, e.validate, self.root, self.spec * 2)
        self.spec[0]["needs"] = ["b"]
        self.assertRaises(graphlib.CycleError, e.validate, self.root, self.spec)
        self.spec[0]["needs"] = ["unknown"]
        self.assertRaises(ValueError, e.validate, self.root, self.spec)

    def test_events(self):
        data = b'noise\n{"type":"status","usage":{"totalTokens":4}}\n{"type":"final","text":"OK"}'
        self.assertEqual(e.parse(data, b"", 0), ("OK", 4, None))
        self.assertRaises(RuntimeError, e.parse, b"", b"MISSING_CREDENTIAL", 1)
        with patch.object(
            e, "command", return_value=[sys.executable, "-c", "print(" + repr(data.decode()) + ")"]
        ):
            self.assertEqual(e.execute({"timeout": 10}, self.root, "task")[0], "OK")
