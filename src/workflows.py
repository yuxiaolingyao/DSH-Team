"""Team blueprints. The same plan can be previewed or executed."""

from pathlib import Path
import json
import engine as db
import supervisor


def assemble(goal, mode, inputs, outputs):
    if mode == "direct":
        return [dict(name="execute", role="execute", prompt=goal, inputs=inputs, outputs=outputs)]
    if mode == "crosscheck":
        return [
            dict(name="produce", role="build", prompt=goal, inputs=inputs, outputs=outputs, checkpoint=True),
            dict(
                name="review",
                role="review",
                needs=["produce"],
                inputs=[f for f in inputs if f not in outputs],
                prompt="逐项核验产物，给出通过或不通过、证据和风险。",
            ),
        ]
    if mode == "research":
        return [
            dict(
                name="evidence",
                role="research",
                prompt="收集可核实的正面依据和来源，写 evidence.md。",
                inputs=inputs,
                outputs=["evidence.md"],
            ),
            dict(
                name="risks",
                role="research",
                prompt="独立寻找限制、反证和适用边界，写 risks.md。",
                inputs=inputs,
                outputs=["risks.md"],
            ),
            dict(
                name="synthesis",
                role="organize",
                needs=["evidence", "risks"],
                prompt="对照两份材料回答总目标，说明证据强弱和分歧。",
                outputs=outputs,
            ),
        ]
    return development(mode, inputs, outputs)


def development(mode, inputs, outputs):
    if mode == "development":
        if len(outputs) < 2:
            raise ValueError("List implementation files first, one independent test file last")
        return [
            dict(
                name="build",
                role="build",
                inputs=inputs,
                outputs=outputs[:-1],
                prompt="实现约定接口。独立测试由另一人负责。",
            ),
            dict(
                name="tests",
                role="test",
                inputs=inputs,
                outputs=outputs[-1:],
                prompt="按相同契约独立写测试，覆盖正常、边界、错误，不等待实现也不伪造结果。",
            ),
        ]
    raise ValueError("Unknown workflow")


def team_dispatch(
    root: str,
    goal: str,
    mode: str = "auto",
    inputs: list[str] | None = None,
    outputs: list[str] | None = None,
    preview: bool = False,
    budget: int = 0,
    notes: list[str] | None = None,
    parallel: int = 2,
    request_id: str = "",
    hard_budget: bool = False,
):
    """One command for direct, crosscheck, research, development. Last development output is the test file."""
    import team

    if not goal.strip() or not Path(root).is_absolute():
        raise ValueError("Absolute root and goal required")
    import routing, coordination

    route = {"mode": mode, "reason": "explicit", "estimate": 0}
    if mode == "auto":
        route = routing.choose(
            goal, inputs or [], outputs or [], budget or 10**12, coordination.team_history(root)
        )
        mode = route["mode"]
        sessions = {"direct": 1, "development": 2, "research": 3, "crosscheck": 2}
        floor = sessions[mode] * 11000
        route["estimate"] = max(floor, route["estimate"])
        if budget and budget < route["estimate"] and mode != "direct":
            mode = "direct"
            route.update(mode=mode, reason="预估超出预算，合并任务", estimate=11000)

    jobs = assemble(goal, mode, inputs or [], outputs or [])
    if preview:
        supervisor.init_jobs(Path(root).resolve(), jobs)
        return dict(goal=goal, tasks=jobs, route=route)
    result = team.team_create(
        root,
        jobs,
        goal=goal,
        budget=budget,
        parallel=parallel,
        notes=notes,
        mode=mode,
        request_id=request_id,
        hard_budget=hard_budget,
        supervised=True,
    )
    return dict(result, route=route)


def team_template(root: str, name: str = "", tasks: list[dict] | None = None, goal: str = "", budget: int = 0):
    """Save or run a reusable task graph in one project. Supply neither name nor tasks to list."""
    import team
    import re

    if not Path(root).is_absolute() or not Path(root).is_dir():
        raise ValueError("Absolute project root required")
    scope = str(Path(root).resolve())
    db.query("CREATE TABLE IF NOT EXISTS templates(root TEXT,name TEXT,spec TEXT,PRIMARY KEY(root,name))")
    if not name and tasks is None:
        return dict(names=[r[0] for r in db.query("SELECT name FROM templates WHERE root=?", scope)])
    if not re.fullmatch(r"[\w-]{1,64}", name):
        raise ValueError("Invalid name")
    if tasks is not None:
        supervisor.init_jobs(Path(scope), tasks)
        db.query("INSERT OR REPLACE INTO templates VALUES(?,?,?)", scope, name, json.dumps(tasks))
        return dict(saved=name)
    rows = db.query("SELECT spec FROM templates WHERE root=? AND name=?", scope, name)
    if not rows:
        raise ValueError("Unknown template")
    spec = json.loads(rows[0][0])
    if not goal:
        return dict(tasks=spec)
    return team.team_run(scope, goal, spec, budget=budget)
