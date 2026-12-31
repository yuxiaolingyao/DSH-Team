"""Resume only abandoned bounded jobs started by the current user."""
import json,time,os
import engine,ledger,safeguards,runtime


def recover(now=None):
    now=time.time() if now is None else now
    ledger.initialize()
    rows=engine.query("""SELECT id FROM teams WHERE json_extract(data,'$.state')='running'
                       AND stop=0 ORDER BY rowid DESC""")
    results={}
    for (key,) in rows:
        try:
            batch=engine.read(key)
            age=now-batch.get("heartbeat",batch["started"])
            if batch["state"]!="interrupted" or not 60<age<=86400:
                continue
            spent=ledger.usage(batch,ledger.metrics(key))
            if (not batch.get("hard_budget") or batch.get("budget",0)-spent<11000 or
                    not batch.get("supervised") or not os.path.isdir(batch["root"])):
                results[key]="manual"
                continue
            if any(job["state"]=="running" and job["attempts"]>=2 for job in batch["jobs"].values()):
                results[key]="exhausted"
                continue
            results[key]=safeguards.team_recover(key)["state"]
        except (ValueError,KeyError,RuntimeError,OSError) as exc:
            results[key]=str(exc)[:150]
        finally:
            if key in results:
                ledger.event(key,"login_recovery",detail=results[key])
    return results


if __name__=="__main__":
    import sys
    if "--login" in sys.argv:
        time.sleep(65)
    with runtime.slot(engine.HOME/"login-lock",1) as acquired:
        if acquired:
            (engine.HOME/"last-recovery.json").write_text(json.dumps(recover()),encoding="utf8")
