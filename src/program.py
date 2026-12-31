"""Compose work groups and route evidence to a separate reviewer."""
import math, statistics, re
from pathlib import Path
import coordination, supervisor, engine, ledger


def team_estimate(root: str, count: int, budget: int = 0):
    """Estimate reported token load using per-attempt medians. No currency conversion."""
    path=Path(root)
    if not path.is_absolute() or not path.is_dir() or not 1<=count<=30 or budget<0:
        raise ValueError("Invalid project or capacity")
    ledger.initialize()
    history=coordination.team_history(root)
    samples=[]
    for entry in history[:15]:
        rows=engine.query("SELECT tokens FROM progress WHERE team=? AND tokens>0",entry["batch"])
        samples.extend(row[0] for row in rows)
        if not rows and entry["tokens"]>0:
            count_jobs=engine.query("SELECT COUNT(*) FROM teams,json_each(teams.data,'$.jobs') WHERE teams.id=?",
                                    entry["batch"])[0][0]
            if count_jobs:
                samples.append(entry["tokens"]//count_jobs)
    unit=int(statistics.median(samples)) if samples else 18000
    expected=unit*count
    return dict(samples=len(samples),unit=unit,estimated=expected,
                parallel=max(1,min(6,count,budget//max(unit,1) if budget else 6)),
                shortfall=max(0,expected-budget) if budget else 0)


def compose(items):
    if not isinstance(items,list) or not 1<=len(items)<=23:
        raise ValueError("Provide 1..23 independent work items")
    outputs=set()
    for item in items:
        for name in item.get("outputs",[]):
            key=Path(name).as_posix().casefold()
            if key in outputs or any(key.startswith(p+"/") or p.startswith(key+"/") for p in outputs):
                raise ValueError("Conflicting output: "+name)
            outputs.add(key)
    size=max(2,math.ceil(math.sqrt(len(items))))
    tasks=[]
    leads=[]
    if len(items)<=2:
        if any(i.get("needs") or i.get("repair") or i.get("checkpoint") for i in items):
            raise ValueError("Use team_run for an existing DAG")
        tasks.extend(dict(i) for i in items)
    for start in range(0,len(items) if len(items)>2 else 0,size):
        lead="lead_"+str(len(leads)+1)
        leads.append(lead)
        group=items[start:start+size]
        for spec in group:
            if spec.get("needs") or spec.get("repair") or spec.get("checkpoint"):
                raise ValueError("Use team_run for an existing DAG")
            tasks.append(dict(spec,prompt=f"组长 {lead}。"+spec["prompt"]))
        tasks.append(dict(name=lead,role="organize",needs=[item["name"] for item in group],
                          prompt="仅根据上游摘要，不使用工具。作为组长，核对成员结果和接口，指出矛盾，汇总给总审。缺陷首行 BLOCKED。限180字。"))
    tasks.append(dict(name="chief_review",role="review",group_review=True,needs=leads+[item["name"] for item in items],
                      prompt="无文件时只评估摘要。有交付文件时直接阅读并检查，禁止运行代码。独立复核各组摘要与目标的一致性，区分已验证与待证实内容。限250字。"))
    return tasks


def team_program(root: str,goal: str,items: list[dict],budget: int,request_id: str,preview: bool=True, parallel: int | None=None):
    """Build independent groups with leads and a chief reviewer. Codex verifies raw deliverables."""
    import team
    if not goal.strip() or budget<=0 or not request_id.strip():
        raise ValueError("Goal, budget and idempotency key required")
    tasks=compose(items)
    supervisor.init_jobs(Path(root),tasks)
    estimate=team_estimate(root,len(tasks),budget)
    if parallel is not None:
        if type(parallel) is not int or not 1 <= parallel <= 6:
            raise ValueError("Parallel cap must be 1..6")
        estimate["parallel"] = min(parallel, estimate["parallel"])
    if preview:
        return dict(tasks=tasks,estimate=estimate)
    if estimate["shortfall"]:
        return dict(owner="Codex",reason="insufficient group budget",estimate=estimate)
    return team.team_run(root,goal,tasks=tasks,parallel=estimate["parallel"],budget=budget,
                         hard_budget=True,request_id=request_id,step_limit=6)


def team_replay(team_id: str, after: int=0, limit: int=200):
    """Page through recorded decisions and events without exposing model reasoning."""
    engine.read(team_id)
    if after<0 or not 1<=limit<=500:
        raise ValueError("Invalid range")
    rows=engine.query("""SELECT seq,at,task,kind,detail FROM events WHERE team=? AND seq>?
                       ORDER BY seq LIMIT ?""",team_id,after,limit)
    return [dict(zip(("seq","at","task","kind","detail"),row)) for row in rows]


def attach(batch, feedback, extra):
    """Only promote existing verified ancestors to direct reviewer inputs."""
    import networkx as nx
    import strategy, artifacts
    graph=strategy.graph_of(batch["jobs"])
    for spec in extra:
        if set(spec)!={"review","sources"} or spec["review"] not in (feedback or {}):
            raise ValueError("Specify reviewer and verified sources")
        target=spec["review"]
        reviewer=batch["jobs"][target]
        if reviewer["role"]!="review" or not isinstance(spec["sources"],list):
            raise ValueError("Invalid reviewer")
        for name in spec["sources"]:
            if name not in nx.ancestors(graph,target):
                raise ValueError("Only upstream evidence is allowed")
            job=batch["jobs"][name]
            if job["state"]!="done" or not job.get("manifest"):
                raise ValueError("Missing evidence")
            artifacts.check_integrity(job)
            if name not in reviewer["needs"]:
                reviewer["needs"].append(name)
    batch["order"]=strategy.plan(batch["jobs"])["order"]


def team_route(root: str, goal: str, budget: int, request_id: str, inputs: list[str] | None = None,
               outputs: list[str] | None = None, preview: bool = True):
    """Route small work to Flash or return it to the active Codex supervisor, with no paid fallback."""
    import team
    if not goal.strip() or not request_id.strip() or budget<=0 or type(preview) is not bool:
        raise ValueError("Goal, request ID and token budget required")
    stats=team_estimate(root,1,budget)
    history=coordination.team_history(root)[:5]
    reason="bounded delegation"
    if re.search(r"最终验收|架构决策|部署生产|权限变更|安全审计",goal):
        reason="supervisor decision"
    elif stats["shortfall"]:
        reason="insufficient budget"
    elif len(history)>=3 and sum(item["state"]=="failed" for item in history)>=3:
        reason="recent project failures"
    elif not inputs and not outputs and len(goal.strip())<24:
        reason="avoid session overhead"
    result=dict(owner="Codex",reason=reason,estimate=stats)
    if reason=="bounded delegation":
        result["owner"]="DSH"
        if not preview:
            result["batch"]=team.team_run(root,goal,inputs=inputs,outputs=outputs,budget=budget,
                request_id=request_id,hard_budget=True,step_limit=6)
    return result
