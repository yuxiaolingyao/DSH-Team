import time
import unittest
from unittest.mock import patch
import team, engine, cooperate, dialogue, initiative, ledger
import test_serial_pool as harness


class Initiative(unittest.TestCase):
    setUp=harness.SerialTests.setUp

    def batch(self):
        tasks=[harness.task(name) for name in ("a","b","c","d")]
        tasks.append(harness.task("judge","review",needs=["a"]))
        key=cooperate.team_cooperate(str(self.root),"test",tasks,"new",90000,1,
                                     preview=False,autonomy=True)["id"]
        return engine.read(key)

    def test_dynamic(self):
        batch=self.batch()
        jobs=batch["jobs"]
        jobs["a"].update(state="done",summary="SPAWN[helper,research] check\nLINK[b,c]\nMOVE[b,c,d]")
        cooperate.receive(batch,jobs["a"])
        cooperate.reconcile(batch,{})
        self.assertEqual(jobs["judge"]["needs"],["a","helper"])
        self.assertEqual(jobs["c"]["needs"],["d"])
        initiative.redirect(batch,"UNLINK",["d","c"])
        self.assertFalse(jobs["c"]["needs"])
        with self.assertRaises(ValueError):
            initiative.redirect(batch,"UNLINK",["a","judge"])
        for name,role in [("helper","review"),("x","build")]:
            with self.assertRaises(ValueError):
                initiative.spawn(batch,"a",name,role,"check")
        batch["budget"]=1
        with self.assertRaises(ValueError):
            initiative.spawn(batch,"a","extra","test","check")

    def test_file_delivery(self):
        import artifacts
        from pathlib import Path
        tasks=[harness.task("recipe","build",outputs=["cost.json"]),
               harness.task("quest","build",needs=["recipe"],outputs=["goal.json"]),
               harness.task("audit","review",needs=["quest"])]
        key=cooperate.team_cooperate(str(self.root),"cost",tasks,"delivery",50000,1,
                                     preview=False,autonomy=True)["id"]
        def execute(batch,folder,prompt):
            name=folder.parent.name
            if name=="recipe":
                self.assertIn("可选 ['quest']",prompt)
                (folder/"cost.json").write_text("7")
                return "CLAIM[quest]",10,"session-builder"
            if name=="quest":
                self.assertEqual(batch["resume_id"],"session-builder")
                with initiative.launch_at(batch,batch["jobs"][name],folder) as cwd:
                    self.assertEqual(cwd.parent.name,"recipe")
                    cost=int((cwd/"cost.json").read_text())
                    (cwd/"goal.json").write_text(str(cost*3))
                return "CLAIM[audit]",10,"session-builder"
            self.assertIsNone(batch["resume_id"])
            self.assertEqual((folder/"goal.json").read_text(),"21")
            return "PASS",10,"session-review"
        with patch.object(engine,"execute",side_effect=execute):
            team.work(key)
        batch=engine.read(key)
        self.assertEqual(batch["state"],"review",batch["jobs"])
        with self.assertRaises(ValueError):
            artifacts.team_export(key)
        team.team_decide(key,"accept","verified 7*3")
        delivery=Path(artifacts.team_export(key)["folder"])
        self.assertEqual((delivery/"goal.json").read_text(),"21")
        self.assertEqual((delivery/"cost.json").read_text(),"7")
        self.assertFalse((self.root/"goal.json").exists())

    def test_session(self):
        batch=self.batch()
        source=batch["jobs"]["a"]
        source.update(session="session-q",state="done",summary="CLAIM[b]\nCLAIM[c]")
        cooperate.receive(batch,source)
        job=batch["jobs"]["b"]
        self.assertNotIn("inherited",batch["jobs"]["c"])
        job["attempts"]=1
        base=engine.HOME/batch["id"]
        (base/"a").mkdir(parents=True,exist_ok=True)
        folder=base/"b"/"workspace"
        folder.mkdir(parents=True)
        with initiative.launch_at(batch,job,folder) as cwd:
            self.assertEqual(cwd.parent.name,"a")
        self.assertTrue(folder.is_dir())
        with initiative.launch_at(batch,source,folder) as cwd:
            self.assertEqual(cwd,folder)

    def test_more_than_three(self):
        batch=self.batch()
        batch["step_limit"]=8
        batch["cooperation"]["peers"]={"a":"b"}
        key=batch["id"],"a",1
        ledger.meter(key,1,12,0,"turn_end")
        results=iter(["MORE question"]*4+["settled","answer"])
        def invoke(*args):
            return next(results),12,"session-q"
        with patch.object(dialogue,"exchange",return_value="reply") as exchange:
            self.assertEqual(dialogue.run(batch,key,None,"task",invoke)[0],"answer")
            self.assertEqual(exchange.call_count,5)

    def test_turns(self):
        batch=self.batch()
        batch["cooperation"]["peers"]={"a":"b"}
        key=batch["id"],"a",1
        ledger.meter(key,1,12,0,"turn_end")
        results=iter(["MORE query","ok","finished"])
        def invoke(*args):
            return next(results),12,"session-q"
        with patch.object(dialogue,"exchange",side_effect=["yes","fine"]):
            result=dialogue.run(batch,key,None,"task",invoke)
        self.assertEqual(result[0],"finished")


if __name__=="__main__":
    unittest.main()
