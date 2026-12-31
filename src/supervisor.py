"""Durable review decisions, interventions and focused progress summaries."""

import time
import engine as storage
import artifacts, ledger, safeguards

ROLES = {
    "execute": "完成指定的具体工作，不扩大范围。",
    "research": "核实资料，区分事实与推测，注明可核查出处，无法核实时明确说明。",
    "build": "按约定实现，保留接口与现有行为，说明修改范围。",
    "test": "独立设计正常、边界和异常用例。只报告真实执行过的结果。",
    "review": "独立核对验收标准，列出证据、缺陷及未验证项。不要改被审查文件。发现不通过项时首行写 FAIL 并说明缺陷。",
    "organize": "整理、去重并保留来源，标出冲突和缺项。",
}


def init_jobs(root, tasks):
    storage.validate(root, tasks)
    jobs = {}
    for spec in tasks:
        if set(spec) - {
            "name",
            "prompt",
            "inputs",
            "outputs",
            "needs",
            "role",
            "checkpoint",
            "checks",
            "quality", "priority", "repair", "group_review",
        }:
            raise ValueError("Unexpected task fields")
        role = spec.get("role", "execute")
        if role not in ROLES or not isinstance(spec.get("checkpoint", False), bool):
            raise ValueError("Invalid role or checkpoint")
        if "group_review" in spec and (role!="review" or spec["group_review"] is not True):
            raise ValueError("Invalid group reviewer")
        artifacts.validate_checks(spec)
        safeguards.validate(spec)
        snapshot = {file: artifacts.digest(storage.path_at(root, file)) for file in spec.get("inputs", [])}
        jobs[spec["name"]] = dict(spec, snapshot=snapshot, role=role, state="pending", attempts=0, tokens=0)
    import strategy
    strategy.graph_of(jobs)
    return jobs


def brief(team, job):
    pieces = [ROLES[job.get("role", "execute")]]
    import extensions
    pieces.extend(extensions.registry().hook.instruction(role=job.get("role","execute")))
    if team.get("goal"):
        pieces.append("总目标（仅供参考）" + team["goal"])
    if team.get("context"):
        pieces.append("已确认项目背景，仅作参考：" + team["context"])
    if job.get("group_review"):
        pieces.append("只据具名原文归因，区分被反驳假设、成员结论、资料缺失和真正矛盾。"
                      "通过时首行 PASS 加依据。可定位的错误首行 FAIL，次行仅写 JSON，"
                      '例如 {"target":"lead_1","quote":"至少四字的逐字摘录","reason":"缺陷说明"}。无法定位时 BLOCKED。')
    if job.get("repair"):
        pieces.append("独立检查上游。首行必须以 PASS 或 FAIL 开始，写明依据。无法确认时输出 BLOCKED。")
    if job.get("checks"):
        pieces.append("验收条件：" + str(job["checks"]))
    pieces.append("分工：" + job["prompt"])
    import evidence
    pieces.extend(evidence.sources(team,job))
    pieces.append("只在当前目录工作，只写这些交付文件：" + str(job.get("outputs", [])))
    pieces.append(
        "请直接完成，避免重复探测，连续两次失败立即返回 BLOCKED。Python 用 py -B。禁止访问凭据、提交和部署。简述证据、未验证项。"
        "遇到需决策的阻碍，首行写 BLOCKED 并说明原因，停止执行。"
    )
    if job.get("replacement"):
        pieces.append("作为替补成员从原始证据独立判断，不继承前一会话结论。")
    if job.get("continuation"):
        pieces.append("上轮被中断。仅在当前工作目录操作，按最新反馈核实并完成交付。")
    if job.get("error"):
        pieces.append("主管反馈：" + job["error"])
    return "\n".join(pieces)


def hold(team, stop):
    jobs = team["jobs"].values()
    if stop == 4:
        return "budget"
    if stop in (2, 3):
        return "paused"
    if any(job["state"] in ("failed", "blocked") for job in jobs):
        return "failed"
    if any(job["state"] == "review" for job in jobs):
        return "review"
    pending = any(job["state"] == "pending" for job in jobs)
    if pending and team.get("budget") and ledger.usage(team, ledger.metrics(team["id"])) >= team["budget"]:
        return "budget"
    return ""


def inspect(team):
    items = {}
    for name, job in team["jobs"].items():
        if job["state"] in ("review", "blocked", "failed", "interrupted"):
            items[name] = dict(
                state=job["state"],
                evidence=job.get("error") or job.get("summary", "")[:400],
                folder=job.get("folder"),
                attempts=job["attempts"],
            )
    return items


def change(team, feedback):
    jobs = team["jobs"]
    if feedback.keys() - jobs.keys():
        raise ValueError("Unknown task")
    retry = set(feedback)
    for name in team["order"]:
        job = jobs[name]
        if name in feedback and (
            not isinstance(feedback[name], str) or not 0 < len(feedback[name].strip()) <= 2000
        ):
            raise ValueError("Provide concise correction")
        if name not in retry and not retry.intersection(job.get("needs", [])):
            if job["state"] in ("done", "review", "pending"):
                continue
        if job["attempts"] >= 2:
            raise ValueError("Attempt limit reached: " + name)
        if job["state"] == "running" and team["state"] == "interrupted":
            job["continuation"] = True
            job.pop("_yield", None)
        if name in feedback or retry.intersection(job.get("needs", [])):
            job["continuation"] = False
        retry.add(name)
        job.update(state="pending", error=feedback.get(name, ""))
    return retry


def record(team, action, note):
    team.setdefault("history", []).append(dict(time=int(time.time()), action=action, note=note[:1000]))
