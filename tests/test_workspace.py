import tempfile, sys, unittest
from pathlib import Path
from unittest.mock import patch
import engine, team, live, workspace, runtime, policy, supervisor


class Workspaces(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(engine, "HOME", self.root / "data"))
        self.enterContext(patch.object(engine, "CLI", Path(sys.executable)))
        self.enterContext(patch("team.subprocess.Popen"))
        (self.root / "in.txt").write_text("source")
        task = dict(name="writer", prompt="write", inputs=["in.txt"], outputs=["out.json"])
        self.key = team.team_run(str(self.root),"test",tasks=[task])["id"]
        self.batch = engine.read(self.key)
        self.job = self.batch["jobs"]["writer"]
        self.folder = engine.HOME / self.key / "writer" / "workspace"
        self.job.update(attempts=1,state="running")
        self.first = (self.key,"writer",1)

    def step(self, fn):
        with patch.object(engine,"execute",side_effect=fn):
            result = engine.attempt(self.batch,self.job)
        self.job.update(result)
        self.job["attempts"] += 1
        return result

    def partial(self, batch, folder, prompt):
        self.assertEqual(folder,self.folder)
        live.checkpoint(self.first,"session-test")
        (folder / "out.json").write_text("{")
        raise InterruptedError()

    def finish(self, batch, folder, prompt):
        self.assertEqual(folder,self.folder)
        self.assertEqual(batch["resume_id"],"session-test")
        self.assertEqual((folder / "out.json").read_text(),"{")
        (folder / "out.json").write_text("{}")
        return "OK",10,"session-test"

    def test_resume(self):
        self.assertEqual(self.step(self.partial)["state"],"interrupted")
        self.assertEqual(self.step(self.finish)["state"],"done")
        self.assertEqual((self.folder.parent / "1/out.json").read_text(),"{")
        self.assertEqual((self.folder.parent / "2/out.json").read_text(),"{}")

    def test_tamper(self):
        self.step(self.partial)
        (self.folder.parent / "1/out.json").write_text("tampered")
        self.assertIn("Snapshot",self.step(self.finish)["error"])

    def test_source_drift(self):
        self.step(self.partial)
        (self.root/"in.txt").write_text("new source")
        self.assertIn("dependencies changed",self.step(self.finish)["error"])

    def test_fresh_revision(self):
        self.step(self.partial)
        self.job["attempts"]=1
        supervisor.change(self.batch,{"writer":"start again"})
        self.job["attempts"]=2
        def fresh(batch, folder, prompt):
            self.assertIsNone(batch["resume_id"])
            self.assertFalse((folder/"out.json").exists())
            (folder/"out.json").write_text("{}")
            return "OK",5,"session-new"
        self.assertEqual(self.step(fresh)["state"],"done")

    def test_wrong_id(self):
        self.step(self.partial)
        self.assertIn("different session", self.step(lambda *args: ("ok",1,"session-bad"))["error"])

    def test_busy(self):
        with runtime.slot(engine.HOME / "workspace-locks" / self.key / "writer",1):
            self.assertIn("busy", self.step(self.partial)["error"])

    def test_unknown_folder(self):
        self.folder.mkdir(parents=True)
        self.assertIn("Unexpected", self.step(self.partial)["error"])

    def test_crash(self):
        workspace.initialize()
        engine.prepare(self.batch,self.job,self.folder)
        engine.query("INSERT INTO workspaces VALUES(?,?,?,?,?,NULL)",*self.first,str(self.folder),
                     engine.json.dumps(policy.snapshot(self.folder)))
        with self.assertRaises(InterruptedError):
            self.partial(self.batch,self.folder,"")
        self.job.update(attempts=2,continuation=True)
        self.assertEqual(self.step(self.finish)["state"],"done")

    def test_unauthorized_file(self):
        def illegal(batch,folder,prompt):
            (folder/"extra.txt").write_text("bad")
            raise InterruptedError()
        self.assertIn("undeclared", self.step(illegal)["error"])
        self.assertFalse(self.job["continuation"])

    def test_stale_heartbeat(self):
        self.batch["state"]="interrupted"
        self.job["_yield"]={"note":"stale"}
        supervisor.change(self.batch,{})
        self.assertTrue(self.job["continuation"])
        self.assertNotIn("_yield",self.job)

    def test_legacy(self):
        self.job.update(attempts=2,continuation=True)
        def clean(batch,folder,prompt):
            self.assertIsNone(batch["resume_id"])
            (folder/"out.json").write_text("{}")
            return "ok",1,"session-new"
        self.assertEqual(self.step(clean)["state"],"done")

    def test_rename_crash(self):
        self.step(self.partial)
        engine.query("UPDATE workspaces SET manifest=NULL")
        self.assertEqual(self.step(self.finish)["state"],"done")

    def test_rename_crash_tamper(self):
        self.step(self.partial)
        engine.query("UPDATE workspaces SET manifest=NULL")
        (self.folder.parent/"1/out.json").write_text("changed")
        self.assertIn("Unverified snapshot",self.step(self.finish)["error"])
