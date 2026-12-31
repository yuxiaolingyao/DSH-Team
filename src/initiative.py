"""Budgeted member proposals and scoped session handover."""
import re
from pathlib import Path
import engine, ledger, strategy, supervisor


def propose(batch, job):
    options = batch["cooperation"]
    if not options.get("autonomy"):
        return
    for line in job["summary"].splitlines()[:16]:
        if re.fullmatch(r"(SPAWN|MOVE|UNLINK)\[[\w,-]{1,150}\] ?.{0,300}",line):
            options.setdefault("actions",[]).append([job["name"],line])


def apply(batch):
    options = batch["cooperation"]
    for source,line in options.pop("actions",[])[:30]:
        try:
            if batch["jobs"][source]["state"]!="done":
                continue
            command, data = line.split("[",1)
            fields, prompt = data.split("]",1)
            if command=="SPAWN":
                spawn(batch,source,*fields.split(","),prompt.strip())
            else:
                redirect(batch,command,fields.split(","))
            ledger.event(batch["id"],"plan_changed",source,fields)
        except (ValueError,TypeError,KeyError,OSError) as error:
            ledger.event(batch["id"],"proposal_rejected",source,str(error)[:150])


def spawn(batch,source,name,role,prompt):
    options, jobs = batch["cooperation"],batch["jobs"]
    if role not in ("research","organize","review","test") or not prompt:
        raise ValueError("Read-only helper required")
    if options.get("created",0)>=3 or len(jobs)>=30 or name in options["standby"]:
        raise ValueError("Helper capacity")
    if name.lower() in {key.lower() for key in jobs}:
        raise ValueError("Duplicate helper")
    remaining = batch["budget"]-ledger.usage(batch,ledger.metrics(batch["id"]))
    if remaining<11000*(1+sum(j["state"]=="pending" for j in jobs.values())):
        raise ValueError("Helper budget")
    spec = dict(name=name,role=role,prompt="仅分析已授权材料，不执行命令。"+prompt)
    child = supervisor.init_jobs(Path(batch["root"]),[spec])[name]
    child["needs"]=[source]
    proposed = dict(jobs)
    proposed[name]=child
    for key,job in jobs.items():
        if job["role"]=="review" and job["state"]=="pending" and source in job.get("needs",[]):
            proposed[key]=dict(job,needs=job["needs"]+[name])
    commit(batch,proposed)
    options["created"]=options.get("created",0)+1


def redirect(batch,command,fields):
    old,child,*replacement=fields
    options=batch["cooperation"]
    edges=options.setdefault("added",[])
    if [old,child] not in edges or len(replacement)!=int(command=="MOVE"):
        raise ValueError("Only member-added edges may change")
    proposed=dict(batch["jobs"])
    for key in fields:
        if proposed[key]["attempts"] or proposed[key]["state"]!="pending" or key in options["peers"]:
            raise ValueError("Locked node")
    needs=[key for key in proposed[child]["needs"] if key!=old]
    if replacement and (replacement[0] in needs or proposed[replacement[0]].get("outputs")):
        raise ValueError("Invalid replacement")
    proposed[child]=dict(proposed[child],needs=needs+replacement)
    commit(batch,proposed)
    edges.remove([old,child])
    if replacement:
        edges.append([replacement[0],child])


def commit(batch,proposed):
    plan=strategy.plan(proposed)
    batch["jobs"].update(proposed)
    batch["order"]=plan["order"]


def handover(batch,job,candidate):
    if not batch["cooperation"].get("autonomy") or not job.get("session"):
        return
    scoped = any(item.get("outputs") or item.get("inputs") or item.get("needs")
                 for item in (job,candidate))
    if scoped and (candidate.get("needs") != [job["name"]] or
                   bool(job.get("outputs")) != bool(candidate.get("outputs")) or
                   job["role"] in ("review","test")):
        return
    if candidate["attempts"] or candidate["role"] in ("review","test"):
        return
    if any(item.get("inherited")==job["session"] and item["state"]!="done"
           for item in batch["jobs"].values()):
        return
    candidate["inherited"]=job["session"]
    candidate["origin"]=job.get("origin",job["name"])


from contextlib import contextmanager


@contextmanager
def launch_at(batch,job,folder):
    if not job.get("inherited") or job["attempts"]!=1:
        yield folder
        return
    target=engine.path_at(engine.HOME.resolve(),batch["id"]+"/"+job["origin"]+"/workspace")
    folder.rename(target)
    try:
        yield target
    finally:
        target.rename(folder)
