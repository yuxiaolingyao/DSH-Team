"""Compressed, project-local revision history and usage accounting."""
import hashlib,json,time,zlib,math
import engine,ledger


def initialize():
    engine.query("""CREATE TABLE IF NOT EXISTS frames(seq INTEGER PRIMARY KEY, batch TEXT,
        at REAL, state TEXT, digest TEXT, payload BLOB)""")
    engine.query("CREATE INDEX IF NOT EXISTS frames_batch ON frames(batch,seq)")


def capture(batch):
    initialize()
    view={k:v for k,v in batch.items() if k not in ("goal","context","heartbeat","_revision","jobs")}
    view["jobs"]={n:{k:v for k,v in j.items() if k not in ("prompt","snapshot","session","_yield")}
                  for n,j in batch["jobs"].items()}
    view["usage"]=ledger.metrics(batch["id"])
    raw=json.dumps(view,sort_keys=True,ensure_ascii=False).encode()
    digest=hashlib.sha256(raw).hexdigest()
    engine.query("""INSERT INTO frames(batch,at,state,digest,payload)
        SELECT ?,?,?,?,? WHERE ? IS NOT (SELECT digest FROM frames WHERE batch=? ORDER BY seq DESC LIMIT 1)""",
        batch["id"],time.time(),batch["state"],digest,zlib.compress(raw),digest,batch["id"])


def team_frames(team_id: str, seq: int=0):
    """List recorded transitions or recover the exact recorded view of a single transition."""
    engine.read(team_id)
    initialize()
    if not seq:
        return [dict(seq=i,at=t,state=s) for i,t,s in engine.query(
            "SELECT seq,at,state FROM frames WHERE batch=? ORDER BY seq",team_id)]
    rows=engine.query("SELECT payload,digest FROM frames WHERE batch=? AND seq=?",team_id,seq)
    if not rows:
        raise ValueError("Unknown frame")
    raw=zlib.decompress(rows[0][0])
    if hashlib.sha256(raw).hexdigest()!=rows[0][1]:
        raise ValueError("Damaged history")
    return json.loads(raw)


def team_cost(team_id: str, uncached_per_million: float, cached_per_million: float):
    """Estimate with user-supplied blended rates, not provider billing."""
    batch=engine.read(team_id)
    for rate in (uncached_per_million,cached_per_million):
        if not math.isfinite(rate) or rate<0:
            raise ValueError("Invalid rate")
    rows=ledger.metrics(team_id)
    total=ledger.usage(batch,rows)
    cached=min(total,sum(r["cached"] for r in rows))
    amount=((total-cached)*uncached_per_million+cached*cached_per_million)/1000000
    return dict(estimated=round(amount,6),total=total,cached=cached,attempts=len(rows))


def compact(root):
    # Retain the audit log. Only compact derived vectors and retrieval candidates.
    engine.query("""CREATE TABLE IF NOT EXISTS embeddings(
        root TEXT,digest TEXT,data BLOB,PRIMARY KEY(root,digest))""")
    engine.query("""DELETE FROM embeddings WHERE root=? AND rowid NOT IN
        (SELECT rowid FROM embeddings WHERE root=? ORDER BY rowid DESC LIMIT 1000)""",root,root)


def candidates(root):
    return engine.query("""SELECT 'note',label,body FROM notes WHERE root=?
        UNION ALL SELECT 'accepted',batch,evidence FROM
        (SELECT batch,evidence,at,row_number() OVER(PARTITION BY evidence ORDER BY at DESC) AS rank
        FROM experience WHERE root=? AND result='accepted' AND evidence<>'' AND at>?)
        WHERE rank=1 ORDER BY 1 DESC LIMIT 250""",root,root,time.time()-180*86400)


def distinct(query,texts,limit,root):
    import semantic
    matches=semantic.rank(query,texts,min(len(texts),limit*4),root)
    selected=[]
    vectors=[]
    for result in matches:
        vector=semantic.vector(result[0][:440])
        if any(float(vector@prior)>.975 for prior in vectors):
            continue
        selected.append(result)
        vectors.append(vector)
        if len(selected)==limit:
            break
    return selected
