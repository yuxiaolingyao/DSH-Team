import unittest, tempfile, time,sys
from pathlib import Path
from unittest.mock import patch
import adaptive,engine,extensions,integration,journal,login_recovery,team,versions,ledger,program


class Integration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()/"source"
        self.root.mkdir()
        self.enterContext(patch.object(engine,"HOME",self.root.parent/"db"))
        self.enterContext(patch.object(engine,"CLI",Path(sys.executable)))

        ledger.initialize()

    def start(self,**kw):
        with patch("team.subprocess.Popen"):
            return team.team_run(str(self.root),"bounded",hard_budget=True,budget=50000,**kw)["id"]

    def test_login(self):
        key=self.start()
        batch=engine.read(key)
        batch["heartbeat"]=time.time()-90
        engine.save(batch)
        with patch("safeguards.team_recover",return_value=dict(state="running")):
            self.assertEqual(login_recovery.recover()[key],"running")
        batch["budget"]=200
        engine.save(batch)
        self.assertEqual(login_recovery.recover()[key],"manual")

    def test_history(self):
        key=self.start()
        frame=journal.team_frames(key)[0]
        snapshot=journal.team_frames(key,frame["seq"])
        self.assertNotIn("prompt",snapshot["jobs"]["worker"])
        ledger.meter((key,"worker",1),1,1000000,500000,"phase")
        self.assertEqual(journal.team_cost(key,3,1)["estimated"],2)
        self.assertRaises(ValueError,journal.team_cost,key,-1,0)
        self.assertRaises(ValueError,journal.team_frames,key,999)
        self.assertTrue(adaptive.team_signal(key,"worker","continue")["messages"])

    def test_auto_group(self):
        specs=program.compose([dict(name=str(i),prompt="test") for i in range(4)])
        batch=engine.read(self.start(tasks=specs))
        batch["jobs"]["0"].update(state="done",tokens=23000)
        adaptive.adapt(batch,{})
        self.assertNotIn("lead_1",batch["jobs"])
        self.assertEqual(set(batch["jobs"]["chief_review"]["needs"]),set("0123"))

    def test_merge(self):
        self.assertEqual(integration.merge_file(b"a",b"a",b"b"),b"b")
        self.assertEqual(integration.merge_file(b"a",b"b",b"a"),b"b")
        self.assertRaises(ValueError,integration.merge_file,b"x",b"y",b"z")

    def test_plugins(self):
        class Plugin:
            @extensions.hook
            def instruction(self,role):
                return "strict"
            @extensions.hook
            def adapter(self,role,attempt):
                return [sys.executable,"-"]
            @extensions.hook
            def check(self,role,files):
                return "reject"
        plugin=Plugin()
        manager=extensions.registry()
        manager.register(plugin,name="example")
        self.addCleanup(manager.unregister,plugin)
        self.assertIn("example",extensions.team_plugins())
        self.assertEqual(extensions.command({},None),[sys.executable,"-"])
        self.assertRaises(ValueError,extensions.validate,{},{})

    def test_staged_merge(self):
        self.enterContext(patch("team.time.sleep",return_value=None))
        (self.root/"data.txt").write_bytes(b"one\ntwo\nthree\nfour\n")
        key=self.start(inputs=["data.txt"],outputs=["data.txt"])
        def worker(batch,path,prompt):
            (path/"data.txt").write_bytes(b"first\ntwo\nthree\nfour\n")
            return "done",10,"session-ok"
        with patch("engine.execute",side_effect=worker):
            team.work(key)
        team.team_decide(key,"accept","verified")
        original=self.root/"data.txt"
        original.write_bytes(b"one\ntwo\nthree\nlast\n")
        self.assertEqual(integration.team_merge(key)["files"],["data.txt"])
        target=Path(integration.team_merge(key,preview=False)["folder"])
        self.assertEqual((target/"data.txt").read_bytes(),b"first\ntwo\nthree\nlast\n")
        self.assertTrue(original.read_bytes().startswith(b"one"))

    def test_git_private(self):
        versions.git(self.root,"init","-q")
        (self.root/"private.txt").write_text("do not copy")
        key=self.start()
        batch=engine.read(key)
        folder=engine.HOME/key/"worker"
        integration.provision(batch,batch["jobs"]["worker"],folder)
        self.assertFalse((folder/"private.txt").exists())
        integration.provision(batch,batch["jobs"]["worker"],folder)
        self.assertTrue((folder/".git").is_file())

    def test_cross_batch_processes(self):
        from concurrent.futures import ThreadPoolExecutor
        import fleet
        spec=[dict(name=f"w{i}",prompt="slow") for i in range(6)]
        first=self.start(tasks=spec,parallel=6)
        second=self.start()
        source="""import sys,json,time,pathlib
sys.stdin.buffer.read()
name=pathlib.Path.cwd().parent.name
time.sleep(3 if name.startswith('w') and '--session-id' not in sys.argv else 0.02)
print(json.dumps(dict(type='final',text='ok',reason='completed')))
"""
        with patch.object(engine,"command",side_effect=lambda:[sys.executable,"-c",source,"-"]):
            with ThreadPoolExecutor(2) as pool:
                slow=pool.submit(team.work,first)
                until=time.monotonic()+7
                while sum(r["state"]=="active" for r in fleet.team_queue())<6 and time.monotonic()<until:
                    time.sleep(.04)
                urgent=pool.submit(team.work,second)
                while not any(r["batch"]==second for r in fleet.team_queue()) and time.monotonic()<until:
                    time.sleep(.04)
                victim=fleet.team_expedite(second,"worker",True)["victim"]
                urgent.result(timeout=12)
                slow.result(timeout=12)
        self.assertEqual(len(victim),1)
        self.assertEqual(team.team_report(first)["jobs"][victim[0][1]]["attempts"],2)
        self.assertEqual(team.task_status(second)["state"],"review")
