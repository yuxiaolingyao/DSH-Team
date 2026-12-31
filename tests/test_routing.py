"""Independent unit tests for the offline routing.choose function."""

import unittest

import routing

VALID_MODES = {"direct", "development", "research", "crosscheck"}


class ContractTests(unittest.TestCase):
    def test_output_contract(self):
        result = routing.choose(
            "实现排序函数并补充单元测试",
            ["spec.md"],
            ["sort.py", "tests/test_sort.py"],
            5000,
            [],
        )
        self.assertEqual(set(result), {"mode", "reason", "estimate"})
        self.assertIn(result["mode"], VALID_MODES)
        self.assertTrue(result["reason"].strip())
        self.assertIsInstance(result["estimate"], int)
        self.assertGreater(result["estimate"], 0)

    def test_empty_task_does_not_crash(self):
        result = routing.choose("", [], [], 0, [])
        self.assertEqual(result["mode"], "direct")
        self.assertIn("预算", result["reason"])
        self.assertGreater(result["estimate"], 0)

    def test_bad_budget_and_history_are_tolerated(self):
        result = routing.choose(
            "整理会议纪要",
            None,
            None,
            None,
            [None, "bad", {}, {"mode": "unknown", "tokens": 10}],
        )
        self.assertEqual(result["mode"], "direct")
        self.assertIn(result["mode"], VALID_MODES)


class SemanticRoutingTests(unittest.TestCase):
    def test_chinese_ordinary_organizing_is_direct(self):
        result = routing.choose(
            "请整理本周会议纪要，汇总成要点清单",
            ["meeting.md", "notes.md"],
            ["summary.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "direct")

    def test_chinese_organize_and_compare_is_direct(self):
        result = routing.choose(
            "整理并对比两份会议纪要",
            ["a.md", "b.md"],
            ["summary.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "direct")

    def test_plain_compare_without_complexity_is_direct(self):
        result = routing.choose(
            "对比两份会议纪要的差异",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "direct")

    def test_organize_then_research_is_research(self):
        result = routing.choose(
            "整理并调研向量数据库生态",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "research")

    def test_organizing_research_report_is_direct(self):
        result = routing.choose(
            "整理行业调研报告并汇总要点",
            ["a.md", "b.md"],
            ["summary.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "direct")

    def test_english_organize_then_research_is_research(self):
        result = routing.choose(
            "Summarize and research vector databases",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "research")

    def test_english_ordinary_organizing_is_direct(self):
        result = routing.choose(
            "Summarize and organize the meeting notes into a clean list",
            ["notes-a.md", "notes-b.md"],
            ["summary.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "direct")

    def test_chinese_complex_research(self):
        result = routing.choose(
            "深度调研向量数据库生态，对比性能、成本与社区，给出技术选型建议",
            ["a.md", "b.md", "c.md"],
            ["report.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "research")
        self.assertIn("调研", result["reason"])

    def test_english_complex_research(self):
        result = routing.choose(
            "Conduct comprehensive research and a literature review on vector databases",
            ["paper-a.md", "paper-b.md"],
            ["report.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "research")

    def test_chinese_crosscheck(self):
        result = routing.choose(
            "交叉核对三份数据源，找出不一致并生成差异报告",
            ["a.csv", "b.csv", "c.csv"],
            ["diff.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "crosscheck")
        self.assertIn("核对", result["reason"])

    def test_english_crosscheck(self):
        result = routing.choose(
            "Cross-check the two reports for factual consistency",
            ["report-a.md", "report-b.md"],
            ["audit.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "crosscheck")

    def test_crosscheck_with_single_input_fact_check(self):
        result = routing.choose(
            "核验这份报告中的事实是否一致",
            ["report.md"],
            ["audit.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "crosscheck")


class DevelopmentRoutingTests(unittest.TestCase):
    def test_chinese_development_with_last_test_output(self):
        result = routing.choose(
            "实现用户登录模块并补充单元测试",
            ["spec.md"],
            ["auth.py", "tests/test_auth.py"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "development")
        self.assertIn("测试文件", result["reason"])

    def test_windows_test_path_is_recognized(self):
        result = routing.choose(
            "实现用户登录模块",
            ["spec.md"],
            [r"src\auth.py", r"tests\test_auth.py"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "development")

    def test_common_test_file_patterns(self):
        cases = [
            "test_sort.py",
            "sort_test.py",
            "tests/api.test.ts",
            "pkg/server_test.go",
            "FooTest.java",
            "src/__tests__/view.spec.jsx",
        ]
        for last_output in cases:
            with self.subTest(last_output=last_output):
                result = routing.choose(
                    "实现排序功能并写测试",
                    ["spec.md"],
                    ["src/app.py", last_output],
                    5000,
                    [],
                )
                self.assertEqual(result["mode"], "development")

    def test_last_output_must_be_test_file(self):
        variants = [
            ["login.py"],
            ["tests/test_login.py", "login.py"],
            ["tests/test_login.py", "README.md"],
            [],
        ]
        for outputs in variants:
            with self.subTest(outputs=outputs):
                result = routing.choose(
                    "实现登录模块并补充单元测试",
                    ["spec.md"],
                    outputs,
                    5000,
                    [],
                )
                self.assertEqual(result["mode"], "direct")
                self.assertIn("测试文件", result["reason"])

    def test_plain_organize_does_not_become_development(self):
        result = routing.choose(
            "整理笔记并输出归档",
            ["notes.md"],
            ["notes.md", "tests/test_notes.py"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "direct")


class BudgetTests(unittest.TestCase):
    def test_research_compressed_to_direct_when_budget_low(self):
        result = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            50,
            [],
        )
        self.assertEqual(result["mode"], "direct")
        self.assertIn("预算不足", result["reason"])
        self.assertIsInstance(result["estimate"], int)

    def test_development_compressed_to_direct_when_budget_low(self):
        result = routing.choose(
            "实现登录模块并补充单元测试",
            ["spec.md"],
            ["auth.py", "tests/test_auth.py"],
            100,
            [],
        )
        self.assertEqual(result["mode"], "direct")
        self.assertIn("预算不足", result["reason"])

    def test_zero_budget_compresses_research(self):
        result = routing.choose(
            "深度调研向量数据库生态",
            ["a.md"],
            ["report.md"],
            0,
            [],
        )
        self.assertEqual(result["mode"], "direct")
        self.assertIn("预算不足", result["reason"])

    def test_sufficient_budget_keeps_research(self):
        result = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            [],
        )
        self.assertEqual(result["mode"], "research")
        self.assertLessEqual(result["estimate"], 5000)


class HistoryTests(unittest.TestCase):
    def test_mode_token_median_sets_estimate(self):
        history = [
            {"mode": "research", "tokens": 1000, "accepted": True},
            {"mode": "research", "tokens": 2000, "accepted": True},
        ]
        result = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            history,
        )
        self.assertEqual(result["mode"], "research")
        self.assertEqual(result["estimate"], 1500)
        self.assertIn("中位数", result["reason"])

    def test_history_median_can_trigger_budget_fallback(self):
        history = [
            {"mode": "research", "tokens": 5000, "accepted": True},
            {"mode": "research", "tokens": 7000, "accepted": True},
        ]
        result = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            1000,
            history,
        )
        self.assertEqual(result["mode"], "direct")
        self.assertIn("预算不足", result["reason"])
        self.assertIn("research", result["reason"])

    def test_low_success_rate_demotes_research(self):
        history = [
            {"mode": "research", "tokens": 600, "accepted": False},
            {"mode": "research", "tokens": 650, "accepted": False},
            {"mode": "research", "tokens": 700, "accepted": True},
            {"mode": "direct", "tokens": 300, "accepted": True},
        ]
        result = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            history,
        )
        self.assertEqual(result["mode"], "direct")
        self.assertIn("历史", result["reason"])

    def test_high_success_rate_keeps_research(self):
        history = [
            {"mode": "research", "tokens": 800, "accepted": True},
            {"mode": "research", "tokens": 800, "accepted": True},
            {"mode": "direct", "tokens": 300, "accepted": True},
        ]
        result = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            800,
            history,
        )
        self.assertEqual(result["mode"], "research")
        self.assertEqual(result["estimate"], 800)
        self.assertIn("成功率", result["reason"])

    def test_exact_budget_boundary_is_not_compressed(self):
        history = [
            {"mode": "research", "tokens": 800, "accepted": True},
        ]
        enough = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md"],
            ["report.md"],
            800,
            history,
        )
        tight = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md"],
            ["report.md"],
            799,
            history,
        )
        self.assertEqual(enough["mode"], "research")
        self.assertEqual(tight["mode"], "direct")

    def test_global_history_median_affects_estimate(self):
        goal = "深度调研向量数据库生态并给出技术选型建议"
        baseline = routing.choose(goal, ["a.md", "b.md"], ["report.md"], 10000, [])
        history = [
            {"mode": "direct", "tokens": 4000, "accepted": True},
            {"mode": "direct", "tokens": 4000, "accepted": True},
        ]
        informed = routing.choose(
            goal, ["a.md", "b.md"], ["report.md"], 10000, history
        )
        self.assertEqual(informed["mode"], "research")
        self.assertGreater(informed["estimate"], baseline["estimate"])

    def test_invalid_and_string_history_fields(self):
        history = [
            None,
            {},
            {"mode": "unknown", "tokens": 100, "accepted": True},
            {"mode": "research", "tokens": "bad", "accepted": True},
        ]
        valid = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            history,
        )
        self.assertEqual(valid["mode"], "research")

        string_history = [
            {"mode": "research", "tokens": 600, "accepted": "false"},
            {"mode": "research", "tokens": 600, "accepted": "false"},
            {"mode": "research", "tokens": 600, "accepted": "false"},
            {"mode": "direct", "tokens": 300, "accepted": "true"},
        ]
        demoted = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            string_history,
        )
        self.assertEqual(demoted["mode"], "direct")

    def test_huge_and_nonfinite_tokens_do_not_crash(self):
        history = [
            {"mode": "research", "tokens": 10**400, "accepted": True},
            {"mode": "research", "tokens": float("inf"), "accepted": True},
            {"mode": "research", "tokens": float("nan"), "accepted": True},
        ]
        result = routing.choose(
            "深度调研向量数据库生态并给出技术选型建议",
            ["a.md", "b.md"],
            ["report.md"],
            5000,
            history,
        )
        self.assertEqual(result["mode"], "direct")
        self.assertIn("预算不足", result["reason"])


if __name__ == "__main__":
    unittest.main()
