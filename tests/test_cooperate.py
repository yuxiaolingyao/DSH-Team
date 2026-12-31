import unittest
from unittest.mock import patch
import team, cooperate, dialogue, engine, ledger
import test_serial_pool as harness

task = harness.task


class Cooperation(unittest.TestCase):
    setUp = harness.SerialTests.setUp

    def submit(self, budget=80000):
        tasks = [task("writer", priority=90),task("free"),task("final","review",needs=["writer"])]
        support = [dict(after="writer",task=task("audit","research"))]
        return cooperate.team_cooperate(str(self.root),"check",tasks,"short",budget,1,
                                        reserves=support,preview=False)["id"]

    def run_batch(self,key):
        def answer(batch,folder,prompt):
            name = folder.parent.name
            self.calls.append(name)
            if name=="writer":
                self.assertIn("free",prompt)
                return "CLAIM[free]\nEXPAND[audit]\nEXPAND[audit]",120,"session-w"
            if name=="free":
                self.assertIn("领取者 writer",prompt)
            return "PASS",110,"session-x"
        with patch.object(engine,"execute",side_effect=answer):
            team.work(key)
        return engine.read(key)

    def test_expand(self):
        batch=self.run_batch(self.submit())
        self.assertEqual(batch["state"],"review",batch["jobs"])
        self.assertEqual(self.calls,["writer","free","audit","final"])
        self.assertEqual(batch["jobs"]["final"]["needs"],["writer","audit"])
        self.assertEqual(batch["jobs"]["free"]["owner"],"writer")

    def test_budget(self):
        batch=self.run_batch(self.submit(15000))
        self.assertEqual(self.calls,["writer"])
        self.assertEqual(batch["jobs"]["writer"]["state"],"review")
        self.assertNotIn("audit",batch["jobs"])

    def test_preview(self):
        args=str(self.root),"goal",[task("a"),task("b")],"key",50000
        self.assertTrue(cooperate.team_cooperate(*args,pairs=[["a","b"]])["options"])
        for pair in ([["a","a"]],[["a","c"]],[["a","b"],["b","a"]]):
            with self.assertRaises(ValueError):
                cooperate.team_cooperate(*args,pairs=pair)
        with self.assertRaises(ValueError):
            cooperate.team_cooperate(*args,reserves=[dict(after="a",task=task("c",outputs=["x"]))])

    def test_collision(self):
        key=self.submit()
        batch=engine.read(key)
        for name in ["writer","final"]:
            job=batch["jobs"][name]
            job.update(state="done",summary="CLAIM[free]\nEXPAND[unknown]")
            cooperate.receive(batch,job)
        self.assertTrue(cooperate.reconcile(batch,{"busy":1}))
        cooperate.reconcile(batch,{})
        self.assertNotIn("unknown",batch["jobs"])
        self.assertEqual(batch["jobs"]["free"]["owner"],"writer")

    def test_links(self):
        batch=engine.read(self.submit())
        job=batch["jobs"]["writer"]
        job.update(state="done",summary="LINK[free,final]\nLINK[final,free]")
        cooperate.receive(batch,job)
        cooperate.reconcile(batch,{})
        self.assertEqual(batch["jobs"]["final"]["needs"],["writer","free"])
        self.assertEqual(batch["jobs"]["free"].get("needs",[]),[])
        cooperate.link(batch,"writer","free")
        self.assertEqual(batch["jobs"]["free"].get("needs",[]),[])

    def test_exchange(self):
        batch=engine.read(self.submit())
        batch["cooperation"]["peers"]={"writer":"free","free":"writer"}
        key=batch["id"],"writer",1
        def invoke(current,identity,folder,prompt):
            if current.get("resume_id"):
                self.assertIn("peer answer",prompt)
                self.assertEqual(current["offset"]["tokens"],20)
                return "ok",40,"session-a"
            ledger.meter(key,1,20,0,"turn_end")
            return "question",20,"session-a"
        with patch.object(dialogue,"exchange",return_value="peer answer"):
            self.assertEqual(dialogue.run(batch,key,None,"test",invoke)[1],40)
        with self.assertRaises(TimeoutError):
            dialogue.exchange(batch,key,"free","question",0)
        self.assertEqual(dialogue.exchange(batch,(key[0],"free",1),"writer","hello",float("inf")),"question")


if __name__=="__main__":
    unittest.main()
