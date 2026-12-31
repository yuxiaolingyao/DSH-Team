"""Local scheduling across batches, including explicit preemption and aging."""
import time
import uuid
from contextlib import contextmanager
import engine, ledger, live


def initialize():
    engine.query("""CREATE TABLE IF NOT EXISTS fleet(
        token TEXT PRIMARY KEY, batch TEXT, task TEXT, attempt INTEGER, priority INTEGER,
        arrived REAL, heartbeat REAL, state TEXT, victim TEXT UNIQUE)""")


def team_queue():
    """Show active and waiting DSH executions across projects."""
    initialize()
    rows = engine.query("""SELECT batch,task,attempt,priority,state,arrived FROM fleet
        WHERE heartbeat>? ORDER BY priority DESC, arrived""",time.time()-30)
    return [dict(zip(("batch","task","attempt","priority","state","arrived"), row)) for row in rows]


def team_expedite(team_id: str, task: str, preempt: bool = False):
    """Promote a globally queued task and optionally interrupt one other batch's first attempt."""
    initialize()
    rows = engine.query("""UPDATE fleet SET priority=100 WHERE batch=? AND task=? AND state='waiting'
        AND heartbeat>? RETURNING token""",team_id,task,time.time()-30)
    if not rows:
        raise ValueError("No live waiter")
    token = rows[0][0]
    victim = []
    if preempt:
        victim = engine.query("""UPDATE fleet SET victim=token,state='yield' WHERE token=(
            SELECT token FROM fleet WHERE batch<>? AND state='active' AND attempt=1
            AND priority<100 AND heartbeat>? ORDER BY priority,arrived DESC LIMIT 1)
            AND (SELECT count(*) FROM fleet WHERE state='active' AND heartbeat>?)>=6
            AND EXISTS(SELECT 1 FROM fleet WHERE token=? AND state='waiting')
            RETURNING batch,task""",team_id,time.time()-30,time.time()-30,token)
    ledger.event(team_id,"global_expedite",task,str(victim))
    return dict(promoted=True,victim=victim)


@contextmanager
def ticket(team,key):
    initialize()
    token = uuid.uuid4().hex
    now = time.time()
    priority = team.get("jobs",{}).get(key[1],{}).get("priority",0)
    engine.query("DELETE FROM fleet WHERE heartbeat<?",now-120)
    engine.query("INSERT INTO fleet VALUES(?,?,?,?,?,?,?,'waiting',NULL)",token,*key,priority,now,now)
    try:
        yield token
    finally:
        engine.query("DELETE FROM fleet WHERE token=?",token)


def eligible(token):
    now=time.time()
    engine.query("UPDATE fleet SET heartbeat=? WHERE token=?",now,token)
    rows=engine.query("""SELECT token FROM fleet WHERE state='waiting' AND heartbeat>?
        ORDER BY priority + CAST((?-arrived)/15 AS INTEGER) DESC,arrived
        LIMIT (SELECT max(0,6-count(*)) FROM fleet WHERE state IN ('active','yield') AND heartbeat>?)""",
        now-30,now,now-30)
    return (token,) in rows


def activate(token):
    engine.query("UPDATE fleet SET state='active',heartbeat=? WHERE token=?",time.time(),token)


def heartbeat(team,key):
    token=team.get("_ticket")
    if not token or time.monotonic()<team.get("_pulse",0):
        return
    team["_pulse"]=time.monotonic()+.5
    rows=engine.query("UPDATE fleet SET heartbeat=? WHERE token=? RETURNING state",time.time(),token)
    if rows==[("yield",)]:
        job=team["jobs"][key[1]]
        job.setdefault("_yield",dict(note="跨批次紧急工作先执行，接续原任务。",seq=None))
        ledger.event(key[0],"global_preempt",key[1])
        raise live.YieldTask()
