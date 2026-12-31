"""A scoped plan draft must pass structural checks and a lead decision before launch."""

import json
from pathlib import Path
import engine as db
import artifacts, supervisor, ledger


def team_plan(
    root: str,
    goal: str,
    inputs: list[str] | None = None,
    outputs: list[str] | None = None,
    limit: int = 4,
    budget: int = 0,
):
    """Delegate planning only to DSH. Inspect with team_proposal before authorizing the graph."""
    import team

    if not 1 <= limit <= 8 or not goal.strip() or len(goal) > 6000:
        raise ValueError("Invalid size or goal")
    path = Path(root).resolve()
    for name in inputs or []:
        if not db.path_at(path, name).is_file():
            raise ValueError(name)
    for name in outputs or []:
        db.path_at(path, name)
    constraints = dict(objective=goal, inputs=inputs or [], outputs=outputs or [], limit=limit)
    instructions = (
        "只做规划，不执行任务。创建 plan.json，内容为 JSON 数组，最多 " + str(limit) + " 项。"
        "每项包含 name 英文短名、role (execute/research/build/test/review/organize)、prompt、"
        "inputs、outputs、needs（三者均为字符串数组，依赖填任务名）、checkpoint 布尔值。"
        "inputs 和 outputs 分别只能选对应允许列表内的文件。所有输出都须分配且只分配一次。"
        "依赖的输出自动传递，不需放 inputs。至少一项任务。避免无用角色。"
    )
    return team.team_create(
        root,
        [dict(name="planner", prompt=instructions, outputs=["plan.json"])],
        goal=json.dumps(constraints, ensure_ascii=False),
        budget=budget,
        supervised=True,
        mode="plan",
    )


def inspect_plan(batch):
    if batch.get("mode") != "plan" or batch["state"] not in ("review", "accepted"):
        raise ValueError("No completed proposal")
    job = batch["jobs"]["planner"]
    artifacts.check_integrity(job)
    file = Path(job["folder"]) / "plan.json"
    if file.stat().st_size > 64000:
        raise ValueError("Plan too large")
    graph = json.loads(file.read_text(encoding="utf-8-sig"))
    limits = json.loads(batch["goal"])
    if not isinstance(graph, list) or not 1 <= len(graph) <= limits["limit"]:
        raise ValueError("Invalid plan size")
    owned = []
    for spec in graph:
        if not isinstance(spec, dict) or set(spec) - {
            "name",
            "role",
            "prompt",
            "needs",
            "inputs",
            "outputs",
            "checkpoint",
        }:
            raise ValueError("Unexpected plan fields")
        if set(spec.get("inputs", [])) - set(limits["inputs"]):
            raise ValueError("Unexpected input")
        owned += spec.get("outputs", [])
    if sorted(owned) != sorted(limits["outputs"]):
        raise ValueError("Output scope mismatch")
    supervisor.init_jobs(Path(batch["root"]), graph)
    return limits["objective"], graph


def team_proposal(team_id: str, approve: bool = False, evidence: str = "", parallel: int = 2):
    """Return validated plan. On approval launch it once with the remaining token budget."""
    import team

    batch = db.read(team_id)
    objective, graph = inspect_plan(batch)
    if not approve:
        return dict(goal=objective, tasks=graph)
    if not evidence.strip() or not 1 <= parallel <= 6:
        raise ValueError("Record the lead review and check parallelism")
    remaining = batch["budget"] - ledger.usage(batch, ledger.metrics(team_id))
    if batch["budget"] and remaining <= 0:
        raise ValueError("Planning used the available budget")
    if batch["state"] == "review":
        team.team_decide(team_id, "accept", evidence)
    return team.team_create(
        batch["root"],
        graph,
        parallel=parallel,
        budget=max(0, remaining),
        goal=objective,
        supervised=True,
        mode="planned",
        request_id="plan-" + team_id,
    )
