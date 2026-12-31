import sys, time, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import team, engine


class Decisions(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.enterContext(patch.object(engine, "HOME", self.root / "state"))
        self.enterContext(patch.object(engine, "CLI", Path(sys.executable)))
        self.enterContext(patch("team.subprocess.Popen"))
        self.enterContext(patch("team.time.sleep", return_value=None))
        self.worker = self.enterContext(patch("engine.execute", return_value=("ok", 20, "session")))
        tasks = [
            dict(name="plan", prompt="plan", checkpoint=True),
            dict(name="apply", prompt="apply", needs=["plan"]),
        ]
        self.key = team.team_run(str(self.root), "goal", tasks)["id"]

    def advance(self, state):
        team.work(self.key)
        self.assertEqual(team.task_status(self.key)["state"], state)

    def test_checkpoints(self):
        self.advance("review")
        self.assertEqual(self.worker.call_count, 1)
        self.assertRaises(ValueError, team.team_decide, self.key, "accept", "not ready")
        self.assertRaises(ValueError, team.team_decide, self.key, "approve")
        team.team_decide(self.key, "revise", feedback={"plan": "simplify"})
        self.advance("review")
        self.assertIn("simplify", self.worker.call_args.args[-1])
        team.team_decide(self.key, "approve", "consistent")
        self.advance("review")
        self.assertEqual(self.worker.call_count, 3)
        team.team_decide(
            self.key, "extend", extra=[dict(name="audit", role="review", needs=["apply"], prompt="inspect")]
        )
        self.advance("review")
        self.assertIn("ok", self.worker.call_args.args[-1])
        self.assertEqual(team.team_decide(self.key, "accept", "tested")["state"], "accepted")
        self.assertRaises(ValueError, team.team_resume, self.key)

    def test_pause(self):
        self.assertRaises(ValueError, team.team_decide, self.key, "revise", feedback={"plan": "x"})
        team.team_pause(self.key)
        self.advance("paused")
        self.assertFalse(self.worker.called)
        team.team_resume(self.key)
        team.team_pause(self.key, interrupt=True)
        self.assertTrue(engine.stopped(self.key))
        self.advance("paused")
        self.assertEqual(team.task_cancel(self.key)["state"], "cancelled")

    def test_blocked(self):
        self.worker.return_value = ("BLOCKED missing input", 5, "session")
        self.advance("failed")
        self.assertIn("missing input", team.task_status(self.key)["attention"]["plan"]["evidence"])
        self.assertEqual(self.worker.call_count, 1)

    def test_budget(self):
        tasks = [dict(name="first", prompt="x"), dict(name="next", prompt="y", needs=["first"])]
        self.key = team.team_run(str(self.root), "demo", tasks, budget=10)["id"]
        self.advance("budget")
        self.assertEqual(self.worker.call_count, 1)
        team.team_decide(self.key, "resume", budget=100)
        self.advance("review")
        self.assertEqual(self.worker.call_count, 2)

    def test_recovery(self):
        snapshot = team.editable(self.key)
        batch = engine.read(self.key)
        batch["heartbeat"] = time.time() - 120
        engine.save(batch)
        self.assertRaises(RuntimeError, team.persist, snapshot)
        self.assertEqual(team.task_status(self.key)["state"], "interrupted")
        team.team_resume(self.key)
        self.assertRaises(RuntimeError, engine.save, batch)
        self.advance("review")

    def test_invalid(self):
        for name in ["CON", "../secret", ".env", "a/.git/config"]:
            self.assertRaises(ValueError, engine.path_at, self.root, name)
        for spec in [dict(role="root"), dict(checkpoint="yes"), dict(bad="field")]:
            self.assertRaises(
                ValueError, team.team_run, str(self.root), "goal", [dict(name="a", prompt="b", **spec)]
            )
        self.assertRaises(ValueError, team.team_run, str(self.root), "")
        self.assertRaises(ValueError, team.team_run, str(self.root), "goal", [], ["x"])

    def test_standalone(self):
        self.key = team.team_run(str(self.root), "summarize")["id"]
        self.advance("review")
        self.assertIn("summarize", self.worker.call_args.args[-1])
        self.assertEqual(team.task_status(self.key)["tokens"], 20)
