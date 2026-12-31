import http.client, json, sys, threading, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import engine, guardian, team, console_server, planner, coordination, safeguards, ledger


class Platform(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.here = str(self.root)
        self.enterContext(patch.object(engine, "HOME", self.root / "data"))
        self.enterContext(patch.object(engine, "CLI", Path(sys.executable)))
        self.popen = self.enterContext(patch("team.subprocess.Popen"))
        self.enterContext(patch("team.time.sleep", return_value=None))
        self.key = team.team_run(self.here, "demo", request_id="once")["id"]

    def work(self, answer="ok"):
        with patch.object(engine, "execute", return_value=(answer, 13, "test")):
            team.work(self.key)
        return team.team_report(self.key)

    def test_once(self):
        self.assertEqual(team.team_run(self.here, "demo", request_id="once")["id"], self.key)
        self.assertEqual(self.popen.call_count, 1)
        self.assertRaises(ValueError, team.team_run, self.here, "changed", request_id="once")
        self.assertRaises(ValueError, safeguards.identity, self.here, " ")
        self.assertEqual(safeguards.team_health()["database"], "ok")
        self.assertRaises(ValueError, safeguards.team_recover, self.key)

    def test_budget(self):
        batch = engine.read(self.key)
        batch.update(hard_budget=True, budget=5)
        engine.save(batch)
        ledger.meter((self.key, "worker", 1), 1, 9, 1, "step_end")
        self.assertRaises(safeguards.BudgetStop, safeguards.enforce, batch)
        self.assertRaises(safeguards.BudgetStop, safeguards.enforce, batch)
        self.assertEqual(self.work()["state"], "budget")
        self.assertRaises(ValueError, team.team_resume, self.key)
        team.team_decide(self.key, "resume", budget=100)
        self.assertEqual(self.work()["state"], "review")

    def test_recovery(self):
        batch = engine.read(self.key)
        batch["jobs"]["worker"].update(state="running", attempts=1)
        engine.save(batch)
        self.assertFalse(guardian.recover(self.key, 0))
        self.assertTrue(guardian.recover(self.key, batch["started"]))
        self.assertFalse(guardian.recover(self.key, batch["started"]))
        self.assertEqual(engine.read(self.key)["state"], "interrupted")
        self.assertEqual(safeguards.team_recover(self.key)["state"], "running")
        self.assertEqual(self.work()["jobs"]["worker"]["attempts"], 2)

    def test_prevent_expansion(self):
        self.key = planner.team_plan(self.here, "g", limit=2)["id"]

        def write(batch, folder, prompt):
            (folder / "plan.json").write_text(json.dumps([dict(name="x", prompt="read", inputs=["unlisted"])]))
            return "ok", 8, "s"

        with patch.object(engine, "execute", side_effect=write):
            team.work(self.key)
        self.assertRaises(ValueError, planner.team_proposal, self.key)

    def test_proposal(self):
        self.key = planner.team_plan(self.here, "g", budget=25)["id"]

        def write(batch, folder, prompt):
            (folder / "plan.json").write_text(json.dumps([dict(name="x", prompt="g")]))
            return "ok", 8, "s"

        with patch.object(engine, "execute", side_effect=write):
            team.work(self.key)
        self.assertEqual(planner.team_proposal(self.key)["goal"], "g")
        self.assertRaises(ValueError, planner.team_proposal, self.key, True)
        key = planner.team_proposal(self.key, True, "verified")["id"]
        self.assertEqual(key, planner.team_proposal(self.key, True, "verified")["id"])
        self.assertEqual(engine.read(key)["budget"], 17)

    def test_delivery(self):
        self.key = team.team_run(
            self.here, "x", tasks=[dict(name="a", prompt="ask"), dict(name="b", needs=["a"], prompt="reply")]
        )["id"]
        captured = []

        def send(batch, folder, prompt):
            captured.append(prompt)
            return "SEND[b] confirm" if folder.parent.name == "a" else "confirmed", 10, "s"

        coordination.team_message(self.key, "a", "first")
        with patch.object(engine, "execute", side_effect=send):
            team.work(self.key)
        self.assertIn("first", captured[0])
        self.assertIn("confirm", captured[1])
        self.assertEqual(len(coordination.recent(self.key)), 2)
        team.team_decide(self.key, "accept", "passed")
        self.assertTrue(coordination.team_history(self.here)[0]["accepted"])
        self.assertRaises(ValueError, coordination.team_message, self.key, "a", "late")

    def test_scope_guard(self):
        def changed(batch, folder, prompt):
            (folder / "extra").write_text("oops")
            return "ok", 5, "a"

        with patch.object(engine, "execute", side_effect=changed):
            team.work(self.key)
        self.assertIn("undeclared", team.team_report(self.key)["jobs"]["worker"]["error"])

    def test_gates(self):
        for mode, name, text in [
            ("csv", "a.csv", "a,a\n1,1"),
            ("csv", "a.csv", "a,b\n1"),
            ("python", "a.py", "def f():\n" + "    pass\n" * 55),
            ("json", "a.json", '{"a":1,"a":2}'),
            ("json", "a.json", "NaN"),
            ("markdown", "a.md", chr(96) * 3),
        ]:
            (self.root / name).write_text(text)
            job = dict(quality=[mode], outputs=[name])
            safeguards.validate(job)
            self.assertRaises(ValueError, safeguards.quality, self.root, job)
        self.assertRaises(ValueError, safeguards.validate, dict(quality=["shell"]))
        self.assertRaises(ValueError, safeguards.validate, dict(quality=["python"]))
        self.assertRaises(ValueError, engine.path_at, self.root, "credentials.json")

    def test_api(self):
        self.work()
        server = console_server.create_server(self.key)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def call(path, body=None, token=None, origin=None):
            conn = http.client.HTTPConnection(server.host, timeout=4)
            headers = {"X-Team-Key": token or "", "Content-Type": "application/json"}
            if origin:
                headers["Origin"] = origin
            conn.request("GET" if body is None else "POST", path, json.dumps(body) if body else None, headers)
            response = conn.getresponse()
            data = response.read()
            conn.close()
            return response.status, data

        self.assertEqual(call("/")[0], 200)
        self.assertEqual(call("/api")[0], 403)
        self.assertEqual(call("/api", token=server.token, origin="http://example.org")[0], 403)
        self.assertEqual(json.loads(call("/api", token=server.token)[1])["team"]["id"], self.key)
        self.assertEqual(call("/action", {"action": "cancel"})[0], 403)
        self.assertEqual(
            call("/action", {"action": "message", "task": "worker", "note": "ok"}, server.token)[0], 200
        )
        self.assertEqual(call("/action", {"action": "accept"}, server.token)[0], 400)
        self.assertEqual(call("/action", {"action": "accept", "note": "verified"}, server.token)[0], 200)
        self.assertEqual(team.task_status(self.key)["state"], "accepted")
