"""Bounded changes to supervised group DAGs. Never create extra model calls outside budget."""
import engine, ledger, strategy, coordination, live


def team_signal(team_id:str,task:str,body:str,urgent:bool=False):
    """Send normal peer mail or interrupt and resume one active task with supervisor feedback."""
    if not body.strip() or len(body)>1500 or type(urgent) is not bool:
        raise ValueError("Invalid message")
    if urgent:
        return live.team_steer(team_id,task,body)
    return coordination.team_message(team_id,task,body)


def adapt(batch,active):
    jobs=batch["jobs"]
    chief=jobs.get("chief_review",{})
    if (not chief.get("group_review") or chief["state"]!="pending" or chief["attempts"]
            or not batch.get("hard_budget") or not batch.get("budget")):
        return
    if any(job["state"] in ("blocked","failed","review") for job in jobs.values()):
        return
    finished=[j["tokens"] for j in jobs.values() if j["state"]=="done" and j["tokens"]]
    if not finished:
        return
    remaining=batch["budget"]-ledger.usage(batch,ledger.metrics(batch["id"]))
    unit=max(11000,sum(finished)//len(finished))
    capacity=max(0,remaining//unit)
    pending=[k for k in batch["order"] if jobs[k]["state"]=="pending"]
    leads=[k for k in pending if k.startswith("lead_") and jobs[k]["role"]=="organize"
           and not jobs[k]["attempts"] and not jobs[k].get("outputs") and not jobs[k].get("checkpoint")
           and k in chief["needs"] and set(jobs[k].get("needs",[]))<=set(chief["needs"])
           and not any(k in v.get("needs",[]) for v in jobs.values() if v is not chief)]
    excess=max(0,len(pending)+len(active)-capacity)
    for name in leads[:excess]:
        if not jobs[name]["prompt"].startswith("仅根据上游摘要"):
            continue
        chief["needs"].remove(name)
        for member in jobs[name]["needs"]:
            if jobs[member]["state"]=="pending":
                jobs[member]["prompt"]=jobs[member]["prompt"].replace(f"组长 {name}。","直接交总审。",1)
        del jobs[name]
        ledger.event(batch["id"],"bypass_lead",name,"保留原始凭据和独立总审")
    if excess and leads:
        batch["order"]=strategy.plan(jobs)["order"]


def reassign(batch,name,reason):
    job=batch["jobs"][name]
    job["replacement"]=True
    job.update(summary="",manifest={},session=None,continuation=False,error=reason,state="pending")
    ledger.event(batch["id"],"replacement",name,"由新会话按原始输入重做")

