import tempfile, unittest, sys
from pathlib import Path
from unittest.mock import patch
import engine, fleet, team, versions, program, console_server, live, ledger, strategy


class Release(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()/"project"
        self.root.mkdir()
        self.enterContext(patch.object(engine,"HOME",self.root.parent/"state"))
        self.enterContext(patch.object(engine,"CLI",Path(sys.executable)))
        ledger.initialize()

    def start(self):
        with patch("team.subprocess.Popen"):
            return team.team_run(str(self.root),"build",outputs=["answer.txt"])["id"]

    def delivered(self):
        key=self.start()
        def write(batch,path,prompt):
            (path/"answer.txt").write_text("42")
            return "ok",10,"session-abc"
        with patch.object(engine,"execute",side_effect=write):
            team.work(key)
        team.team_decide(key,"accept","answer verified")
        return key

    def test_restore(self):
        key=self.delivered()
        target=versions.team_restore(key,"worker",1)
        self.assertEqual((Path(target["folder"])/"answer.txt").read_text(),"42")
        self.assertRaises(ValueError,versions.team_restore,key,"worker",3)
        self.assertTrue(program.team_replay(key))
        self.assertRaises(ValueError,program.team_replay,key,-1)
        self.assertEqual(program.team_estimate(str(self.root),2)["estimated"],20)

    def test_worktree(self):
        git=lambda *args:versions.git(self.root,*args)
        git("init","-q")
        git("-c","user.name=QA","-c","user.email=qa@example.invalid","commit","--allow-empty","-m","测试初始提交")
        key=self.delivered()
        self.assertEqual(versions.team_worktree(key)["files"],["answer.txt"])
        target=Path(versions.team_worktree(key,False)["folder"])
        self.assertEqual((target/"answer.txt").read_text(),"42")
        self.assertFalse((self.root/"answer.txt").exists())
        (self.root/"answer.txt").write_text("local")
        self.assertRaises(ValueError,versions.team_worktree,key)

    def test_groups(self):
        items=[dict(name=f"p{i}",prompt="review") for i in range(7)]
        items[0]["outputs"]=["quota.py"]
        args=(str(self.root),"project",items,250000,"example")
        plan=program.team_program(*args)
        self.assertEqual(len(plan["tasks"]),11)
        self.assertIn("p0",plan["tasks"][-1]["needs"])
        with patch("team.subprocess.Popen"):
            self.assertEqual(program.team_program(*args,False)["state"],"running")
        self.assertRaises(ValueError,program.compose,[])
        self.assertRaises(ValueError,program.compose,[dict(needs=["foo"])])
        self.assertRaises(ValueError,program.team_estimate,".",2)
        self.assertRaises(ValueError,program.team_program,str(self.root),"",items,10,"key")

    def test_attach(self):
        key=self.delivered()
        batch=engine.read(key)
        batch["jobs"]["lead"]=dict(role="organize",needs=["worker"])
        batch["jobs"]["reviewer"]=dict(role="review",needs=["lead"])
        extra=[dict(review="reviewer",sources=["worker"])]
        program.attach(batch,{"reviewer":"inspect"},extra)
        self.assertIn("worker",batch["jobs"]["reviewer"]["needs"])
        self.assertRaises(ValueError,program.attach,batch,{},extra)

    def test_console(self):
        self.assertEqual(console_server.view("global",None)["team"],{})
        key=self.delivered()
        self.assertEqual(console_server.view("global",key)["team"]["id"],key)
        self.assertNotIn("portfolio",console_server.view(key,None))
        self.assertTrue(console_server.page().find(b"drawPortfolio")>0)

    def test_fleet(self):
        with self.enter_context() as waiting:
            self.assertFalse(fleet.eligible(waiting))
            self.assertEqual(len(fleet.team_queue()),7)
            result=fleet.team_expedite("urgent","work",True)
            self.assertEqual(len(result["victim"]),1)
            token=engine.query("SELECT token FROM fleet WHERE state='yield'")[0][0]
            batch=dict(_ticket=token,jobs={"work":{}})
            self.assertRaises(live.YieldTask,fleet.heartbeat,batch,("other","work",1))
        self.assertRaises(ValueError,fleet.team_expedite,"urgent","work")

    def enter_context(self):
        for i in range(6):
            token=self.enterContext(fleet.ticket({},(str(i),"work",1)))
            fleet.activate(token)
        return fleet.ticket({},("urgent","work",1))

    def test_persistent_vectors(self):
        ledger.team_memory(str(self.root),"quota","控制消耗")
        self.assertTrue(strategy.team_recall(str(self.root),"节约成本",mode="semantic"))
        self.assertEqual(engine.query("SELECT count(*) FROM embeddings"),[(1,)])
        with patch("semantic.indexed",wraps=__import__("semantic").indexed) as lookup:
            strategy.team_recall(str(self.root),"预算",mode="semantic")
            self.assertTrue(lookup.called)

    def test_tools(self):
        import endurance, qualification, maintain
        self.assertEqual(endurance.exercise(1)["tasks"],30)
        for name in ("software","research","pack"):
            with patch.object(qualification,"BASE",self.root),patch("team.subprocess.Popen"):
                qualification.submit(name)
                self.assertTrue((self.root/name/"batch.txt").is_file())
        count=maintain.backup(self.root/"backup")
        self.assertEqual(maintain.restore(self.root/"backup",self.root/"copy"),count)
        self.assertRaises(ValueError,maintain.restore,self.root/"backup",self.root/"copy")
        (self.root/"backup"/"team.py").write_text("modified")
        self.assertRaises(ValueError,maintain.restore,self.root/"backup",self.root/"changed")
        with patch("maintain.shutil.which",return_value="codex.cmd"),patch("maintain.subprocess.run") as run:
            maintain.register("disable")
            maintain.register("install")
            self.assertGreaterEqual(run.call_count,4)
            self.assertRaises(ValueError,maintain.register,"unavailable")

    def test_monitor(self):
        import endurance,json
        path=self.root/"record.jsonl"
        with patch("endurance.subprocess.run") as run:
            run.return_value.returncode=1
            run.return_value.stdout=b""
            run.return_value.stderr=b"fault"
            endurance.monitor(path)
        self.assertFalse(json.loads(path.read_text())["ok"])

    def test_corrupt_archive(self):
        key=self.delivered()
        blob=next((engine.HOME/"objects").iterdir())
        blob.write_text("tampered")
        self.assertRaises(RuntimeError,versions.team_restore,key,"worker",1)
        self.assertRaises(ValueError,versions.team_worktree,self.start())
        engine.query("DELETE FROM versions")
        self.assertRaises(ValueError,versions.team_restore,key,"worker",1)

    def test_console_controls(self):
        key=self.start()
        with patch("team.team_pause") as pause:
            console_server.action(key,dict(action="interrupt"))
            pause.assert_called_once_with(key,interrupt=True,cancel=False)
        self.assertRaises(ValueError,console_server.action,key,dict(action="unknown"))
        self.assertRaises(ValueError,console_server.action,key,dict(action="message",note=""))
        self.assertRaises(ValueError,console_server.action,key,dict(action="message",note=1))
        self.assertRaises(ValueError,console_server.action,key,dict(action="expedite",task="worker"))
        with patch("console_server.subprocess.Popen") as launch:
            import io
            launch.return_value.stdout=io.BytesIO(b"http://127.0.0.1:123")
            self.assertIn("url",console_server.team_console("global"))

    def test_auto_route(self):
        def route(goal,budget=30000):
            return program.team_route(str(self.root),goal,budget,"route",preview=False)
        self.assertEqual(route("最终验收")["owner"],"Codex")
        self.assertEqual(route("hello")["reason"],"avoid session overhead")
        self.assertEqual(route("hello",10)["reason"],"insufficient budget")
        with patch("coordination.team_history",return_value=[dict(batch="b",tokens=0,state="failed")]*3):
            self.assertEqual(route("hello")["reason"],"recent project failures")
        with patch("team.team_run",return_value={"id":"qa"}):
            self.assertEqual(route("write a detailed project summary")["batch"]["id"],"qa")
        self.assertRaises(ValueError,route,"")

    def test_direct_evidence(self):
        tasks=program.compose([dict(name="facts",prompt="collect"),dict(name="files",prompt="write",outputs=["a"])])
        self.assertEqual(set(tasks[-1]["needs"]),{"facts","files"})
        self.assertEqual(len(tasks),3)


    def test_group_rework(self):
        import json
        tasks=[dict(name=f"item{i}",prompt="inspect") for i in range(4)]
        with patch("team.subprocess.Popen"):
            key=program.team_program(str(self.root),"audit",tasks,200000,"group",False)["id"]
        def respond(batch,folder,prompt):
            name=folder.parent.name
            attempt=batch["jobs"][name]["attempts"]
            if name=="chief_review":
                self.assertIn('"source": "item0"',prompt)
                issue=dict(target="item0",quote="wrong value",reason="contradiction")
                return ("FAIL\n"+json.dumps(issue) if attempt==1 else "PASS corrected"),10,"session-test"
            return ("wrong value" if name=="item0" and attempt==1 else "corrected"),10,"session-test"
        with patch("engine.execute",side_effect=respond),patch("team.time.sleep",return_value=None):
            team.work(key)
        result=team.team_report(key)
        self.assertEqual(result["state"],"review")
        self.assertEqual({n for n,j in result["jobs"].items() if j["attempts"]==2},{"item0","lead_1","chief_review"})

    def test_false_attribution(self):
        import evidence,json
        jobs={"a":dict(summary="true fact",state="done",tokens=8,attempts=1)}
        reviewer=dict(name="judge",needs=["a"],state="blocked",attempts=1,tokens=8)
        jobs["judge"]=reviewer
        for target,quote in [("a","invented"),("other","true fact")]:
            reviewer["summary"]="FAIL\n"+json.dumps(dict(target=target,quote=quote,reason="fix"))
            self.assertIsNone(evidence.finding(reviewer,jobs))
        reviewer["summary"]='FAIL\n{"target":"a","quote":"true fact","reason":"verify"}'
        evidence.revise(dict(id="demo",jobs=jobs,budget=100,hard_budget=True),reviewer)
        self.assertEqual(reviewer["state"],"blocked")
        self.assertEqual(jobs["a"]["state"],"done")

    def test_guard(self):
        self.assertRaises(ValueError,program.compose,[dict(outputs=["A"]),dict(outputs=["a/sub"])])
        args=(str(self.root),"test",[dict(name="first",prompt="test")],100,"small",False)
        self.assertEqual(program.team_program(*args)["owner"],"Codex")
