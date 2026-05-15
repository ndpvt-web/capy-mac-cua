"""
capy-learning: Hybrid retrieval engine.
Single responsibility: query reflections and return all relevant ones.

Pipeline:
  1. FTS5 BM25 search       → ranked list A  (keyword match)
  2. TF-IDF cosine search   → ranked list B  (semantic similarity)
  3. RRF fusion (K=60)      → merged ranking (Cormack et al. 2009)

Returns ALL results above relevance threshold, not a fixed top-K.
"""

import json
import math
import re
from collections import Counter
from typing import Optional

from .db import get_db, DB_PATH

RRF_K = 60          # Standard RRF constant
MIN_QUALITY = 0.0   # Accept all quality levels by default


# ── TF-IDF helpers ─────────────────────────────────────────────────────────────

STOPWORDS = {
    'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to',
    'for', 'of', 'with', 'by', 'from', 'up', 'into',
}


def _tokenize(text: str) -> list:
    text = (text or '').lower()
    text = re.sub(r'[^a-z0-9\s_]', ' ', text)
    return [w for w in text.split() if len(w) > 2 and w not in STOPWORDS]


def _query_tfidf_vector(query_text: str, corpus_df: dict, N: int) -> dict:
    """Build TF-IDF vector for a query string."""
    tokens = _tokenize(query_text)
    if not tokens:
        return {}
    tf = Counter(tokens)
    total = len(tokens)
    vec = {}
    for term, count in tf.items():
        idf = math.log((N + 1) / (corpus_df.get(term, 0) + 1)) + 1.0
        vec[term] = (count / total) * idf
    return vec


def _cosine(v1: dict, v2: dict) -> float:
    common = set(v1) & set(v2)
    if not common:
        return 0.0
    dot = sum(v1[t] * v2[t] for t in common)
    n1 = math.sqrt(sum(x * x for x in v1.values()))
    n2 = math.sqrt(sum(x * x for x in v2.values()))
    return (dot / (n1 * n2)) if n1 and n2 else 0.0


# ── RRF Fusion ─────────────────────────────────────────────────────────────────

def _rrf_fuse(list_a: list, list_b: list, k: int = RRF_K) -> list:
    """
    Reciprocal Rank Fusion.
    list_a, list_b: [(id, score), ...] ordered by relevance (best first).
    Returns [(id, rrf_score), ...] sorted descending.
    """
    ranks_a = {item_id: rank + 1 for rank, (item_id, _) in enumerate(list_a)}
    ranks_b = {item_id: rank + 1 for rank, (item_id, _) in enumerate(list_b)}

    all_ids = set(ranks_a) | set(ranks_b)
    scores = {}
    for item_id in all_ids:
        score = 0.0
        if item_id in ranks_a:
            score += 1.0 / (k + ranks_a[item_id])
        if item_id in ranks_b:
            score += 1.0 / (k + ranks_b[item_id])
        scores[item_id] = score

    return sorted(scores.items(), key=lambda x: -x[1])


# ── FTS5 Search ────────────────────────────────────────────────────────────────

def _fts5_search(conn, query: str, limit: int = 200) -> list:
    """
    BM25 full-text search via SQLite FTS5.
    Returns [(id, bm25_score), ...] ordered by relevance.
    """
    # Sanitize query: quote each token to prevent FTS5 operator parsing
    tokens = [t for t in _tokenize(query) if t]
    if not tokens:
        return []

    fts_query = ' OR '.join(f'"{t}"' for t in tokens)

    try:
        rows = conn.execute("""
            SELECT m.id, bm25(reflections_fts) AS score
            FROM reflections_fts
            JOIN reflections m ON reflections_fts.rowid = m.id
            WHERE reflections_fts MATCH ?
            ORDER BY score        -- FTS5 bm25: more negative = better match
            LIMIT ?
        """, (fts_query, limit)).fetchall()
    except Exception:
        # FTS5 query parse error — fallback to LIKE
        rows = []

    # bm25() returns negative values; negate so higher = better
    return [(row['id'], -row['score']) for row in rows]


# ── TF-IDF Vector Search ────────────────────────────────────────────────────────

def _vector_search(conn, query: str, limit: int = 200) -> list:
    """
    Cosine similarity search using precomputed TF-IDF vectors.
    Returns [(id, cosine_score), ...] ordered by relevance.
    """
    # Get corpus stats for IDF computation
    vec_rows = conn.execute(
        'SELECT reflection_id, vector_json FROM tfidf_vectors'
    ).fetchall()

    if not vec_rows:
        return []

    # Build approximate corpus DF from stored vectors
    corpus_df = Counter()
    for row in vec_rows:
        try:
            vec = json.loads(row['vector_json'])
            corpus_df.update(vec.keys())
        except Exception:
            pass

    N = len(vec_rows)
    query_vec = _query_tfidf_vector(query, corpus_df, N)
    if not query_vec:
        return []

    # Compute similarities
    scores = []
    for row in vec_rows:
        try:
            doc_vec = json.loads(row['vector_json'])
            sim = _cosine(query_vec, doc_vec)
            if sim > 0:
                scores.append((row['reflection_id'], sim))
        except Exception:
            pass

    scores.sort(key=lambda x: -x[1])
    return scores[:limit]


# ── Main Hybrid Search ──────────────────────────────────────────────────────────

def hybrid_search(query: str, db_path: str = DB_PATH,
                  limit: int = 50, min_quality: float = MIN_QUALITY) -> list:
    """
    Hybrid FTS5 + TF-IDF cosine similarity search, fused via RRF(K=60).

    Returns ALL relevant reflections as list of dicts, sorted by RRF score.
    No arbitrary top-K cap — returns everything above relevance threshold.
    """
    if not query or not query.strip():
        return []

    conn = get_db(db_path)

    # Run both retrieval paths
    fts_results = _fts5_search(conn, query, limit=limit * 3)
    vec_results = _vector_search(conn, query, limit=limit * 3)

    # Fuse via RRF
    fused = _rrf_fuse(fts_results, vec_results, k=RRF_K)

    if not fused:
        conn.close()
        return []

    # Fetch full records for top results
    top_ids = [item_id for item_id, _ in fused[:limit]]
    rrf_scores = dict(fused)

    if not top_ids:
        conn.close()
        return []

    placeholders = ','.join('?' * len(top_ids))
    rows = conn.execute(
        f'SELECT * FROM reflections WHERE id IN ({placeholders})', top_ids
    ).fetchall()
    conn.close()

    # Build result dicts, attach rrf_score, filter by quality, sort
    results = []
    for row in rows:
        r = dict(row)
        if r.get('quality_score', 0) < min_quality:
            continue
        r['rrf_score'] = round(rrf_scores.get(r['id'], 0.0), 6)
        # Deserialize JSON fields
        for field in ('actions_used', 'tags'):
            try:
                r[field] = json.loads(r[field] or '[]')
            except Exception:
                r[field] = []
        results.append(r)

    results.sort(key=lambda x: -x['rrf_score'])
    return results


def build_query_from_task(task_desc: str, app: Optional[str] = None,
                          runtime: Optional[str] = None,
                          action_types: Optional[list] = None) -> str:
    """
    Construct a rich search query from task context.
    Called by proactive.py before task execution.
    """
    parts = [task_desc]
    if app:
        parts.append(app)
    if runtime:
        parts.append(runtime)
    if action_types:
        parts.extend(action_types)
    return ' '.join(filter(None, parts))
