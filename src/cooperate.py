"""Opt-in bounded collaboration within the original authorization."""
from pathlib import Path
import re, initiative
import engine, ledger, supervisor, strategy, dispatch


def team_cooperate(root: str, goal: str, tasks: list[dict], request_id: str, budget: int,
                   parallel: int = 2, pairs: list[list[str]] | None = None,
                   reserves: list[dict] | None = None, timeout: int = 90, preview: bool = True, autonomy: bool = False):
    """Pair independent roots for live exchange. Reserve entries contain after and task. Preview first."""
    import team
    if not request_id.strip() or not goal.strip() or type(budget) is not int or budget < 11000:
        raise ValueError("Require goal, request ID and budget >= 11000")
    if type(parallel) is not int or not 1 <= parallel <= 6 or type(preview) is not bool:
        raise ValueError("Invalid capacity")
    options = configure(Path(root).resolve(), tasks, pairs or [], reserves or [], parallel)
    if type(autonomy) is not bool:
        raise ValueError("Invalid autonomy")
    options["autonomy"]=autonomy
    if pairs and budget < len(pairs)*44000:
        raise ValueError("Allow at least 44000 reported tokens per pair")
    if preview:
        return dict(options=options, budget=budget, parallel=parallel)
    return team.create_batch(root, tasks, parallel, timeout, goal, budget, True, mode="cooperative",
                            request_id=request_id, hard_budget=True, step_limit=max(4,min(30,budget//(11000*max(1,len(tasks))))) if autonomy else 4, cooperation=options)


def configure(root, tasks, pairs, reserves, parallel):
    jobs = supervisor.init_jobs(root, tasks)
    peers, standby = {}, {}
    if len(pairs)*2 > parallel or len(reserves)>5:
        raise ValueError("Insufficient simultaneous slots or too many reserves")
    for pair in pairs:
        if not isinstance(pair,list) or len(pair)!=2 or pair[0]==pair[1]:
            raise ValueError("Expected distinct pair")
        for name, other in (pair,pair[::-1]):
            if name not in jobs or name in peers or jobs[name].get("needs"):
                raise ValueError("Pair must contain unique roots")
            peers[name] = other
    for entry in reserves:
        source, spec = entry["after"], entry["task"]
        if any(j.get("repair")==source for j in jobs.values()) or source not in jobs or spec.get("needs") or spec.get("repair") or spec.get("outputs"):
            raise ValueError("Reserve must be independent read-only support")
        standby[spec["name"]] = dict(spec, needs=[source])
    if len(standby)!=len(reserves):
        raise ValueError("Duplicate reserve")
    full = supervisor.init_jobs(root, tasks+list(standby.values()))
    return dict(peers=peers, standby=standby, templates={key:full[key] for key in standby})


def instructions(batch, job):
    options = batch.get("cooperation")
    if not options:
        return ""
    names = [key for key,value in options["standby"].items() if value["needs"]==[job["name"]]]
    queue = dispatch.queue(batch)
    available = queue["ready"] + [key for key,waiting in queue["waiting"].items()
                                  if waiting == [job["name"]]]
    ready = [key for key in available if key not in options["peers"]
             and not batch["jobs"][key].get("owner") and key != job["name"]]
    lines = []
    if options.get("autonomy"):
        lines.append("可独占一行 SPAWN[英文名,research] 简短任务 新增只读助手。MOVE[旧前置,后续,新前置] 或 UNLINK[前置,后续] 仅修改成员新增依赖。")
    if job.get("owner"):
        lines.append("你作为领取者 "+job["owner"]+" 继续工作，仅执行当前分工。")
    if names:
        lines.append("必要时独占一行 EXPAND[支援名] 请求支援，可选 "+str(names))
    if ready:
        lines.append("愿意接手后续任务时独占一行 CLAIM[任务名]，可选 "+str(ready))
    lines.append("需要补充依赖时独占一行 LINK[前置任务,后续任务]，仅限未启动任务和无文件前置。")
    return "\n" + "\n".join(lines)


def receive(batch, job):
    options = batch.get("cooperation")
    if not options or job["state"]!="done":
        return
    initiative.propose(batch,job)
    for parent, child in re.findall(r"(?m)^LINK\[([\w-]{1,48}),([\w-]{1,48})\]\r?$",job["summary"])[:2]:
        options.setdefault("links",[]).append([parent,child])
    for kind, target in re.findall(r"(?m)^(EXPAND|CLAIM)\[([\w-]{1,48})\]\r?$",job["summary"])[:4]:
        if kind=="EXPAND":
            options.setdefault("requests",[]).append([job["name"],target])
        elif target in dispatch.queue(batch)["ready"] and target not in options["peers"]:
            candidate = batch["jobs"][target]
            if not candidate.get("owner"):
                initiative.handover(batch,job,candidate)
                candidate["owner"] = job.get("owner",job["name"])
                ledger.event(batch["id"],"claimed",target,candidate["owner"])


def reconcile(batch, active):
    options = batch.get("cooperation",{})
    if not options.get("requests") and not options.get("links") and not options.get("actions"):
        return False
    if active:
        return True
    for parent, child in options.pop("links",[]):
        link(batch,parent,child)
    initiative.apply(batch)
    for source, target in options.pop("requests",[]):
        job = batch["jobs"].get(source)
        if job and job["state"]=="done":
            expand(batch,job,target)
    return False


def link(batch,parent,child):
    jobs = batch["jobs"]
    if any(name not in jobs or jobs[name]["state"]!="pending" or jobs[name]["attempts"]
           or name in batch["cooperation"]["peers"] for name in (parent,child)):
        return
    needs = jobs[child].get("needs",[])
    if parent in needs or jobs[parent].get("outputs"):
        return
    proposed = dict(jobs)
    proposed[child] = dict(jobs[child],needs=needs+[parent])
    try:
        plan = strategy.plan(proposed)
    except ValueError:
        ledger.event(batch["id"],"link_rejected",child,parent)
        return
    batch["cooperation"].setdefault("added",[]).append([parent,child])
    jobs[child] = proposed[child]
    batch["order"] = plan["order"]
    ledger.event(batch["id"],"dependency_added",child,parent)


def expand(batch, job, target):
    options = batch["cooperation"]
    spec = options["standby"].get(target)
    if not spec or spec["needs"] != [job["name"]] or target in batch["jobs"]:
        return
    remaining = batch["budget"] - ledger.usage(batch,ledger.metrics(batch["id"]))
    jobs = batch["jobs"]
    required = 1 + sum(item["state"] in ("pending","running") for item in jobs.values())
    if remaining < required*11000:
        ledger.event(batch["id"],"reserve_denied",target,"budget")
        job.update(state="review",error="Insufficient reserve budget")
        return
    new = options["templates"][target].copy()
    try:
        changed = engine.db_input_changed(batch,new,Path(batch["root"]))
    except (OSError,ValueError):
        changed = True
    if changed:
        job.update(state="review",error="Reserve inputs changed")
        return
    new["needs"] = [job["name"]]
    jobs[target] = new
    for name, child in jobs.items():
        if (name!=target and child["state"]=="pending" and job["name"] in child.get("needs",[])
                and child.get("role")=="review"):
            child["needs"] = child["needs"]+[target]
    batch["order"]=strategy.plan(jobs)["order"]
    ledger.event(batch["id"],"expanded",target,job["name"])


def order(batch, original):
    if not batch.get("cooperation"):
        return original
    peers = batch["cooperation"]["peers"]
    return sorted(original,key=lambda name: (name not in peers,not batch["jobs"][name].get("owner")))
