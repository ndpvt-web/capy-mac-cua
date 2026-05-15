"""
capy-learning: Proactive memory retrieval engine.
Single responsibility: surface ALL relevant reflections before a task starts.

Adapted from siddhi/modules/brain-proactive-memory.js.

Three parallel strategies (scores combined):
  1. Pattern-based   — co-occurrence hash table (high confidence: +3.0)
  2. Topic-based     — hybrid FTS5+TF-IDF+RRF search on session context (+2.0 decay)
  3. Frequency-based — recently accessed memories (+0.5)

Output: [WARN]/[FACT]/[MEM] tagged context block for injection into task planning.
"""

import hashlib
import json
import re
import time
from collections import defaultdict
from typing import Optional

from .db import get_db, DB_PATH
from .retrieve import hybrid_search
from .store import record_access, update_cooccurrence


# ── Session Context ────────────────────────────────────────────────────────────

class SessionContext:
    """Tracks topics and entities within a session to build prediction queries."""

    def __init__(self):
        self.messages: list = []
        self.topics: list = []
        self.entities: list = []
        self.loaded_ids: set = set()

    def add_message(self, text: str) -> None:
        self.messages.append(text)
        self.topics.extend(self._extract_topics(text))
        self.entities.extend(self._extract_entities(text))
        # Keep rolling window
        self.topics = self.topics[-30:]
        self.entities = self.entities[-30:]

    def _extract_topics(self, text: str) -> list:
        """Extract domain topics from text."""
        topic_patterns = [
            r'\b(safari|finder|terminal|xcode|vscode|mail|calendar|notes|slack)\b',
            r'\b(web|native|electron|ax|cua|screenshot|click|type|navigate)\b',
            r'\b(button|menu|form|input|dialog|window|tab|toolbar)\b',
        ]
        topics = []
        text_lower = text.lower()
        for p in topic_patterns:
            topics.extend(re.findall(p, text_lower))
        return list(set(topics))

    def _extract_entities(self, text: str) -> list:
        """Extract app/URL/filename entities."""
        entities = []
        # App names (capitalized words)
        entities.extend(re.findall(r'\b([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\b', text))
        # URLs
        entities.extend(re.findall(r'https?://([^\s/]+)', text))
        # File paths
        entities.extend(re.findall(r'~/[\w/.-]+', text))
        return [e.lower() for e in entities[:10]]

    def get_prediction_query(self) -> str:
        """Build a composite query from session context."""
        parts = []
        if self.messages:
            parts.append(self.messages[-1])  # Most recent message
        # Add unique recent topics and entities
        seen = set()
        for item in (self.topics + self.entities):
            if item not in seen:
                seen.add(item)
                parts.append(item)
        return ' '.join(parts[:20])

    def extract_key_terms(self, text: str) -> list:
        """Extract key terms for co-occurrence lookup."""
        text_lower = text.lower()
        terms = re.findall(r'\b[a-z_]{3,}\b', text_lower)
        # Prioritize technical terms
        tech = [t for t in terms if t in {
            'safari', 'finder', 'terminal', 'xcode', 'vscode', 'electron',
            'native', 'web', 'ax_click', 'ax_type', 'screenshot', 'cua',
            'click', 'type', 'navigate', 'scroll', 'hotkey', 'form',
        }]
        other = [t for t in terms if t not in tech and len(t) > 4]
        return (tech + other)[:10]


# ── Hash helpers ────────────────────────────────────────────────────────────────

def _hash_query(text: str) -> str:
    """Stable short hash for a query string."""
    return hashlib.md5(text.lower().strip().encode()).hexdigest()[:12]


# ── Three Strategies ───────────────────────────────────────────────────────────

def _strategy_pattern(query_text: str, db_path: str) -> dict:
    """
    Pattern-based: co-occurrence hash table lookup.
    Score: +3.0 for exact query hash match, +1.0 for term hash match.
    """
    conn = get_db(db_path)
    candidates = defaultdict(float)

    # Exact query hash
    qhash = _hash_query(query_text)
    rows = conn.execute(
        'SELECT memory_id, frequency FROM memory_cooccurrence WHERE query_hash = ?',
        (qhash,)
    ).fetchall()
    for row in rows:
        candidates[row['memory_id']] += 3.0 * min(row['frequency'], 5)

    # Term-level hashes
    session = SessionContext()
    terms = session.extract_key_terms(query_text)
    for term in terms[:5]:
        thash = _hash_query(term)
        term_rows = conn.execute(
            'SELECT memory_id, frequency FROM memory_cooccurrence WHERE query_hash = ?',
            (thash,)
        ).fetchall()
        for row in term_rows:
            candidates[row['memory_id']] += 1.0

    conn.close()
    return dict(candidates)


def _strategy_topic(query_text: str, session: SessionContext,
                    db_path: str) -> dict:
    """
    Topic-based: hybrid FTS5 + TF-IDF + RRF search on session context.
    Score: 2.0 * (1 - rank/total) — decays by rank.
    """
    composite_query = session.get_prediction_query() or query_text
    results = hybrid_search(composite_query, db_path=db_path, limit=30)
    candidates = {}
    n = len(results)
    for i, r in enumerate(results):
        # Decay score by rank position
        score = 2.0 * (1.0 - i / max(n, 1))
        candidates[r['id']] = score
    return candidates


def _strategy_frequency(db_path: str, days: int = 7) -> dict:
    """
    Frequency-based: memories accessed recently get boosted.
    Score: +0.5 per memory (uniform).
    """
    conn = get_db(db_path)
    cutoff = int(time.time()) - days * 86400
    rows = conn.execute("""
        SELECT memory_id, COUNT(*) as freq
        FROM access_log
        WHERE accessed_at > ?
        GROUP BY memory_id
        ORDER BY freq DESC
        LIMIT 20
    """, (cutoff,)).fetchall()
    conn.close()
    return {row['memory_id']: 0.5 for row in rows}


# ── Merge + Fetch ──────────────────────────────────────────────────────────────

def _merge_candidates(*strategies: dict) -> list:
    """Merge scores from all strategies, sort descending."""
    merged = defaultdict(float)
    for s in strategies:
        for mid, score in s.items():
            merged[mid] += score
    return sorted(merged.items(), key=lambda x: -x[1])


def _fetch_memories(memory_ids: list, db_path: str) -> list:
    """Fetch full reflection records for a list of IDs."""
    if not memory_ids:
        return []
    conn = get_db(db_path)
    placeholders = ','.join('?' * len(memory_ids))
    rows = conn.execute(
        f'SELECT * FROM reflections WHERE id IN ({placeholders})',
        memory_ids
    ).fetchall()
    conn.close()

    results = []
    for row in rows:
        r = dict(row)
        for field in ('actions_used', 'tags'):
            try:
                r[field] = json.loads(r[field] or '[]')
            except Exception:
                r[field] = []
        results.append(r)

    # Preserve order from memory_ids (strategy score order)
    id_order = {mid: i for i, mid in enumerate(memory_ids)}
    results.sort(key=lambda x: id_order.get(x['id'], 999))
    return results


# ── Format Output ──────────────────────────────────────────────────────────────

def format_context(memories: list) -> str:
    """
    Format memories as a [WARN]/[FACT]/[MEM] tagged context block.
    Failures → [WARN], Successes → [FACT], Others → [MEM].
    Max ~300 tokens to avoid context bloat.
    """
    if not memories:
        return (
            "---TASK INTELLIGENCE---\n"
            "No prior experience for this task context.\n"
            "Default: AX-first for native apps, screenshot+coords for web/Electron.\n"
            "---END INTELLIGENCE---"
        )

    warnings = []
    facts = []
    mems = []

    for m in memories:
        outcome = (m.get('outcome') or '').lower()
        lesson = m.get('lesson', '')
        app = m.get('app', '')
        confidence = m.get('confidence', 0.7)

        tag_suffix = f"[{app}, conf={confidence:.1f}]" if app else f"[conf={confidence:.1f}]"
        line = f"• {lesson} {tag_suffix}"

        if outcome == 'failure' and confidence >= 0.6:
            warnings.append(line)
        elif outcome == 'success' and confidence >= 0.7:
            facts.append(line)
        else:
            mems.append(line)

    # Deduplicate by lesson prefix
    def dedup(lines: list) -> list:
        seen = set()
        out = []
        for line in lines:
            key = line[:50]
            if key not in seen:
                seen.add(key)
                out.append(line)
        return out

    warnings = dedup(warnings)[:8]
    facts = dedup(facts)[:6]
    mems = dedup(mems)[:4]

    sections = ["---TASK INTELLIGENCE---"]

    if warnings:
        sections.append("WARNINGS (avoid these):")
        sections.extend(warnings)

    if facts:
        sections.append("SHORTCUTS (proven fast paths):")
        sections.extend(facts)

    if mems:
        sections.append("CONTEXT:")
        sections.extend(mems)

    sections.append("---END INTELLIGENCE---")
    return '\n'.join(sections)


# ── Public API ─────────────────────────────────────────────────────────────────

_sessions: dict = {}  # session_id → SessionContext


def predict_memories(task_desc: str, session_id: str = 'default',
                     db_path: str = DB_PATH, limit: int = 30) -> list:
    """
    Run all three strategies in sequence (Python is single-threaded).
    Returns list of reflection dicts sorted by combined score.
    """
    session = _sessions.setdefault(session_id, SessionContext())
    session.add_message(task_desc)

    # Three strategies
    pattern_scores = _strategy_pattern(task_desc, db_path)
    topic_scores = _strategy_topic(task_desc, session, db_path)
    freq_scores = _strategy_frequency(db_path)

    # Merge
    ranked = _merge_candidates(pattern_scores, topic_scores, freq_scores)

    # Remove already-loaded memories
    ranked = [(mid, s) for mid, s in ranked if mid not in session.loaded_ids]

    # Take top N
    top_ids = [mid for mid, _ in ranked[:limit]]
    memories = _fetch_memories(top_ids, db_path)

    # Mark as loaded
    for m in memories:
        session.loaded_ids.add(m['id'])

    return memories


def record_usage(memory_ids: list, query_text: str,
                 session_id: str = 'default',
                 db_path: str = DB_PATH) -> None:
    """
    Record which memories the agent actually used.
    Updates co-occurrence table for future pattern-based predictions.
    """
    qhash = _hash_query(query_text)

    for mid in memory_ids:
        record_access(mid, query_text, qhash, db_path)

    update_cooccurrence(qhash, memory_ids, db_path)

    # Also index by individual terms
    session = _sessions.get(session_id, SessionContext())
    terms = session.extract_key_terms(query_text)
    for term in terms[:5]:
        thash = _hash_query(term)
        update_cooccurrence(thash, memory_ids, db_path)
