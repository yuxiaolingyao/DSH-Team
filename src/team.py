"""Global DSH team MCP and UTF-8 CLI."""

import json, subprocess, sys, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import engine as storage
import supervisor, ledger, artifacts, runtime, board, workflows
import cooperate
import adaptive, dispatch, refresh_inputs
import strategy, live, fleet, program, versions, integration, journal, extensions
import coordination, console_server, planner, safeguards


def schedule(team, pool, active):
    jobs = team["jobs"]
    stop = storage.control(team["id"])
    for name in list(active):
        if active[name].done():
            job = jobs[name]
            result = active.pop(name).result()
            dispatch.validate_result(team, job, result)
            live.conclude(team, job, result)
            job.update(result, ended=time.time())
            if stop == 1:
                job["state"] = "cancelled"
            elif stop == 3 and job["state"] not in ("done", "review"):
                job["state"] = "interrupted"
            if not stop:
                strategy.repair(team, job)
                cooperate.receive(team,job)
            coordination.handoff(team, job)
    if not stop:
        live.apply(team, active)
        if cooperate.reconcile(team,active):
            return
        adaptive.adapt(team,active)
    reason = dispatch.gate(team, stop)
    order = dispatch.prioritize(team) if not reason and team["parallel"] == 1 else team["order"]
    for name in cooperate.order(team,order):
        job = jobs[name]
        if job["state"] != "pending":
            continue
        states = {jobs[d]["state"] for d in job.get("needs", [])}
        if stop == 1:
            job["state"] = "cancelled"
        elif states & {"failed", "cancelled", "blocked"}:
            job["state"] = "blocked"
        elif not reason and states <= {"done"} and len(active) < team["parallel"]:
            job.update(state="running", attempts=job["attempts"] + 1, started=time.time(), ended=None)
            dispatch.claim(team, job)
            active[name] = pool.submit(storage.attempt, team, job)
    if not active:
        if stop == 1:
            team["state"] = "cancelled"
        elif reason:
            team["state"] = reason
        elif all(j["state"] == "done" for j in jobs.values()):
            team["state"] = "review" if team.get("supervised") else "done"
        if team["state"] != "running":
            supervisor.record(team, team["state"], ", ".join(supervisor.inspect(team)))


def work(team_id, generation=None):
    storage.read(team_id)
    for _ in range(50):
        with runtime.slot(storage.HOME / team_id / "lease", 1) as acquired:
            if acquired:
                if generation is None or storage.read(team_id)["started"] == generation:
                    run_queue(team_id)
                return
        time.sleep(0.1)
    raise RuntimeError("Worker still owns batch")


def run_queue(team_id):
    live.initialize()
    team = storage.read(team_id)
    active = {}
    next_refresh = 0
    with (dispatch.Serial() if team["parallel"] == 1 else ThreadPoolExecutor(team["parallel"])) as pool:
        while team["state"] == "running":
            before = {k: v["state"] for k, v in team["jobs"].items()}
            schedule(team, pool, active)
            team["heartbeat"] = time.time()
            storage.save(team)
            if any(before.get(k)!=j["state"] for k,j in team["jobs"].items()) or team["state"]!="running":
                journal.capture(team)
            for name, job in team["jobs"].items():
                if before.get(name) != job["state"]:
                    ledger.event(team_id, job["state"], name, job.get("error") or "")
            if team["state"] != "running":
                ledger.event(team_id, team["state"])
                if team["state"] in ("failed", "cancelled"):
                    coordination.remember(team)
            if time.monotonic() >= next_refresh or not active:
                board.refresh(team_id)
                next_refresh = time.monotonic() + 5
            if active:
                pool.flush() if isinstance(pool, dispatch.Serial) else time.sleep(0.5)


def persist(team):
    old = team.pop("_revision")
    rows = storage.query(
        "UPDATE teams SET data=?,stop=0 WHERE id=? AND data=? RETURNING id", json.dumps(team), team["id"], old
    )
    if not rows:
        raise RuntimeError("Batch changed. Read status again.")
    journal.capture(team)


def editable(team_id):
    rows = storage.query("SELECT data FROM teams WHERE id=?", team_id)
    if not rows:
        raise ValueError("Unknown team")
    team = storage.read(team_id)
    team["_revision"] = rows[0][0]
    return team


def start(team):
    team["state"] = "running"
    team["started"] = team["heartbeat"] = time.time()
    persist(team)
    ledger.event(team["id"], "start")
    if team.get("history"):
        decision = team["history"][-1]
        ledger.event(team["id"], decision["action"], detail=decision["note"])
    subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("guardian.py")), team["id"], str(team["started"])],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=storage.FLAGS,
        close_fds=True,
    )
    return {"id": team["id"], "state": "running"}


def team_create(
    root: str,
    tasks: list[dict],
    parallel: int = 2,
    timeout: int = 600,
    goal: str = "",
    budget: int = 0,
    supervised: bool = False,
    notes: list[str] | None = None,
    mode: str = "custom",
    request_id: str = "",
    hard_budget: bool = False,
    step_limit: int = 20,
):
    """Submit a supervised or independent task graph."""
    return create_batch(**locals())


def create_batch(
    root: str,
    tasks: list[dict],
    parallel: int = 2,
    timeout: int = 600,
    goal: str = "",
    budget: int = 0,
    supervised: bool = False,
    notes: list[str] | None = None,
    mode: str = "custom",
    request_id: str = "",
    hard_budget: bool = False,
    step_limit: int = 20,
    cooperation=None,
):
    """Submit name/prompt tasks. Optional role, inputs, outputs, needs, checkpoint. Prefer team_run."""
    if not Path(root).is_absolute() or not 1 <= parallel <= 6 or not 10 <= timeout <= 3600:
        raise ValueError("Absolute root, parallel 1..6, timeout 10..3600")
    if not isinstance(goal, str) or len(goal) > 8000 or budget < 0 or not 1 <= step_limit <= 100:
        raise ValueError("Invalid goal or budget")
    root = Path(root).resolve()
    jobs = supervisor.init_jobs(root, tasks)
    order = storage.validate(root, tasks)
    team_id = safeguards.identity(root, request_id) if request_id else uuid.uuid4().hex
    team = dict(
        id=team_id,
        root=str(root),
        jobs=jobs,
        order=order,
        parallel=parallel,
        timeout=timeout,
        goal=goal,
        budget=budget,
        supervised=supervised,
        mode=mode,
        hard_budget=hard_budget,
        step_limit=step_limit,
        history=[],
    )
    if cooperation:
        team['cooperation'] = cooperation
    ledger.initialize()
    team["context"] = ledger.context(str(root), notes or [])
    storage.command()
    team["_revision"] = json.dumps(team)
    if not safeguards.insert(team):
        return task_status(team_id)
    team["order"] = strategy.plan(jobs)["order"]
    return start(team)


def team_run(
    root: str,
    goal: str,
    tasks: list[dict] | None = None,
    inputs: list[str] | None = None,
    outputs: list[str] | None = None,
    parallel: int = 2,
    budget: int = 0,
    timeout: int = 600,
    notes: list[str] | None = None,
    request_id: str = "",
    hard_budget: bool = False,
    step_limit: int = 20,
):
    """Start supervised delegation. Single goal or a DAG of named assignments. Stops for Codex review."""
    if not goal.strip() or (tasks is not None and (inputs or outputs)):
        raise ValueError("Supply a goal. For multiple assignments set inputs/outputs on each task.")
    if tasks is None:
        tasks = [dict(name="worker", prompt="按总目标完成任务。", inputs=inputs or [], outputs=outputs or [])]
    return team_create(
        root,
        tasks,
        parallel,
        timeout,
        goal,
        budget,
        True,
        notes,
        request_id=request_id,
        hard_budget=hard_budget,
        step_limit=step_limit,
    )


def team_report(team_id: str):
    """Short results, artifact directories, review history and reported tokens."""
    team = storage.read(team_id)
    ledger.initialize()
    team.pop("context", None)
    team.pop("goal", None)
    for job in team["jobs"].values():
        job.pop("prompt")
    team["usage"] = ledger.metrics(team_id)
    team["totalTokens"] = ledger.usage(team, team["usage"])
    return team


def task_status(team_id: str):
    """Progress, exceptions and pending decisions."""
    team = storage.read(team_id)
    ledger.initialize()
    return dict(
        id=team_id,
        state=team["state"],
        tasks={k: j["state"] for k, j in team["jobs"].items()},
        attention=supervisor.inspect(team),
        tokens=ledger.usage(team, ledger.metrics(team_id)),
        control=storage.control(team_id) if team["state"] == "running" else 0,
    )


def task_wait(team_id: str, seconds: int = 30):
    """Wait for the next decision or timeout, without streaming model reasoning."""
    end = time.monotonic() + min(300, max(0, seconds))
    while True:
        status = task_status(team_id)
        if status["state"] != "running" or time.monotonic() >= end:
            return status
        time.sleep(0.5)


def task_cancel(team_id: str):
    """Stop a batch and terminate its DSH processes."""
    return team_pause(team_id, cancel=True)


def team_pause(team_id: str, interrupt: bool = False, cancel: bool = False):
    """Drain current work then pause. Interrupt kills active attempts and retains pending work."""
    team = editable(team_id)
    if team.get("state") == "running":
        level = 1 if cancel else (3 if interrupt else 2)
        storage.query(
            """UPDATE teams SET stop=CASE WHEN stop=1 OR ?=1 THEN 1 ELSE max(stop,?) END
                         WHERE id=? AND json_extract(data,'$.started')=?""",
            level,
            level,
            team_id,
            team["started"],
        )
    elif cancel and team["state"] not in ("done", "accepted", "cancelled"):
        team["state"] = "cancelled"
        for job in team["jobs"].values():
            if job["state"] in ("pending", "review"):
                job["state"] = "cancelled"
        persist(team)
        board.refresh(team_id)
    return task_status(team_id)


def team_list(root: str):
    """Find recent batches by absolute project path."""
    rows = storage.query(
        "SELECT id FROM teams WHERE json_extract(data,'$.root')=? ORDER BY rowid DESC LIMIT 20",
        str(Path(root).resolve()),
    )
    return [task_status(row[0]) for row in rows]


def team_resume(team_id: str, feedback: dict[str, str] | None = None):
    """Resume a paused batch or retry failed tasks, refreshing affected dependents."""
    return team_decide(team_id, "revise" if feedback else "resume", feedback=feedback)


def accept(team, note):
    team_id = team["id"]
    action = "accept"
    jobs = team["jobs"]
    if not all(j["state"] == "done" for j in jobs.values()):
        raise ValueError("Unfinished tasks")
    team["state"] = "accepted"
    supervisor.record(team, action, note)
    persist(team)
    ledger.event(team_id, action, detail=note)
    coordination.remember(team)
    board.refresh(team_id)
    return task_status(team_id)


def verify_decision(team, action, note):
    jobs = team["jobs"]
    if action in ("approve", "accept") and not note.strip():
        raise ValueError("Record evidence")
    if action in ("approve", "accept"):
        for job in jobs.values():
            if job["state"] in ("done", "review"):
                artifacts.check_integrity(job)
                if storage.db_input_changed(team, job, Path(team["root"])):
                    raise ValueError("Inputs changed since delegation. Review project changes first.")


def update_graph(team,action,extra):
    jobs=team["jobs"]
    if action == "approve":
        if not any(j["state"] == "review" for j in jobs.values()):
            raise ValueError("No checkpoint")
        for job in jobs.values():
            if job["state"] == "review":
                job["state"] = "done"
    if action == "extend":
        if any(j["state"] in ("failed", "blocked", "interrupted", "cancelled") for j in jobs.values()):
            raise ValueError("Resolve interrupted or failed tasks before extending")
        extend(team, extra)


def team_decide(
    team_id: str,
    action: str,
    note: str = "",
    feedback: dict[str, str] | None = None,
    extra: list[dict] | None = None,
    budget: int | None = None,
):
    """Codex: approve checkpoints, revise named tasks, extend DAG, resume, or accept final evidence."""
    team = editable(team_id)
    if team["state"] == "running":
        if action == "resume":
            return task_status(team_id)
        raise ValueError("Pause or wait first")
    if action not in ("revise", "approve", "resume", "accept", "extend") or team["state"] == "accepted":
        raise ValueError("Invalid decision or sealed batch")
    jobs = team["jobs"]
    verify_decision(team, action, note)
    if action == "accept":
        return accept(team, note)
    if action == "revise" and extra:
        program.attach(team,feedback,extra)
    update_graph(team,action,extra)
    if action == "revise" and not feedback:
        raise ValueError("Missing feedback")
    if budget is not None:
        if budget < 0:
            raise ValueError("Invalid budget")
        team["budget"] = budget
    if action in ("resume", "revise"):
        if (
            team["state"] == "budget"
            and team.get("budget")
            and team["budget"] <= ledger.usage(team, ledger.metrics(team_id))
        ):
            raise ValueError("Increase budget before resuming")
        changed = supervisor.change(team, feedback or {})
        if (
            not changed
            and team["state"] not in ("paused", "interrupted")
            and not any(j["state"] == "pending" for j in jobs.values())
        ):
            return task_status(team_id)
    supervisor.record(team, action, note or json.dumps(feedback or {}, ensure_ascii=False))
    return start(team)


def extend(team, extra):
    if not extra:
        raise ValueError("Specify extra assignments")
    root = Path(team["root"])
    existing = [
        dict(name=name, prompt="existing", needs=j.get("needs", [])) for name, j in team["jobs"].items()
    ]
    all_tasks = existing + extra
    jobs = supervisor.init_jobs(root, all_tasks)

    for task in extra:
        team["jobs"][task["name"]] = jobs[task["name"]]
    team["order"] = strategy.plan(team["jobs"])["order"]


def team_replan(team_id: str, pending: list[dict], note: str, preview: bool = True):
    """Replace all never-started tasks at a pause/checkpoint. Preview by default. Resume separately."""
    team = editable(team_id)
    if team["state"] not in ("paused", "review") or not 1 <= len(note.strip()) <= 1000:
        raise ValueError("Pause or reach review first and record rationale")
    if not isinstance(pending, list) or type(preview) is not bool:
        raise ValueError("Invalid replacement")
    fixed = {key: job for key, job in team["jobs"].items() if job["attempts"] or job["state"] != "pending"}
    specs = [dict(name=key, prompt="retained", needs=job.get("needs", [])) for key, job in fixed.items()]
    proposed = supervisor.init_jobs(Path(team["root"]), specs + pending)
    proposed.update(fixed)
    graph = strategy.plan(proposed)
    removed = sorted(team["jobs"].keys() - proposed.keys())
    if not preview:
        team.update(jobs=proposed, order=graph["order"])
        supervisor.record(team, "replan", note)
        persist(team)
        ledger.event(team_id, "replan", detail=note)
    return dict(preview=preview, removed=removed, **graph)


TOOLS = [
    cooperate.team_cooperate,
    adaptive.team_signal,
    extensions.team_plugins,
    journal.team_frames, journal.team_cost,
    integration.team_merge,
    program.team_route,
    versions.team_restore, versions.team_worktree,
    fleet.team_queue, fleet.team_expedite, program.team_program, program.team_estimate, program.team_replay,
    live.team_priority, live.team_steer,
    team_replan,
    strategy.team_graph, strategy.team_recall,
    coordination.team_message,
    dispatch.team_pool,
    refresh_inputs.team_refresh_inputs,
    coordination.team_history,
    planner.team_plan,
    planner.team_proposal,
    console_server.team_console,
    safeguards.team_health,
    safeguards.team_recover,
    board.team_board,
    workflows.team_dispatch,
    workflows.team_template,
    ledger.team_events,
    ledger.team_memory,
    artifacts.team_export,
    artifacts.team_diff,
    team_run,
    team_decide,
    team_pause,
    team_create,
    team_list,
    task_status,
    task_wait,
    task_cancel,
    team_resume,
    team_report,
]
if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        work(sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else None)
    elif len(sys.argv) > 1:
        args = json.load(sys.stdin)
        result = {f.__name__: f for f in TOOLS}[sys.argv[1]](**args)
        print(json.dumps(result, ensure_ascii=True))
    else:
        from mcp.server.fastmcp import FastMCP

        server = FastMCP("dsh-team")
        for function in TOOLS:
            server.tool()(function)
        server.run()
