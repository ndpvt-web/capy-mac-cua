# Reflection Engine — Full Reference

## reflect_post Full Schema

```json
{
  "task_description": "Open Safari and search for ROS2 nav2 documentation",
  "outcome": "success | failure | partial",
  "app": "Safari",
  "runtime": "web | native | electron | terminal",
  "trajectory": [
    {
      "action": "ax_click New Tab button in Safari toolbar",
      "output": "{\"ok\":true,\"clicked\":true,\"element\":\"New Tab\",\"role\":\"AXButton\"}",
      "timestamp": 1700000000000,
      "success": true
    },
    {
      "action": "cua click address bar at top of browser window",
      "output": "focused",
      "timestamp": 1700000001500,
      "success": true
    },
    {
      "action": "cua type \"nav2 documentation site:docs.nav2.org\"",
      "output": "{\"ok\":true}",
      "timestamp": 1700000002100,
      "success": true
    }
  ],
  "iterations": 3,
  "duration_s": 4.2,
  "what_worked": "ax_click for Safari toolbar, cua click for web address bar",
  "what_failed": null
}
```

**trajectory action field**: Always describe what was visually at the target location, not bare coordinates.
- Good: `"cua click address bar at top of browser window"`
- Bad: `"cua click 735 52"` (meaningless without the screenshot)

## Simplified fallback (no trajectory)

```json
{
  "task_description": "...",
  "outcome": "success",
  "app": "Finder",
  "runtime": "native",
  "actions_used": ["ax_click New Folder", "ax_type Name Field hello"],
  "what_worked": "ax_click for toolbar, ax_type for rename field",
  "what_failed": null,
  "iterations": 2,
  "duration_s": 2.5
}
```

## reflect_predict Output

```json
{
  "ok": true,
  "count": 3,
  "context_block": "[WARN] When clicking in Safari web content, use screenshot+coords not ax_type\n[FACT] ax_click works reliably for Finder toolbar buttons\n[MEM] For VS Code: use screenshot+coords for editor area, ax_click for menu bar"
}
```

Inject `context_block` into your task planning. `[WARN]` = past failures to avoid. `[FACT]` = confirmed working approaches. `[MEM]` = general relevant lessons.

## 4D Quality Filter (threshold 0.6)

| Dimension | What it checks | Score boost |
|-----------|---------------|-------------|
| Specificity | Concrete cua command names (ax_click, screencapture, cliclick), UI terms (toolbar, address bar) | +0.2 per concrete term |
| Actionability | Prescriptive language (use, avoid, prefer, should, when) vs descriptive past-tense | +0.1 per imperative |
| Coherence | Lesson tone matches outcome — failure lessons on success tasks penalized | starts 0.5 |
| Novelty | Causal reasoning (because, due to), discovery language (found that, counterintuitively) — trivial meta-commentary penalized | +0.15 per causal |

Composite = (specificity + actionability + coherence + novelty) / 4 ≥ 0.6 to store.
Dedup: TF-IDF cosine on joined lessons[] text, threshold 0.9.

## Retrieval Architecture

- **FTS5 BM25** (keyword search on all stored lessons)
- **TF-IDF cosine** (semantic similarity via precomputed vectors)
- **RRF(K=60)** (Reciprocal Rank Fusion — fuses both lists, position-based)
- Returns ALL above relevance threshold (not fixed top-K)

### 3 Proactive Strategies (used by reflect_predict)

| Strategy | Score boost | Trigger |
|----------|-------------|---------|
| Pattern co-occurrence | +3.0 | Memories retrieved together before for same query hash |
| Topic hybrid | +2.0 decay | Semantic similarity to current session context |
| Frequency | +0.5 | Recently accessed memories |

## Plugin File Locations

```
~/capy_cua/plugins/reflection.py   ← delete to remove plugin entirely
~/capy_cua/plugins/__init__.py
~/.capy-learning/disabled          ← create to disable without deleting
~/.capy-learning/config.json       ← {"gateway_url":"...","gateway_key":"..."}
~/.capy-learning/capy_memory/      ← engine package
~/.capy-learning/data/memory.db    ← SQLite (reflections + FTS5 + co-occurrence)
~/.capy-learning/data/reflections_backup.jsonl
/opt/homebrew/bin/capy-memory      ← direct CLI (also: capy-memory stats/retrieve/store)
```

## Direct CLI (advanced use)

```bash
capy-memory stats                          # total reflections, avg quality
capy-memory retrieve "Safari web input"    # search existing memories
capy-memory predict "open safari and type" # same as cua reflect_predict
capy-memory setup <gateway_url> <key>      # configure AI Gateway (one-time)
```
