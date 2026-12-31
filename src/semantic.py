"""Local BGE sentence embeddings. No prompts or folders leave this process."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from threading import Lock

LOCK = Lock()
ROOT = Path(__file__).parent
MODEL = (ROOT.parent if ROOT.name == "src" else ROOT) / "models"
DIGESTS = {
    "model.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}


@lru_cache(maxsize=1)
def load():
    import onnxruntime
    import tokenizers
    for name, expected in DIGESTS.items():
        if sha256((MODEL / name).read_bytes()).hexdigest() != expected:
            raise ValueError("Embedding asset integrity error: " + name)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 2
    model = onnxruntime.InferenceSession(str(MODEL / "model.onnx"), options, providers=["CPUExecutionProvider"])
    encoder = tokenizers.Tokenizer.from_file(str(MODEL / "tokenizer.json")).compile()
    return model, encoder


@lru_cache(maxsize=512)
def vector(text):
    import numpy
    with LOCK:
        model, encoder = load()
        ids = encoder.encode(text).ids
        if len(ids) > 512:
            ids = ids[:511] + ids[-1:]
        tokens = numpy.array([ids], dtype=numpy.int64)
        tensor = model.run(None, dict(input_ids=tokens, attention_mask=numpy.ones_like(tokens),
                                      token_type_ids=numpy.zeros_like(tokens)))[0]
        embedding = tensor[0, 0] if tensor.ndim == 3 else tensor[0]
        return embedding / max(numpy.linalg.norm(embedding), 1e-9)


def indexed(root,text):
    import engine, numpy
    digest=sha256((DIGESTS["model.onnx"]+text).encode()).hexdigest()
    rows=engine.query("SELECT data FROM embeddings WHERE root=? AND digest=?",root,digest)
    if rows and len(rows[0][0])==2048:
        return numpy.frombuffer(rows[0][0],dtype=numpy.float32)
    value=vector(text).astype(numpy.float32)
    engine.query("INSERT OR REPLACE INTO embeddings VALUES(?,?,?)",root,digest,value.tobytes())
    return value


def rank(query, texts, limit, root=""):
    import engine
    engine.query("CREATE TABLE IF NOT EXISTS embeddings(root TEXT,digest TEXT,data BLOB,PRIMARY KEY(root,digest))")
    target = vector("为这个句子生成表示以用于检索相关文章：" + query)
    results = []
    for index, text in enumerate(texts):
        scores = [float(target @ indexed(root,text[start:start+440])) for start in range(0, len(text), 380)]
        results.append((text, max(scores) * 100, index))
    return sorted(results, key=lambda item: -item[1])[:limit]
