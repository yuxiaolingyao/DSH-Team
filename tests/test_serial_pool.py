import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import team, dispatch, program, coordination, engine, receipts


def task(name, role="execute", **options):
    return dict(name=name, role=role, prompt="Verify " + name, **options)


class SerialTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        directory = Path(directory).resolve()
        self.root = Path(directory) / "project"
        self.root.mkdir()
        self.enterContext(patch.object(engine, "HOME", Path(directory) / "data"))
        self.enterContext(patch.object(engine, "CLI", Path(sys.executable)))
        self.enterContext(patch("team.subprocess.Popen"))
        self.enterContext(patch("team.ThreadPoolExecutor", side_effect=AssertionError("parallel")))
        self.calls = []

    def run_jobs(self, tasks, callback):
        key = team.team_run(str(self.root), "serial", tasks=tasks, parallel=1)["id"]

        def execute(batch, folder, prompt):
            name = folder.parent.name
            self.calls.append(name)
            claim = dispatch.team_pool(key)["assigned"]
            self.assertEqual(list(claim), [name])
            self.assertTrue(claim[name].startswith(key + "/" + name + "/"))
            return callback(name, folder, prompt), 17, "session-test"

        with patch.object(engine, "execute", side_effect=execute):
            team.work(key)
        return engine.read(key)

    def test_messages(self):
        def respond(name, folder, prompt):
            if name == "source":
                return "ASK[check] verify citation\nASK[check] verify citation\nASK[source] ignored"
            self.assertIn("ASK verify citation", prompt)
            return "ACK[1] received\nREPLY[1] verified\nACK[1] late\nACK[bad] no\nREPLY[99] no"

        batch = self.run_jobs([task("source","research"), task("check",needs=["source"])], respond)
        self.assertEqual(batch["state"], "review", batch["jobs"])
        mail = coordination.team_message(batch["id"])
        self.assertEqual(len(mail["messages"]), 4)
        self.assertEqual(mail["requests"], [dict(seq=1, state="answered")])
        self.assertEqual(receipts.status(batch, []), [])
        batch["jobs"]["check"]["started"] = 10**12
        self.assertEqual(receipts.status(batch, mail["messages"])[0]["state"], "open")

    def test_failure_scope(self):
        jobs = [task("test","test",priority=90), task("next",needs=["test"]), task("free")]
        batch = self.run_jobs(jobs, lambda name,*args: "FAIL defect" if name=="test" else "ok")
        self.assertEqual(self.calls, ["test","free"], batch["jobs"])
        self.assertEqual(batch["jobs"]["next"]["state"], "blocked")
        self.assertEqual(batch["state"], "failed")
        self.assertEqual(dispatch.gate(batch,2), "paused")
        batch["jobs"]["free"]["state"]="pending"
        batch["jobs"]["test"]["summary"]="BLOCKED"
        self.assertEqual(dispatch.gate(batch,0),"failed")

    def test_mod_config(self):
        source = self.root / "config.json"
        source.write_text('{"cost":20}')

        def mutate(name, folder, prompt):
            data = json.loads((folder / source.name).read_text())
            data["cost"] += 5
            (folder / "balance.json").write_text(json.dumps(data))
            source.write_text('{"cost":30}')
            return "ok"

        batch = self.run_jobs([task("balance", inputs=[source.name],outputs=["balance.json"])], mutate)
        job = batch["jobs"]["balance"]
        self.assertEqual(job["state"],"blocked",job)
        self.assertEqual(job["manifest"],{})
        self.assertIn("Inputs changed",job["error"])
        self.assertEqual(json.loads(source.read_text())["cost"],30)

    def test_repair(self):
        def respond(name, folder, prompt):
            if name == "author":
                return "revision"
            return "FAIL missing case" if self.calls.count(name)==1 else "PASS"

        batch = self.run_jobs([task("author"), task("reviewer","review",needs=["author"],
                                                     repair="author")], respond)
        self.assertEqual(self.calls, ["author","reviewer"]*2, batch["jobs"])
        self.assertEqual(batch["state"],"review")
        self.assertEqual(batch["jobs"]["reviewer"]["parents"],{"author":2})

    def test_program(self):
        args = str(self.root),"project",[task("a"),task("b"),task("c")],500000,"preview"
        self.assertEqual(program.team_program(*args,parallel=1)["estimate"]["parallel"],1)
        with self.assertRaises(ValueError):
            program.team_program(*args,parallel=0)

    def test_refresh(self):
        from refresh_inputs import team_refresh_inputs
        source = self.root / "recipe.json"
        source.write_text("10")
        tasks = [task("recipe", inputs=[source.name], outputs=["cost.json"]),
                 task("quest", needs=["recipe"]), task("art")]
        def respond(name, folder, prompt):
            if name == "recipe":
                (folder / "cost.json").write_text((folder / source.name).read_text())
            if name == "quest":
                return (folder / "cost.json").read_text()
            return "ok"
        batch = self.run_jobs(tasks, respond)
        key = batch["id"]
        with self.assertRaises(ValueError):
            team_refresh_inputs(key,"recipe")
        source.write_text("15")
        preview = team_refresh_inputs(key,"recipe")
        self.assertEqual(preview["affected"],["recipe","quest"])
        source.write_text("20")
        with self.assertRaisesRegex(ValueError,"Stale preview"):
            team_refresh_inputs(key,"recipe",preview["confirmation"])
        preview = team_refresh_inputs(key,"recipe")
        team_refresh_inputs(key,"recipe",preview["confirmation"])
        self.assertEqual(dispatch.team_pool(key)["waiting"],{"quest":["recipe"]})
        team.team_decide(key,"resume")
        with patch.object(engine,"execute",side_effect=lambda b,f,p:(respond(f.parent.name,f,p),10,"s")):
            team.work(key)
        final = engine.read(key)
        self.assertEqual(final["jobs"]["quest"]["summary"],"20", final["jobs"])
        self.assertEqual(final["jobs"]["art"]["attempts"],1)
        team.team_decide(key,"accept","verified cost and art attempts")
        self.assertEqual(engine.read(key)["state"],"accepted")
        with self.assertRaises(ValueError):
            team_refresh_inputs(key,"sealed")

    def test_capacity(self):
        tasks = program.compose([task("a"),task("b"),task("c")])
        key = team.team_run(str(self.root),"budget",tasks=tasks,parallel=1,budget=45000,hard_budget=True)["id"]
        with patch.object(engine,"execute",return_value=("PASS",1000,"offline")):
            team.work(key)
        batch = engine.read(key)
        self.assertEqual(batch["state"],"review", batch["jobs"])
        leads = {name for name in batch["jobs"] if name.startswith("lead_")}
        self.assertEqual(len(leads),1)
        self.assertEqual(set(batch["jobs"]["chief_review"]["needs"]),{"a","b","c"} | leads)

    def test_cost_after_failure(self):
        jobs = dict(a=dict(role="test",state="blocked",summary="FAIL issue",tokens=100),
                    b=dict(role="execute",state="pending",tokens=0))
        batch = dict(id="x",parallel=1,supervised=True,budget=100,jobs=jobs)
        with patch("ledger.metrics",return_value=[]):
            self.assertEqual(dispatch.gate(batch,0),"budget")

    def test_version(self):
        batch = dict(root=str(self.root), jobs={"a":dict(state="done",attempts=2)})
        result = dict(state="done")
        dispatch.validate_result(batch,dict(parents={"a":1}),result)
        self.assertEqual(result["state"],"blocked")


if __name__ == "__main__":
    unittest.main()
