#!/usr/bin/env python3
"""
capy-memory — Unified CLI for the capy-cua learning system.

Modular architecture:
  db.py        → SQLite schema (reflections + FTS5 + co-occurrence + segments)
  validate.py  → 4D quality scorer (specificity, actionability, coherence, novelty)
  store.py     → write operations
  retrieve.py  → hybrid FTS5 + TF-IDF cosine + RRF(K=60)
  proactive.py → 3-strategy proactive engine → [WARN]/[FACT]/[MEM] context block
  reflect.py   → LLM auto post-mortem generator (Haiku via AI Gateway)

Usage:
  capy-memory init
  capy-memory setup <gateway_url> <api_key>     ← configure AI Gateway once
  capy-memory reflect '<task_json>'              ← LLM post-mortem → validate → store
  capy-memory store '<reflection_json>'          ← manual store (skip LLM)
  capy-memory retrieve '<query>'
  capy-memory predict '<task_description>'
  capy-memory record-usage '<memory_ids_json>' '<query>'
  capy-memory stats

reflect task_json fields:
  Required: task_description (str), outcome (success|failure|partial)
  Optional trajectory (rich):
    trajectory  : list of {action, output, timestamp, success}  ← capy-cua nodes
    nodes       : list of siddhi-style nodes (action, relativeTime, flags, id)
    checkpoints : list of {stepNumber, description}
    taskPlan    : {steps: [{n, desc, done}]}
    loopsDetected, stagnationsDetected, duration (ms)
    finalText   : agent's final response
  Optional simplified:
    actions_used, what_worked, what_failed, iterations, duration_s
    app, runtime
"""

import sys
import os
import json

# Add capy_memory package to path
LEARN_DIR = os.path.expanduser('~/.capy-learning')
sys.path.insert(0, LEARN_DIR)

from capy_memory.db import init_db, get_db
from capy_memory.store import store_reflection, get_recent_reflections
from capy_memory.validate import validate, check_duplicate
from capy_memory.retrieve import hybrid_search
from capy_memory.proactive import predict_memories, record_usage, format_context
from capy_memory.reflect import generate_postmortem, save_config


def cmd_init():
    init_db()
    print(json.dumps({'ok': True, 'message': 'DB initialized at ~/.capy-learning/data/memory.db'}))


def cmd_setup(gateway_url: str, api_key: str):
    """Store AI Gateway credentials for LLM reflection generation."""
    save_config(gateway_url, api_key)
    print(json.dumps({'ok': True, 'message': f'Gateway configured: {gateway_url}'}))


def cmd_reflect(json_str: str):
    """
    Full pipeline: LLM generates post-mortem → 4D validate → dedup → store.
    Matches siddhi's generatePostMortem() + learnFromTrajectory() exactly.

    task_json required fields: task_description, outcome
    optional trajectory (richest): trajectory (list of {action, output, timestamp, success})
    optional simplified: actions_used, what_worked, what_failed, iterations, duration_s
    optional metadata: app, runtime, loopsDetected, stagnationsDetected, duration, finalText
    """
    try:
        task_data = json.loads(json_str)
    except json.JSONDecodeError as e:
        print(json.dumps({'ok': False, 'error': f'Invalid JSON: {e}'}))
        sys.exit(1)

    # Support both capy-cua and siddhi field names
    task_desc = task_data.get('task_description') or task_data.get('taskDescription')
    outcome = task_data.get('outcome') or (
        'success' if task_data.get('success') is True else
        'failure' if task_data.get('success') is False else None
    )

    if not task_desc:
        print(json.dumps({'ok': False, 'error': "'task_description' (or 'taskDescription') field is required"}))
        sys.exit(1)
    if not outcome:
        print(json.dumps({'ok': False, 'error': "'outcome' field is required (success|failure|partial)"}))
        sys.exit(1)

    # Step 1: LLM generates reflection (siddhi generatePostMortem)
    try:
        reflection = generate_postmortem(task_data)
    except RuntimeError as e:
        print(json.dumps({'ok': False, 'error': f'LLM generation failed: {e}'}))
        sys.exit(1)

    # Step 2: 4D quality validation (siddhi reflection-validator)
    existing = get_recent_reflections(200)
    quality = validate(reflection, existing)

    if not quality['passed']:
        print(json.dumps({
            'ok': True,
            'stored': False,
            'reason': 'quality_below_threshold',
            'quality': quality,
            'reflection': reflection,
        }))
        return

    # Step 3: Dedup check (TF-IDF cosine, threshold 0.9)
    dup = check_duplicate(reflection, existing)
    if dup['is_duplicate']:
        print(json.dumps({
            'ok': True,
            'stored': False,
            'reason': 'duplicate',
            'matched_id': dup['matched_id'],
            'similarity': dup['similarity'],
            'reflection': reflection,
        }))
        return

    # Step 4: Store
    reflection['quality_score'] = quality['composite']
    result = store_reflection(reflection)
    print(json.dumps({
        'ok': True,
        'stored': True,
        'id': result['id'],
        'lessons': reflection.get('lessons'),
        'task_type': reflection.get('task_type'),
        'quality': quality,
    }))


def cmd_store(json_str: str):
    try:
        r = json.loads(json_str)
    except json.JSONDecodeError as e:
        print(json.dumps({'ok': False, 'error': f'Invalid JSON: {e}'}))
        sys.exit(1)

    # Accept both lessons[] (new) and lesson (legacy single string)
    lessons = r.get('lessons')
    if not lessons:
        legacy = r.get('lesson')
        if legacy:
            r['lessons'] = [legacy]
        else:
            print(json.dumps({'ok': False, 'error': "'lessons' (or 'lesson') field is required"}))
            sys.exit(1)
    elif isinstance(lessons, str):
        r['lessons'] = [lessons]

    existing = get_recent_reflections(200)
    quality = validate(r, existing)

    if not quality['passed']:
        print(json.dumps({
            'ok': True,
            'stored': False,
            'reason': 'quality_below_threshold',
            'quality': quality,
        }))
        return

    dup = check_duplicate(r, existing)
    if dup['is_duplicate']:
        print(json.dumps({
            'ok': True,
            'stored': False,
            'reason': 'duplicate',
            'matched_id': dup['matched_id'],
            'similarity': dup['similarity'],
        }))
        return

    r['quality_score'] = quality['composite']
    result = store_reflection(r)
    print(json.dumps({
        'ok': True,
        'stored': True,
        'id': result['id'],
        'quality': quality,
    }))


def cmd_retrieve(query: str):
    results = hybrid_search(query)
    lean = []
    for r in results:
        lean.append({
            'id': r['id'],
            'app': r.get('app'),
            'runtime': r.get('runtime'),
            'outcome': r.get('outcome'),
            'task_type': r.get('task_type'),
            'lessons': r.get('lessons'),
            'reflection': r.get('reflection'),
            'failure_points': r.get('failure_points'),
            'effective_strategies': r.get('effective_strategies'),
            'conditions': r.get('conditions'),
            'confidence': r.get('confidence'),
            'rrf_score': r.get('rrf_score'),
        })
    print(json.dumps({'ok': True, 'count': len(lean), 'results': lean}))


def cmd_predict(task_desc: str):
    memories = predict_memories(task_desc)
    context_block = format_context(memories)
    print(json.dumps({
        'ok': True,
        'count': len(memories),
        'context_block': context_block,
    }))


def cmd_record_usage(ids_json: str, query: str):
    try:
        ids = json.loads(ids_json)
        if not isinstance(ids, list):
            ids = [ids]
    except Exception:
        ids = []
    record_usage(ids, query)
    print(json.dumps({'ok': True, 'recorded': len(ids)}))


def cmd_stats():
    db = get_db()
    total = db.execute('SELECT COUNT(*) FROM reflections').fetchone()[0]
    success = db.execute(
        "SELECT COUNT(*) FROM reflections WHERE outcome='success'"
    ).fetchone()[0]
    failure = db.execute(
        "SELECT COUNT(*) FROM reflections WHERE outcome='failure'"
    ).fetchone()[0]
    avg_quality = db.execute(
        'SELECT AVG(quality_score) FROM reflections WHERE quality_score > 0'
    ).fetchone()[0] or 0
    segments = db.execute(
        'SELECT COUNT(*) FROM segments WHERE graduated=0'
    ).fetchone()[0]
    skills = db.execute('SELECT COUNT(*) FROM skills').fetchone()[0]
    cooccurrences = db.execute('SELECT COUNT(*) FROM memory_cooccurrence').fetchone()[0]
    db.close()

    print(json.dumps({
        'ok': True,
        'reflections': {'total': total, 'success': success, 'failure': failure},
        'avg_quality': round(avg_quality, 3),
        'pending_segments': segments,
        'graduated_skills': skills,
        'cooccurrence_entries': cooccurrences,
    }))


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    cmd = sys.argv[1]
    args = sys.argv[2:]

    if cmd != 'init':
        init_db()

    if cmd == 'init':
        cmd_init()
    elif cmd == 'setup':
        if len(args) < 2:
            print(json.dumps({'ok': False, 'error': 'Usage: capy-memory setup <gateway_url> <api_key>'}))
            sys.exit(1)
        cmd_setup(args[0], args[1])
    elif cmd == 'reflect':
        if not args:
            print(json.dumps({'ok': False, 'error': 'Usage: capy-memory reflect <task_json>'}))
            sys.exit(1)
        cmd_reflect(args[0])
    elif cmd == 'store':
        if not args:
            print(json.dumps({'ok': False, 'error': 'Usage: capy-memory store <reflection_json>'}))
            sys.exit(1)
        cmd_store(args[0])
    elif cmd == 'retrieve':
        if not args:
            print(json.dumps({'ok': False, 'error': 'Usage: capy-memory retrieve <query>'}))
            sys.exit(1)
        cmd_retrieve(args[0])
    elif cmd == 'predict':
        if not args:
            print(json.dumps({'ok': False, 'error': 'Usage: capy-memory predict <task_description>'}))
            sys.exit(1)
        cmd_predict(args[0])
    elif cmd == 'record-usage':
        if len(args) < 2:
            print(json.dumps({'ok': False, 'error': 'Usage: capy-memory record-usage <ids_json> <query>'}))
            sys.exit(1)
        cmd_record_usage(args[0], args[1])
    elif cmd == 'stats':
        cmd_stats()
    else:
        print(json.dumps({'ok': False, 'error': f"Unknown command: '{cmd}'"}))
        sys.exit(1)


if __name__ == '__main__':
    main()
