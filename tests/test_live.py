import tempfile, sys, unittest
from pathlib import Path
from unittest.mock import patch, Mock
import engine, team, live, ledger, strategy, semantic, console_server


class Controls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(engine, "HOME", self.root / "data"))
        self.enterContext(patch.object(engine, "CLI", Path(sys.executable)))
        self.enterContext(patch("team.subprocess.Popen"))
        tasks = [dict(name=name, prompt=name) for name in ("one","two")]
        self.key = team.team_run(str(self.root), "test", tasks=tasks, parallel=1)["id"]
        self.team = engine.read(self.key)
        self.job = self.team["jobs"]["one"]
        self.job.update(state="running", attempts=1)
        engine.save(self.team)
        self.active = {"one": Mock()}
        self.active["one"].done.return_value = False
        live.initialize()

    def test_steer(self):
        console_server.action(self.key, dict(action="steer",task="one",note="shorter"))
        self.assertRaises(ValueError, live.team_steer, self.key, "one","dup")
        live.apply(self.team,self.active)
        self.assertRaises(live.YieldTask,live.check,self.team,(self.key,"one",1))
        result = dict(state="pending")
        live.conclude(self.team,self.job,result)
        self.assertEqual(result["error"],"shorter")
        self.assertTrue(result["continuation"])
        self.assertNotIn("_yield", self.job)
        self.assertIn("shorter",team.supervisor.brief(self.team,{**self.job,**result}))

    def test_preempt(self):
        console_server.action(self.key, dict(action="priority",task="two"))
        live.apply(self.team,self.active)
        self.assertEqual(self.team["order"],["two","one"])
        self.assertIn("_yield",self.job)
        with patch("engine.execute",side_effect=live.YieldTask()):
            result = engine.attempt(self.team,self.job)
        live.conclude(self.team,self.job,result)
        self.assertEqual(result["state"],"pending")
        self.active["one"].done.return_value=True
        self.active["one"].result.return_value=result
        pool=Mock()
        team.schedule(self.team,pool,self.active)
        self.assertEqual(list(self.active),["two"])
        self.assertEqual(self.job["attempts"],1)

    def test_exhausted(self):
        self.job["attempts"]=2
        engine.save(self.team)
        self.assertRaises(ValueError,live.team_steer,self.key,"one","edit")
        live.team_priority(self.key,"two",100,True)
        live.apply(self.team,self.active)
        self.assertNotIn("_yield",self.job)

    def test_bad(self):
        self.assertRaises(ValueError,live.team_priority,self.key,"two",101)
        self.assertRaises(ValueError,live.team_priority,self.key,"one",10)
        self.assertRaises(ValueError,live.team_steer,self.key,"one"," ")
        self.assertRaises(ValueError,live.team_steer,self.key,"two","x")
        live.team_steer(self.key,"one","new")
        self.active["one"].done.return_value=True
        live.apply(self.team,self.active)
        self.assertNotIn("_yield",self.job)

    def test_checkpoint(self):
        key=(self.key,"one",1)
        self.assertIsNone(live.previous(key))
        self.assertRaises(ValueError,live.checkpoint,key,"bad")
        live.checkpoint(key,"session-abc")
        self.assertEqual(live.previous(key),"session-abc")

    def test_local_vectors(self):
        root=str(self.root)
        ledger.team_memory(root,"开发","红黑树左右旋算法")
        ledger.team_memory(root,"预算","控制模型令牌预算，复用缓存减少开销")
        results=strategy.team_recall(root,"怎么降低推理费用",mode="semantic")
        self.assertEqual(results[0]["key"],"预算")
        self.assertFalse(strategy.team_recall(str(self.root.parent),"预算",mode="semantic"))
        self.assertRaises(ValueError,strategy.team_recall,root,"a",mode="invalid")
        self.assertEqual(len(semantic.vector("测试"*500)),512)
