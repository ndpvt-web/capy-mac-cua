"""
capy-learning: Storage layer.
Single responsibility: write operations to the SQLite database.

Handles:
  - Reflection storage with FTS5 trigger auto-sync
  - TF-IDF vector precomputation on insert (for retrieve.py)
  - Segment and skill storage
  - JSON backup (append-only)
"""

import json
import math
import os
import re
from collections import Counter
from datetime import datetime
from typing import Optional

from .db import get_db, DB_PATH

BACKUP_PATH = os.path.expanduser("~/.capy-learning/data/reflections_backup.jsonl")
STOPWORDS = {
    'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to',
    'for', 'of', 'with', 'by', 'from', 'up', 'into',
}


# ── TF-IDF vector helpers (precomputed at store time) ─────────────────────────

def _tokenize(text: str) -> list:
    text = (text or '').lower()
    text = re.sub(r'[^a-z0-9\s_]', ' ', text)
    return [w for w in text.split() if len(w) > 2 and w not in STOPWORDS]


def _build_tfidf_vector(text: str, corpus_df: dict, N: int) -> dict:
    """Build TF-IDF vector for a single document given pre-computed IDF."""
    tokens = _tokenize(text)
    if not tokens:
        return {}
    tf = Counter(tokens)
    total = len(tokens)
    vec = {}
    for term, count in tf.items():
        idf = math.log((N + 1) / (corpus_df.get(term, 0) + 1)) + 1.0
        vec[term] = (count / total) * idf
    return vec


def _get_corpus_stats(conn) -> tuple:
    """Get document frequency map and total count from stored vectors."""
    rows = conn.execute('SELECT vector_json FROM tfidf_vectors').fetchall()
    N = len(rows)
    df = Counter()
    for row in rows:
        try:
            vec = json.loads(row['vector_json'])
            df.update(vec.keys())
        except Exception:
            pass
    return df, N


def _reflection_to_text(r: dict) -> str:
    return ' '.join(filter(None, [
        r.get('task_summary', ''),
        r.get('app', ''),
        r.get('runtime', ''),
        r.get('what_worked', ''),
        r.get('what_failed', ''),
        ' '.join(r.get('lessons') or ([r.get('lesson')] if r.get('lesson') else [])),
        r.get('conditions', ''),
        ' '.join(json.loads(r['tags']) if isinstance(r.get('tags'), str) else (r.get('tags') or [])),
    ]))


# ── Public API ─────────────────────────────────────────────────────────────────

def store_reflection(r: dict, db_path: str = DB_PATH) -> dict:
    """
    Insert a validated reflection.
    Returns {'id': int, 'ts': str}.
    Precomputes TF-IDF vector for retrieve.py.
    """
    conn = get_db(db_path)
    ts = datetime.utcnow().isoformat()

    # Normalize lessons list → lesson string (store as JSON array for FTS5)
    lessons = r.get('lessons')
    if isinstance(lessons, list) and lessons:
        r['lesson'] = json.dumps(lessons)
    elif isinstance(lessons, str):
        r['lesson'] = lessons  # already a string
    elif not r.get('lesson'):
        r['lesson'] = ''

    # Normalize task_summary from task_description if missing
    if not r.get('task_summary') and r.get('task_description'):
        r['task_summary'] = r['task_description']

    # Normalize JSON fields
    for field in ('actions_used', 'tags'):
        val = r.get(field)
        if isinstance(val, list):
            r[field] = json.dumps(val)
        elif val is None:
            r[field] = '[]'

    cursor = conn.execute("""
        INSERT INTO reflections
            (ts, task_summary, app, runtime, actions_used, outcome,
             what_worked, what_failed, lesson, conditions, tags,
             confidence, quality_score)
        VALUES
            (:ts, :task_summary, :app, :runtime, :actions_used, :outcome,
             :what_worked, :what_failed, :lesson, :conditions, :tags,
             :confidence, :quality_score)
    """, {
        'ts': ts,
        'task_summary': r.get('task_summary', ''),
        'app': r.get('app', ''),
        'runtime': r.get('runtime', 'unknown'),
        'actions_used': r.get('actions_used', '[]'),
        'outcome': r.get('outcome', 'unknown'),
        'what_worked': r.get('what_worked'),
        'what_failed': r.get('what_failed'),
        'lesson': r['lesson'],
        'conditions': r.get('conditions', ''),
        'tags': r.get('tags', '[]'),
        'confidence': float(r.get('confidence', 0.7)),
        'quality_score': float(r.get('quality_score', 0.0)),
    })
    new_id = cursor.lastrowid

    # Precompute TF-IDF vector (incremental approximation using existing corpus)
    try:
        df, N = _get_corpus_stats(conn)
        text = _reflection_to_text(r)
        vec = _build_tfidf_vector(text, df, N + 1)
        conn.execute(
            'INSERT OR REPLACE INTO tfidf_vectors (reflection_id, vector_json) VALUES (?, ?)',
            (new_id, json.dumps(vec))
        )
    except Exception:
        pass  # Non-critical; retrieve.py falls back to FTS5-only

    conn.commit()
    conn.close()

    # Append to JSONL backup
    try:
        os.makedirs(os.path.dirname(BACKUP_PATH), exist_ok=True)
        with open(BACKUP_PATH, 'a') as f:
            entry = {**r, 'id': new_id, 'ts': ts}
            f.write(json.dumps(entry) + '\n')
    except Exception:
        pass

    return {'id': new_id, 'ts': ts}


def get_recent_reflections(limit: int = 200, db_path: str = DB_PATH) -> list:
    """Fetch most recent N reflections for novelty/dedup checks."""
    conn = get_db(db_path)
    rows = conn.execute(
        'SELECT * FROM reflections ORDER BY id DESC LIMIT ?', (limit,)
    ).fetchall()
    conn.close()
    result = []
    for row in rows:
        d = dict(row)
        lesson_raw = d.get('lesson', '')
        # Parse lessons list if stored as JSON array
        try:
            parsed = json.loads(lesson_raw)
            if isinstance(parsed, list):
                d['lessons'] = parsed
            else:
                d['lessons'] = [lesson_raw] if lesson_raw else []
        except Exception:
            d['lessons'] = [lesson_raw] if lesson_raw else []
        result.append(d)
    return result


def record_access(memory_id: int, query_text: str, query_hash: str,
                  db_path: str = DB_PATH) -> None:
    """Log a memory access for the frequency strategy."""
    import time
    conn = get_db(db_path)
    conn.execute(
        'INSERT INTO access_log (memory_id, query_text, query_hash, accessed_at) VALUES (?,?,?,?)',
        (memory_id, query_text[:200], query_hash, int(time.time()))
    )
    conn.execute(
        'UPDATE reflections SET access_count = access_count + 1, last_accessed = ? WHERE id = ?',
        (datetime.utcnow().isoformat(), memory_id)
    )
    conn.commit()
    conn.close()


def update_cooccurrence(query_hash: str, memory_ids: list,
                        db_path: str = DB_PATH) -> None:
    """Record which memories were used together for a given query hash."""
    import time
    now = int(time.time())
    conn = get_db(db_path)
    for mid in memory_ids:
        conn.execute("""
            INSERT INTO memory_cooccurrence (query_hash, memory_id, frequency, last_seen)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(query_hash, memory_id) DO UPDATE SET
                frequency = frequency + 1,
                last_seen = excluded.last_seen
        """, (query_hash, mid, now))
    conn.commit()
    conn.close()


def store_segment(segment: dict, db_path: str = DB_PATH) -> dict:
    """Upsert a recurring action segment."""
    conn = get_db(db_path)
    now = datetime.utcnow().isoformat()
    actions = json.dumps(segment.get('actions', []))
    task_types = json.dumps(segment.get('task_types', []))
    key = segment.get('pattern_key', actions[:80])

    conn.execute("""
        INSERT INTO segments (pattern_key, actions, task_types, success_count,
            failure_count, total_count, first_seen, last_seen)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(pattern_key) DO UPDATE SET
            success_count = success_count + excluded.success_count,
            failure_count = failure_count + excluded.failure_count,
            total_count   = total_count   + excluded.total_count,
            last_seen     = excluded.last_seen
    """, (key, actions, task_types,
          segment.get('success', 0), segment.get('failure', 0), 1,
          now, now))
    conn.commit()
    conn.close()
    return {'pattern_key': key}


def store_skill(skill: dict, db_path: str = DB_PATH) -> dict:
    """Store a graduated skill."""
    conn = get_db(db_path)
    conn.execute("""
        INSERT OR REPLACE INTO skills
            (name, description, trigger_pattern, action_sequence, success_rate)
        VALUES (?, ?, ?, ?, ?)
    """, (
        skill['name'],
        skill.get('description', ''),
        skill.get('trigger_pattern', ''),
        json.dumps(skill.get('action_sequence', [])),
        float(skill.get('success_rate', 0.0)),
    ))
    conn.commit()
    conn.close()
    return {'name': skill['name']}
