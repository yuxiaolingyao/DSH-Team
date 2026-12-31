"""Offline review board with no server, external resources, or scripts."""

import time, html, os, tempfile
import engine as db
import ledger

LABELS = {
    "running": "执行中",
    "review": "待验收",
    "done": "已完成",
    "paused": "暂停",
    "pending": "等待",
    "failed": "失败",
    "cancelled": "已取消",
    "accepted": "已验收",
    "blocked": "有阻碍",
    "budget": "预算暂停",
    "interrupted": "已中断",
}
STYLE = """
body{margin:auto;padding:5vw;max-width:1024px;background:#f4f5f8;color:#16253c;font:16px/1.6 system-ui}
header{letter-spacing:2px;color:#276459;font-weight:700}h1{font-size:30px;margin:8px 0}
section{border:1px solid #d8dee9;background:white;padding:20px;margin:14px 0;border-radius:14px}
b{background:#d7f3ea;color:#005948;border-radius:9px;padding:4px 10px}
small{color:#54657c}pre{font:14px/1.7 system-ui;white-space:pre-wrap;overflow-wrap:anywhere}
progress{width:100%;accent-color:#10785f}h2{font-size:18px}p{overflow-wrap:anywhere}
"""


def safe(value):
    return html.escape(str(value))


def card(job, progress):
    state = LABELS.get(job["state"], job["state"])
    detail = job.get("error") or job.get("summary", "")
    files = " · ".join(job.get("outputs", [])) or "文字结果"
    needs = ", ".join(job.get("needs", [])) or "无"
    return f"""<section><b>{safe(state)}</b>　{safe(job["name"])} / {safe(job.get("role", "execute"))}
    <p>上游 {safe(needs)}　·　第 {job["attempts"]} 次执行　·　{safe(progress.get("phase", ""))}
    <br>{safe(files)}</p><pre>{safe(detail)}</pre>
    <small>{safe(job.get("folder", ""))}</small></section>"""


def render(team, rows):
    jobs = team["jobs"]
    count = sum(job["state"] == "done" for job in jobs.values())
    last = {entry["task"]: entry for entry in sorted(rows, key=lambda item: item["attempt"])}
    total = ledger.usage(team, rows)
    cards = "".join(card(jobs[name], last.get(name, {})) for name in team["order"])
    history = "".join(
        f"<li>{safe(row['action'])}　{safe(row['note'])}</li>" for row in team.get("history", [])[-20:]
    )
    refresh = '<meta http-equiv="refresh" content="5">' if team["state"] == "running" else ""
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">{refresh}
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>DSH · {safe(team["id"][:8])}</title><style>{STYLE}</style>
    <header>DSH / 团队进度　{safe(team["id"][:8])}</header>
    <h1>{safe(LABELS.get(team["state"], team["state"]))}　{count} / {len(jobs)}</h1>
    <progress max="{len(jobs)}" value="{count}"></progress>
    <p>{total:,} Token（含缓存）　·　预算 {team.get("budget") or "未设置"}　·　{time.strftime("%H:%M:%S")}</p>
    {cards}<h2>最近决策</h2><ol>{history}</ol><small>本地记录 · 只读 · 未验收的输出请先核对</small></html>"""


def team_board(team_id: str):
    """Refresh the offline HTML progress dashboard and return its path."""
    team = db.read(team_id)
    ledger.initialize()
    folder = db.HOME / team_id
    folder.mkdir(exist_ok=True, parents=True)
    target = folder / "board.html"
    body = render(team, ledger.metrics(team_id))
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False, encoding="utf-8") as stream:
        stream.write(body)
    try:
        os.replace(stream.name, target)
    finally:
        if os.path.exists(stream.name):
            os.unlink(stream.name)
    return dict(path=str(target), state=team["state"])


def refresh(team_id):
    try:
        team_board(team_id)
    except OSError:
        pass
