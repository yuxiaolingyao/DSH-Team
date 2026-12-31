"""Bounded, batch-local request/reply protocol. Messages confer no permissions."""
import re
import engine


def receive(batch, job, send):
    for line in job.get("summary", "").splitlines()[:30]:
        match = re.fullmatch(r"(ASK|ACK|REPLY)\[([\w-]{1,64})\] (.{1,350})", line)
        if not match:
            continue
        kind, address, body = match.groups()
        sender = job["name"]
        if kind == "ASK":
            if address in batch["jobs"] and address != sender:
                send(batch["id"], sender, address, "ASK " + body, job["attempts"])
            continue
        if not re.fullmatch("[1-9][0-9]{0,17}", address):
            continue
        request = engine.query(
            "SELECT sender,at FROM mailbox WHERE batch=? AND recipient=? AND seq=? AND body LIKE 'ASK %'",
            batch["id"], sender, int(address))
        if not request:
            continue
        recipient, created = request[0]
        source = batch["jobs"].get(recipient)
        if source and created >= (source.get("started") or 0) and source["state"] in ("done","review"):
            send(batch["id"], sender, recipient, f"{kind}[{address}] {body}", job["attempts"])


def status(batch, messages):
    requests = {item["seq"]: item for item in messages if item["body"].startswith("ASK ")}
    if not requests:
        return []
    rows = engine.query(
        "SELECT sender,recipient,body,at FROM mailbox WHERE batch=? AND seq>? ORDER BY seq",
        batch["id"], min(requests))
    states = {key: "open" for key in requests}
    for sender, recipient, body, created in rows:
        match = re.fullmatch(r"(ACK|REPLY)\[([0-9]{1,18})\] .+", body)
        if not match:
            continue
        key = int(match[2])
        item = requests.get(key)
        if not item or sender != item["recipient"] or recipient != item["sender"]:
            continue
        worker = batch["jobs"].get(sender)
        if not worker or created < (worker.get("started") or 0) or worker["state"] not in ("done","review"):
            continue
        if states[key] != "answered":
            states[key] = "answered" if match[1] == "REPLY" else "acknowledged"
    return [dict(seq=key, state=value) for key, value in states.items()
            if requests[key]["sender"] in batch["jobs"] and
            requests[key]["at"] >= (batch["jobs"][requests[key]["sender"]].get("started") or 0)]
