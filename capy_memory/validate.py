"""
capy-learning: 4D quality scorer for reflections.

Ported from siddhi/modules/reflection-validator.js.

4 dimensions: specificity, actionability, coherence, novelty
Composite threshold: 0.6
TF-IDF cosine dedup threshold: 0.9

Key change from original capy version: lessons is now a list (matches siddhi),
not a single string. All scoring functions operate on lessons[].
"""

import math
import re
from collections import Counter
from typing import List


# ─── Specificity ────────────────────────────────────────────────────────────

_CONCRETE_PATTERNS = [
    r'\bcmd\+', r'\bctrl\+', r'\bopt\+', r'\bshift\+',
    r'\bclick\b', r'\bdouble.click\b', r'\bright.click\b',
    r'\bscroll\b', r'\bdrag\b', r'\btype\b', r'\bpress\b',
    r'\bbutton\b', r'\bmenu\b', r'\btab\b', r'\bwindow\b',
    r'\bx=\d', r'\by=\d',
    r'\bax_click\b', r'\bax_type\b', r'\bax_find\b',
    r'\bcua\b', r'\bscreencapture\b', r'\bcliclick\b',
    r'\bscreenshot\b', r'\btoolbar\b', r'\bsidebar\b',
    r'\baddress bar\b', r'\bsearch box\b', r'\btextarea\b',
    r'\bhotkey\b', r'\bkeystroke\b',
]

_VAGUE_PATTERNS = [
    r'\balways\b', r'\bbe careful\b', r'\bsomething\b', r'\bthing\b',
    r'\bproperly\b', r'\bcorrectly\b',
]


def score_specificity(lessons: List[str]) -> float:
    """Score concreteness of UI/action terms. Range 0-1."""
    if not lessons:
        return 0.5
    scores = []
    for lesson in lessons:
        lower = lesson.lower()
        concrete_hits = sum(1 for p in _CONCRETE_PATTERNS if re.search(p, lower))
        vague_hits = sum(1 for p in _VAGUE_PATTERNS if re.search(p, lower))
        score = min(1.0, 0.4 + concrete_hits * 0.2 - vague_hits * 0.15)
        scores.append(max(0.0, score))
    return sum(scores) / len(scores)


# ─── Actionability ──────────────────────────────────────────────────────────

_IMPERATIVE_PATTERNS = [
    r'\bshould\b', r'\bmust\b', r'\buse\b', r'\bavoid\b',
    r'\binstead of\b', r'\bwhen\b', r'\bif\b', r'\bprefer\b',
    r"\balways use\b", r"\bnever use\b", r"\bdon't\b", r'\bdo not\b',
]

_DESCRIPTIVE_PATTERNS = [
    r'\bwas\b', r'\bwere\b', r'\bhappened\b', r'\boccurred\b',
    r'\bthe agent\b', r'\bit tried\b', r'\bfailed to\b',
    r'\bit worked\b', r'\bsuccessfully\b',
]


def score_actionability(lessons: List[str]) -> float:
    """Score prescriptive vs descriptive language. Range 0-1."""
    if not lessons:
        return 0.5
    scores = []
    for lesson in lessons:
        lower = lesson.lower()
        imperative_hits = sum(1 for p in _IMPERATIVE_PATTERNS if re.search(p, lower))
        descriptive_hits = sum(1 for p in _DESCRIPTIVE_PATTERNS if re.search(p, lower))
        score = 0.5 + imperative_hits * 0.1 - descriptive_hits * 0.15
        scores.append(max(0.0, min(1.0, score)))
    return sum(scores) / len(scores)


# ─── Coherence ──────────────────────────────────────────────────────────────

_SUCCESS_WORDS = {'success', 'worked', 'effective', 'use', 'prefer', 'reliable', 'fast', 'correct'}
_FAILURE_WORDS = {'avoid', 'fail', 'failed', "don't", 'never', 'broken', 'wrong', 'error', 'issue'}


def score_coherence(reflection: dict) -> float:
    """
    Check if lesson tone matches outcome. Starts at 0.5, adjusts by signal.
    Ported from siddhi scoreCoherence().
    """
    outcome = (reflection.get("outcome") or "").lower()
    lessons = reflection.get("lessons") or []
    if isinstance(lessons, str):
        lessons = [lessons]
    failure_points = reflection.get("failure_points") or []
    effective_strategies = reflection.get("effective_strategies") or []

    if not lessons:
        return 0.5

    lessons_text = " ".join(lessons).lower()
    lesson_words = set(re.findall(r"\b\w+\b", lessons_text))

    score = 0.5
    if "success" in outcome or outcome == "success":
        if lesson_words & _SUCCESS_WORDS:
            score += 0.2
        if effective_strategies:
            score += 0.1
        if lesson_words & _FAILURE_WORDS and not (lesson_words & _SUCCESS_WORDS):
            score -= 0.2
    elif "fail" in outcome or outcome in ("failure", "partial"):
        if lesson_words & _FAILURE_WORDS:
            score += 0.2
        if failure_points:
            score += 0.1
        if lesson_words & _SUCCESS_WORDS and not (lesson_words & _FAILURE_WORDS):
            score -= 0.2
    else:
        score = 0.6   # unknown outcome — neutral pass

    return max(0.0, min(1.0, score))


# ─── Novelty ────────────────────────────────────────────────────────────────

_CAUSAL_PATTERNS = [
    r'\bbecause\b', r'\bsince\b', r'\bdue to\b', r'\bso that\b',
    r'\bwhich causes\b', r'\bwhich means\b', r'\btherefore\b',
]

_DISCOVERY_PATTERNS = [
    r'\bdiscovered\b', r'\bfound that\b', r'\bcounterintuitively\b',
    r'\bsurprisingly\b', r'\bunexpectedly\b', r'\bactually\b',
]

_TRIVIAL_PATTERNS = [
    r'\bimportant\b', r'\bnecessary\b', r'\bkey\b', r'\bessential\b',
    r'\bcritical\b', r'\bnote that\b',
]


def score_novelty(lessons: List[str]) -> float:
    """
    Score causal reasoning and discovery language; penalize short/trivial lessons.
    Ported from siddhi scoreNovelty().
    """
    if not lessons:
        return 0.5
    scores = []
    for lesson in lessons:
        lower = lesson.lower()
        words = lower.split()
        if len(words) < 5:
            scores.append(0.2)
            continue
        score = 0.5
        score += sum(1 for p in _CAUSAL_PATTERNS if re.search(p, lower)) * 0.15
        score += sum(1 for p in _DISCOVERY_PATTERNS if re.search(p, lower)) * 0.1
        score -= sum(1 for p in _TRIVIAL_PATTERNS if re.search(p, lower)) * 0.1
        scores.append(max(0.0, min(1.0, score)))
    return sum(scores) / len(scores)


# ─── TF-IDF helpers for dedup ───────────────────────────────────────────────

def _tokenize(text: str) -> List[str]:
    return re.findall(r'\b[a-z]{2,}\b', text.lower())


def _tfidf_vector(tokens: List[str], idf: dict) -> dict:
    tf = Counter(tokens)
    total = sum(tf.values()) or 1
    return {t: (count / total) * idf.get(t, 1.0) for t, count in tf.items()}


def _cosine(a: dict, b: dict) -> float:
    common = set(a) & set(b)
    if not common:
        return 0.0
    dot = sum(a[t] * b[t] for t in common)
    mag_a = math.sqrt(sum(v * v for v in a.values()))
    mag_b = math.sqrt(sum(v * v for v in b.values()))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


def _build_idf(docs: List[str]) -> dict:
    N = len(docs) or 1
    df: Counter = Counter()
    for doc in docs:
        for t in set(_tokenize(doc)):
            df[t] += 1
    return {t: math.log(N / count) for t, count in df.items()}


def _reflection_doc(r: dict) -> str:
    """Combine lessons (+ reflection field) into one string for similarity."""
    lessons = r.get("lessons") or []
    if isinstance(lessons, str):
        lessons = [lessons]
    parts = list(lessons)
    if r.get("reflection"):
        parts.append(r["reflection"])
    return " ".join(parts)


# ─── Public API ─────────────────────────────────────────────────────────────

def validate(reflection: dict, existing: List[dict]) -> dict:
    """
    Run 4D quality scoring.
    Returns {passed, composite, specificity, actionability, coherence, novelty}.
    Threshold: composite >= 0.6.
    """
    lessons = reflection.get("lessons") or []
    if isinstance(lessons, str):
        lessons = [lessons]

    specificity = score_specificity(lessons)
    actionability = score_actionability(lessons)
    coherence = score_coherence(reflection)
    novelty = score_novelty(lessons)

    composite = (specificity + actionability + coherence + novelty) / 4

    return {
        "passed": composite >= 0.6,
        "composite": round(composite, 3),
        "specificity": round(specificity, 3),
        "actionability": round(actionability, 3),
        "coherence": round(coherence, 3),
        "novelty": round(novelty, 3),
    }


def check_duplicate(reflection: dict, existing: List[dict], threshold: float = 0.9) -> dict:
    """
    TF-IDF cosine dedup check. Threshold 0.9 (same as siddhi).
    Returns {is_duplicate, matched_id, similarity}.
    """
    if not existing:
        return {"is_duplicate": False, "matched_id": None, "similarity": 0.0}

    new_text = _reflection_doc(reflection)
    existing_texts = [_reflection_doc(r) for r in existing]

    idf = _build_idf([new_text] + existing_texts)
    new_vec = _tfidf_vector(_tokenize(new_text), idf)

    max_sim = 0.0
    matched_id = None
    for r, ex_text in zip(existing, existing_texts):
        ex_vec = _tfidf_vector(_tokenize(ex_text), idf)
        sim = _cosine(new_vec, ex_vec)
        if sim > max_sim:
            max_sim = sim
            matched_id = r.get("id")

    return {
        "is_duplicate": max_sim >= threshold,
        "matched_id": matched_id,
        "similarity": round(max_sim, 4),
    }
