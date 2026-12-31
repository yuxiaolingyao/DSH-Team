"""Offline rule-based orchestration routing for the local DSH Team tool.

The module chooses one of four modes from task semantics, declared inputs and
outputs, budget, and historical token/success records. It never performs
network access or invokes a model.
"""

from __future__ import annotations

import math
import re
import statistics

MODES = ("direct", "development", "research", "crosscheck")

_MODE_PRIORITY = {
    "direct": 0,
    "development": 1,
    "crosscheck": 2,
    "research": 3,
}

# (base, per_input_or_output, per_goal_character, per_output)
_ESTIMATE_CONFIG = {
    "direct": (80, 50, 1.0, 15),
    "development": (320, 90, 2.0, 30),
    "research": (200, 70, 1.5, 30),
    "crosscheck": (250, 80, 1.5, 30),
}

_MAX_TOKEN = 1e15

_CODE_EXTS = (
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".cs",
    ".go", ".rs", ".rb", ".php", ".cpp", ".cc", ".c", ".h", ".hpp", ".kt",
    ".swift", ".sh", ".ps1",
)

_DEV_CUES = (
    "实现", "开发", "编写", "写代码", "写一个", "写个", "做一个", "做个",
    "编程", "重构", "调试", "修复", "单测", "单元测试", "测试用例", "补测试",
    "补充测试", "添加测试", "写测试", "功能", "模块", "脚本", "组件", "接口",
    "函数", "程序", "代码", "类库", "依赖", "构建", "搭建", "升级", "迁移",
    "implement", "develop", "build", "code", "coding", "program", "refactor",
    "debug", "fix", "feature", "module", "function", "script", "component",
    "api", "cli", "unit test", "test suite", "write tests", "add tests",
    "library", "package", "bug", "migrate", "upgrade",
)

_STRONG_RESEARCH = (
    "调研", "研究", "深度研究", "深度分析", "可行性分析", "可行性", "技术选型",
    "选型", "文献综述", "竞品分析", "市场分析", "行业分析", "趋势分析",
    "现状分析", "专题研究", "系统性研究", "课题研究", "论证报告", "调查",
    "综述", "research", "investigate", "investigation", "survey",
    "literature review", "feasibility study", "feasibility", "due diligence",
    "competitive analysis", "market analysis", "benchmark", "state of the art",
    "systematic review", "deep dive", "research report",
)

_WEAK_RESEARCH = (
    "分析", "对比", "比较", "评估", "评价", "考察", "梳理", "盘点", "利弊",
    "优缺点", "差异", "异同", "权衡", "analyze", "analyse", "analysis",
    "compare", "comparison", "evaluate", "evaluation", "assess", "assessment",
    "pros and cons", "tradeoff", "trade-off",
)

_COMPLEXITY = (
    "全面", "系统", "深入", "深度", "多维度", "多源", "跨领域", "跨学科",
    "综合", "详细", "严谨", "复杂", "多个", "多种", "大量", "全方位", "彻底",
    "长期", "持续", "comprehensive", "systematic", "in-depth", "deep",
    "multi-source", "multi-dimensional", "detailed", "thorough", "rigorous",
    "complex", "extensive", "multiple sources", "several sources", "long-term",
)

_ORG_CUES = (
    "整理", "汇总", "总结", "归纳", "摘要", "纪要", "清单", "列表", "分类",
    "排序", "排版", "格式化", "改写", "润色", "提取", "摘录", "合并", "去重",
    "翻译", "转写", "归档", "改名", "重命名", "概括", "提炼", "列举", "列出",
    "摘抄", "校对", "编排", "summarize", "summarise", "summary", "organize",
    "organise", "tidy", "clean up", "format", "list", "extract", "compile",
    "consolidate", "merge", "deduplicate", "transcribe", "translate", "digest",
    "recap", "minutes", "rename", "bullet points", "proofread", "reformat",
)

_ORG_PREFIXES = (
    "整理", "汇总", "总结", "归纳", "摘要", "提取", "摘录", "合并", "翻译",
    "转写", "归档", "概括", "提炼", "列举", "列出", "分类", "排序", "排版",
    "格式化", "改写", "润色", "summarize", "summarise", "organize", "organise",
    "tidy", "format", "list", "extract", "compile", "consolidate", "merge",
    "transcribe", "translate", "digest", "recap", "rename", "proofread",
)

_POLITE_PREFIX_RE = re.compile(
    r"^(?:(?:please|请|请你|帮我|帮忙|麻烦你?|能不能|可以)\s*)+"
)

_CROSS_STRONG = (
    "交叉验证", "交叉核对", "交叉检查", "交叉比对", "交叉核验", "交叉审阅",
    "核对", "核验", "事实核查", "事实核验", "一致性检查", "冲突检测",
    "差异比对", "差异核对", "多源核验", "复核", "复审", "审计", "查错",
    "找错", "抽查", "相互印证", "双重检查", "双重核验", "比对", "cross-check",
    "crosscheck", "cross check", "fact-check", "fact check", "reconcile",
    "reconciliation", "audit", "consistency check", "conflict detection",
    "double-check", "double check", "corroborate", "cross-validate",
    "cross validate", "verify against",
)

_CROSS_WEAK = (
    "验证", "校验", "检查", "审阅", "审查", "verify", "verification",
    "validate", "validation", "sanity check", "inspect", "review",
    "double check",
)

_CROSS_CONTEXT = (
    "一致", "不一致", "冲突", "矛盾", "正确", "准确", "错误", "差异", "问题",
    "匹配", "对齐", "missing", "mismatch", "inconsistent", "consistency",
    "conflict", "correct", "incorrect", "accurate", "accuracy", "error",
    "difference", "diff", "match",
)


def _clean_list(items: list[str] | None) -> list[str]:
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, (list, tuple)):
        return []
    cleaned: list[str] = []
    for item in items:
        if item is None:
            continue
        text = str(item).strip()
        if text:
            cleaned.append(text.replace("\\", "/"))
    return cleaned


def _normalize_budget(budget: int) -> int:
    try:
        return int(budget)
    except (TypeError, ValueError, OverflowError):
        return 0


def _keyword_hits(text: str, keywords: tuple[str, ...]) -> int:
    hits = 0
    for keyword in keywords:
        if keyword.isascii():
            pattern = r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])"
            if re.search(pattern, text):
                hits += 1
        elif keyword in text:
            hits += 1
    return hits


def _has_code_ext(name: str) -> bool:
    return name.lower().endswith(_CODE_EXTS)


def _is_test_file(path: str) -> bool:
    text = str(path).strip().replace("\\", "/")
    if not text:
        return False
    name = text.rsplit("/", 1)[-1]
    lower = name.lower()
    if re.search(
        r"^tests?\.(?:py|js|jsx|ts|tsx|mjs|cjs|go|rs|rb|java|cs|cpp|cc|php)$",
        lower,
    ):
        return True
    if lower.startswith(("test_", "test-")) and _has_code_ext(lower):
        return True
    if re.search(
        r"_(?:test|spec)\.(?:py|js|jsx|ts|tsx|mjs|cjs|go|rs|rb|java|cs|cpp|cc|php)$",
        lower,
    ):
        return True
    if re.search(r"\.(?:test|spec)\.(?:js|jsx|ts|tsx|mjs|cjs)$", lower):
        return True
    if lower.endswith("_spec.rb") or re.search(r"^tests?\.(?:java|cs|kt)$", lower):
        return True
    if re.search(r"(?:Test|Tests|Spec)\.(?:java|cs|kt)$", name):
        return True
    parts = text.lower().split("/")
    if len(parts) > 1 and any(
        part in {"test", "tests", "__tests__", "spec", "specs"}
        for part in parts[:-1]
    ):
        return _has_code_ext(lower)
    return False


def _last_output_is_test(outputs: list[str]) -> bool:
    return bool(outputs) and _is_test_file(outputs[-1])


def _starts_with_organize(goal: str) -> bool:
    cleaned = _POLITE_PREFIX_RE.sub("", goal.strip().lower(), count=1)
    return any(cleaned.startswith(prefix) for prefix in _ORG_PREFIXES)


def _has_followup_research_action(goal: str) -> bool:
    pattern = (
        r"(?:(?:并|再|然后|同时|以及|及|并且|还要)\s*"
        r"(?:做|进行|开展|做一次)?\s*(?:深入|深度|系统|全面)?\s*"
        r"(?:调研|研究|调查|分析|对比|比较|评估|论证)"
        r"|(?:and|then|also|plus)\s+(?:do|conduct|perform|run)?\s*"
        r"(?:in-depth|deep|systematic|comprehensive)?\s*"
        r"(?:research|investigate|survey|analy[sz]e|compare|evaluate|assess|review))"
    )
    return bool(re.search(pattern, goal))


def _dev_status(
    goal: str, inputs: list[str], outputs: list[str], org_hits: int
) -> tuple[bool, bool, int]:
    dev_hits = _keyword_hits(goal, _DEV_CUES)
    last_test = _last_output_is_test(outputs)
    if last_test:
        code_output = any(
            _has_code_ext(item) and not _is_test_file(item) for item in outputs
        )
        if dev_hits > 0 or code_output or org_hits == 0:
            return True, False, dev_hits
        return False, False, dev_hits
    return False, dev_hits > 0, dev_hits


def _research_state(
    goal: str, inputs: list[str], outputs: list[str]
) -> tuple[bool, dict[str, int]]:
    strong = _keyword_hits(goal, _STRONG_RESEARCH)
    weak = _keyword_hits(goal, _WEAK_RESEARCH)
    complexity = _keyword_hits(goal, _COMPLEXITY)
    org = _keyword_hits(goal, _ORG_CUES)
    research = strong > 0 or (weak > 0 and complexity > 0)
    if research and org and complexity == 0 and strong > 0:
        if _starts_with_organize(goal) and not _has_followup_research_action(goal):
            research = False
    return research, {"strong": strong, "weak": weak, "complexity": complexity}


def _cross_state(
    goal: str, inputs: list[str], outputs: list[str]
) -> tuple[bool, int, int]:
    strong = _keyword_hits(goal, _CROSS_STRONG)
    weak = _keyword_hits(goal, _CROSS_WEAK)
    if strong > 0:
        return True, strong, weak
    if weak > 0:
        context = _keyword_hits(goal, _CROSS_CONTEXT)
        if context > 0 or len(inputs) + len(outputs) >= 2:
            return True, strong, weak
    return False, strong, weak


def _signals(goal: str, inputs: list[str], outputs: list[str]) -> dict[str, object]:
    org_hits = _keyword_hits(goal, _ORG_CUES)
    dev_eligible, dev_blocked, dev_hits = _dev_status(
        goal, inputs, outputs, org_hits
    )
    research, research_counts = _research_state(goal, inputs, outputs)
    cross, cross_strong, cross_weak = _cross_state(goal, inputs, outputs)
    return {
        "org_hits": org_hits,
        "dev_hits": dev_hits,
        "dev_eligible": dev_eligible,
        "dev_blocked": dev_blocked,
        "research": research,
        "research_strong": research_counts["strong"],
        "research_weak": research_counts["weak"],
        "complexity": research_counts["complexity"],
        "cross": cross,
        "cross_strong": cross_strong,
        "cross_weak": cross_weak,
    }


def _safe_token(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, int):
        if value < 0:
            return None
        return float(min(value, int(_MAX_TOKEN)))
    if not math.isfinite(value) or value < 0:
        return None
    return min(float(value), _MAX_TOKEN)


def _accepted(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "accepted"}
    return bool(value)


def _history_stats(history: list[dict] | None) -> dict[str, object]:
    buckets = {mode: {"tokens": [], "accepted": []} for mode in MODES}
    all_tokens: list[float] = []
    if isinstance(history, (list, tuple)):
        for item in history:
            if not isinstance(item, dict):
                continue
            mode = str(item.get("mode", "")).strip().lower()
            if mode not in buckets:
                continue
            token = _safe_token(item.get("tokens"))
            if token is not None:
                buckets[mode]["tokens"].append(token)
                all_tokens.append(token)
            if "accepted" in item:
                buckets[mode]["accepted"].append(_accepted(item.get("accepted")))
    summary: dict[str, dict[str, object]] = {}
    for mode, data in buckets.items():
        tokens = data["tokens"]
        accepted = data["accepted"]
        summary[mode] = {
            "count": len(tokens),
            "median_tokens": statistics.median(tokens) if tokens else None,
            "rate": sum(accepted) / len(accepted) if accepted else None,
            "samples": len(accepted),
        }
    return {
        "modes": summary,
        "global_median": statistics.median(all_tokens) if all_tokens else None,
    }


def _success_adjust(rate: float | None) -> float:
    if rate is None:
        return 0.0
    if rate < 0.8:
        return -(0.8 - rate)
    return 0.05


def _candidate_scores(
    signals: dict[str, object], stats: dict[str, object]
) -> dict[str, float]:
    org_hits = int(signals["org_hits"])
    scores: dict[str, float] = {"direct": 0.50 + 0.03 * min(org_hits, 3)}
    if signals["dev_eligible"]:
        dev_hits = int(signals["dev_hits"])
        scores["development"] = min(0.99, 0.95 + 0.005 * min(dev_hits, 2))
    if signals["cross"]:
        cross_strong = int(signals["cross_strong"])
        cross_weak = int(signals["cross_weak"])
        scores["crosscheck"] = min(
            0.99,
            0.84 + 0.05 * min(cross_strong, 2) + 0.02 * min(cross_weak, 2),
        )
    if signals["research"]:
        strong = int(signals["research_strong"])
        weak = int(signals["research_weak"])
        complexity = int(signals["complexity"])
        base = 0.82 + 0.05 * min(strong, 2) + 0.03 * min(complexity, 2)
        scores["research"] = min(0.99, base + 0.01 * min(weak, 3))
    modes = stats["modes"]
    for mode in list(scores):
        stat = modes.get(mode, {})
        rate = stat.get("rate")
        scores[mode] += _success_adjust(rate)
    return scores


def _pick_mode(scores: dict[str, float]) -> str:
    return min(scores, key=lambda mode: (-scores[mode], _MODE_PRIORITY[mode]))


def _heuristic_estimate(
    mode: str, goal: str, inputs: list[str], outputs: list[str]
) -> int:
    base, per_item, text_factor, output_cost = _ESTIMATE_CONFIG[mode]
    estimate = (
        base
        + len(goal) * text_factor
        + per_item * (len(inputs) + len(outputs))
        + output_cost * len(outputs)
    )
    return max(1, int(estimate + 0.5))


def _estimate_tokens(
    mode: str,
    goal: str,
    inputs: list[str],
    outputs: list[str],
    stats: dict[str, object],
) -> int:
    heuristic = _heuristic_estimate(mode, goal, inputs, outputs)
    stat = stats["modes"].get(mode, {})
    median = stat.get("median_tokens")
    if median is not None:
        return max(1, int(median + 0.5))
    global_median = stats.get("global_median")
    if global_median is None:
        return heuristic
    return max(1, int((heuristic + global_median) / 2.0 + 0.5))


def _base_reason(mode: str, signals: dict[str, object]) -> str:
    if mode == "development":
        return "最后输出为测试文件，按 development 编排并在实现后验证测试"
    if mode == "crosscheck":
        return "目标包含核对/交叉验证语义，按 crosscheck 交叉检查多份结果"
    if mode == "research":
        if signals["complexity"] or signals["research_strong"]:
            return "目标包含复杂调研/分析语义，按 research 深入调研"
        return "多输入分析任务，按 research 调研对比"
    if signals["dev_blocked"]:
        return "存在开发语义但最后输出不是测试文件，不满足 development 条件，改用 direct"
    if signals["org_hits"] and not signals["research"] and not signals["cross"]:
        return "目标为普通整理/汇总，无需复杂编排，选择 direct"
    if signals["research"] or signals["cross"] or signals["dev_eligible"]:
        return "历史成功率或成本更优，回退 direct"
    return "任务简单，无需复杂编排，选择 direct"


def _history_note(mode: str, stats: dict[str, object]) -> str:
    stat = stats["modes"].get(mode, {})
    notes: list[str] = []
    median = stat.get("median_tokens")
    if median is not None:
        notes.append(f"参考历史 token 中位数 {int(median + 0.5)}")
    elif stats.get("global_median") is not None:
        global_median = stats["global_median"]
        notes.append(f"参考全局历史 token 中位数 {int(global_median + 0.5)}")
    rate = stat.get("rate")
    if rate is not None:
        notes.append(f"该模式历史成功率 {rate:.0%}")
    return "；".join(notes)


def _compose_reason(
    mode: str,
    signals: dict[str, object],
    stats: dict[str, object],
    estimate: int,
    budget: int,
) -> str:
    parts = [_base_reason(mode, signals)]
    note = _history_note(mode, stats)
    if note:
        parts.append(note)
    if mode == "direct" and (budget <= 0 or estimate > budget):
        parts.append("预算不足，采用最低成本 direct")
    return "；".join(parts)


def choose(
    goal: str,
    inputs: list[str],
    outputs: list[str],
    budget: int,
    history: list[dict],
) -> dict:
    """Select one orchestration mode and return mode, reason, and estimate."""
    goal_text = "" if goal is None else str(goal).strip()
    inputs_clean = _clean_list(inputs)
    outputs_clean = _clean_list(outputs)
    budget_value = _normalize_budget(budget)
    stats = _history_stats(history)
    signals = _signals(goal_text.lower(), inputs_clean, outputs_clean)
    scores = _candidate_scores(signals, stats)
    mode = _pick_mode(scores)
    estimate = _estimate_tokens(
        mode, goal_text, inputs_clean, outputs_clean, stats
    )
    if mode != "direct" and (budget_value <= 0 or estimate > budget_value):
        original = mode
        original_estimate = estimate
        mode = "direct"
        estimate = _estimate_tokens(
            mode, goal_text, inputs_clean, outputs_clean, stats
        )
        reason = (
            f"预算不足（budget={budget_value}，原计划 {original} "
            f"预估 {original_estimate} tokens），压缩为 direct"
        )
        note = _history_note(mode, stats)
        if note:
            reason += "；" + note
        return {"mode": mode, "reason": reason, "estimate": estimate}
    reason = _compose_reason(mode, signals, stats, estimate, budget_value)
    return {"mode": mode, "reason": reason, "estimate": estimate}
