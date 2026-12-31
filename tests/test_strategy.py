import tempfile, unittest, sys
from pathlib import Path
from unittest.mock import patch
import engine, strategy, team, ledger, console_server


class Strategy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = str(Path(temp.name).resolve())
        self.enterContext(patch.object(engine, "HOME", Path(temp.name) / "data"))
        self.enterContext(patch.object(engine, "CLI", Path(sys.executable)))
        self.enterContext(patch("team.subprocess.Popen"))
        self.enterContext(patch("team.time.sleep", return_value=None))
        self.tasks = [dict(name="author", prompt="compute"),
                      dict(name="check", role="review", repair="author", priority=90,
                           needs=["author"], prompt="verify")]

    def run_review(self, answers):
        key = team.team_run(self.root, "review", tasks=self.tasks)["id"]
        with patch.object(engine, "execute", side_effect=[(text, 1, "test") for text in answers]):
            team.work(key)
        return team.team_report(key)

    def test_loop(self):
        result = self.run_review(["40", "FAIL incorrect", "42", "PASS correct"])
        self.assertEqual(result["state"], "review")
        self.assertEqual(result["jobs"]["author"]["attempts"], 2)
        self.assertEqual(strategy.team_graph(result["id"])["priority"]["author"], 90)
        team.team_decide(result["id"], "accept", "verified arithmetic")
        self.assertEqual(strategy.team_recall(self.root, "arithmetic")[0]["key"], result["id"])

    def test_stop(self):
        for answers in (["40","FAIL", "41","FAIL"], ["40","unsure"], ["40","BLOCKED"]):
            result = self.run_review(answers)
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["jobs"]["check"]["state"], "blocked")

    def test_order(self):
        graph = strategy.plan(dict(other={}, work={}, check=dict(needs=["work"], priority=80)))
        self.assertEqual(graph["order"], ["work","check","other"])
        self.assertEqual(graph["critical"], ["work","check"])

    def test_invalid(self):
        for jobs in (dict(a=dict(priority=True)), dict(a=dict(needs=["b"])),
                     dict(a=dict(needs=["a"])), dict(a=dict(repair="x")),
                     dict(a={},b=dict(needs=["a"],repair="a",role="review"),c=dict(needs=["a"]))):
            self.assertRaises(ValueError, strategy.plan, jobs)

    def test_replan(self):
        tasks = [dict(name="base", prompt="test", checkpoint=True),
                 dict(name="old", prompt="test", needs=["base"])]
        key = team.team_run(self.root, "demo", tasks=tasks)["id"]
        self.assertRaises(ValueError, team.team_replan, key, [], "no")
        with patch.object(engine, "execute", return_value=("ok",1,"session")):
            team.work(key)
        new = [dict(name="new", prompt="test", needs=["base"])]
        self.assertEqual(team.team_replan(key, new, "scope")["removed"], ["old"])
        self.assertIn("old", team.team_report(key)["jobs"])
        self.assertRaises(ValueError, team.team_replan, key, None, "scope")
        self.assertRaises(ValueError, team.team_replan, key, tasks, "scope", False)
        team.team_replan(key, new, "scope", False)
        self.assertEqual(strategy.team_graph(key)["order"], ["base","new"])
        self.assertEqual(team.team_report(key)["jobs"]["base"]["state"], "review")

    def test_recall(self):
        ledger.team_memory(self.root, "测试", "红黑树不变量")
        self.assertEqual(strategy.team_recall(self.root,"红黑树")[0]["key"], "测试")
        self.assertRaises(ValueError, strategy.team_recall, self.root, "")
        self.assertFalse(strategy.team_recall(str(Path(self.root).parent), "测试"))

    def test_page(self):
        page = console_server.page().decode()
        self.assertIn("function drawStudio", page)
        self.assertIn(".canvas svg", page)
        self.assertNotIn("/*studio.", page)
