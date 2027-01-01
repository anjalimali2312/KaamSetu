"""ReadyPath policy retrieval over official documents (`data/policy_notes.json`).

Backend selection (automatic):
  1. FAISS  (when `faiss` and `numpy` are installed) over hashed token vectors
  2. Chroma (when `chromadb` is installed) in-memory ephemeral collection
  3. TF-IDF cosine-similarity retriever (pure Python, zero extra dependencies)

Every returned document preserves `official_link` and `verified_on` so the UI always
shows provenance and verification dates.
"""
import hashlib
import json
import math
import os
import re
from collections import Counter

import config

NOTES_PATH = os.path.join(config.BASE_DIR, "data", "policy_notes.json")
_VEC_DIM = 256
_INDEX_CACHE = {"mtime": None, "docs": [], "backend": None, "index": None}


def _tokens(text: str) -> list:
    return [t for t in re.findall(r"[a-z0-9_]+", (text or "").lower()) if len(t) > 1]


def _hash_vec(text: str, dim: int = _VEC_DIM) -> list:
    vec = [0.0] * dim
    for tok in _tokens(text):
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:8], 16)
        vec[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def load_documents(path: str = NOTES_PATH) -> list:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    docs = []
    for key, val in raw.items():
        if key.startswith("_") or not isinstance(val, dict):
            continue
        tags = val.get("tags") or []
        combined = " ".join([key.replace("_", " "), val.get("title", ""), val.get("summary", ""), " ".join(tags)])
        docs.append({
            "key": key,
            "title": val.get("title", key),
            "summary": val.get("summary", ""),
            "official_link": val.get("official_link", ""),
            "verified_on": val.get("verified_on"),
            "tags": tags,
            "text": combined,
        })
    return docs


def _detect_backend() -> str:
    pref = os.getenv("RETRIEVAL_BACKEND", "auto").lower()
    if pref == "tfidf":
        return "tfidf"
    if pref in ("auto", "faiss"):
        try:
            import faiss  # noqa: F401
            import numpy  # noqa: F401
            return "faiss"
        except ImportError:
            if pref == "faiss":
                return "tfidf"
    if pref in ("auto", "chroma"):
        try:
            import chromadb  # noqa: F401
            return "chroma"
        except ImportError:
            return "tfidf"
    return "tfidf"


def _build_index(docs: list):
    backend = _detect_backend()
    if backend == "faiss":
        import faiss
        import numpy as np
        mat = np.array([_hash_vec(d["text"]) for d in docs], dtype="float32")
        idx = faiss.IndexFlatIP(mat.shape[1])
        idx.add(mat)
        return backend, idx
    if backend == "chroma":
        import chromadb
        client = chromadb.Client()
        col_name = "kaamsetu_policy_notes"
        try:
            client.delete_collection(col_name)
        except Exception:
            pass
        col = client.create_collection(col_name)
        col.add(
            ids=[d["key"] for d in docs],
            documents=[d["text"] for d in docs],
            metadatas=[{"key": d["key"]} for d in docs],
        )
        return backend, col
    # Pure-Python TF-IDF index
    n = len(docs) or 1
    df = Counter()
    tfs = []
    for d in docs:
        counts = Counter(_tokens(d["text"]))
        tfs.append(counts)
        for tok in counts:
            df[tok] += 1
    idf = {tok: math.log((n + 1) / (freq + 1)) + 1.0 for tok, freq in df.items()}
    doc_vecs = []
    for counts in tfs:
        vec = {tok: c * idf[tok] for tok, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        doc_vecs.append({tok: v / norm for tok, v in vec.items()})
    return "tfidf", {"idf": idf, "doc_vecs": doc_vecs}


def _get_index():
    try:
        mtime = os.path.getmtime(NOTES_PATH)
    except OSError:
        mtime = None
    if _INDEX_CACHE["mtime"] != mtime or not _INDEX_CACHE["docs"]:
        docs = load_documents(NOTES_PATH)
        backend, index = _build_index(docs)
        _INDEX_CACHE.update({"mtime": mtime, "docs": docs, "backend": backend, "index": index})
    return _INDEX_CACHE


def retrieve(query: str, top_k: int = 4) -> list:
    """Return top-k relevant policy documents with similarity scores and provenance."""
    cache = _get_index()
    docs = cache["docs"]
    backend = cache["backend"]
    index = cache["index"]
    if not docs:
        return []
    k = min(top_k, len(docs))

    if backend == "faiss":
        import numpy as np
        qv = np.array([_hash_vec(query)], dtype="float32")
        scores, idxs = index.search(qv, k)
        out = []
        for score, idx in zip(scores[0], idxs[0]):
            if idx < 0:
                continue
            out.append({**docs[int(idx)], "score": round(float(score), 4), "backend": "faiss"})
        return out

    if backend == "chroma":
        res = index.query(query_texts=[query], n_results=k)
        ids = (res.get("ids") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        by_key = {d["key"]: d for d in docs}
        out = []
        for i, doc_id in enumerate(ids):
            if doc_id not in by_key:
                continue
            dist = dists[i] if i < len(dists) else 1.0
            out.append({**by_key[doc_id], "score": round(1.0 / (1.0 + float(dist)), 4), "backend": "chroma"})
        return out

    # TF-IDF cosine similarity
    idf = index["idf"]
    doc_vecs = index["doc_vecs"]
    q_counts = Counter(_tokens(query))
    q_vec = {tok: c * idf.get(tok, 1.0) for tok, c in q_counts.items() if tok in idf}
    q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
    scored = []
    for doc, dvec in zip(docs, doc_vecs):
        sim = sum((v / q_norm) * dvec.get(tok, 0.0) for tok, v in q_vec.items())
        if sim > 0:
            scored.append({**doc, "score": round(sim, 4), "backend": "tfidf"})
    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored[:k]


def active_backend() -> str:
    return _get_index()["backend"] or "tfidf"
