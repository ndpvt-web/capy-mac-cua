# capy-mac-cua

Hybrid Mac desktop controller for HappyCapy AI — combines AX accessibility tree (fast, label-based) with visual screenshot + coordinates (universal fallback).

Built for Apple Silicon Mac. Includes a self-improving reflection engine that learns from every task.

## Architecture

```
AX TREE FIRST  (~1.5s, no screenshot needed)
  capy-ax binary → fuzzy-match by label → click element center
  FALLBACK: screenshot → read base64 → view coords → click X Y
```

**AX for:** native macOS apps (Finder, Safari toolbar, Mail, Notes, Xcode…)
**Visual for:** web pages, Electron apps (VS Code, Slack, Discord, Figma), browser content

## Quick Install

```bash
git clone https://github.com/ndpvt-web/capy-mac-cua
cd capy-mac-cua
bash install.sh
```

Requires: macOS (Apple Silicon), [Homebrew](https://brew.sh), `cliclick` (`brew install cliclick`), and the `capy-ax` binary.

## Usage

```bash
# AX tree — native apps, no screenshot needed
cua ax_click "New Folder"          # click by label
cua ax_type "Search" "hello"       # find field and type
cua ax_find "Save"                 # list matching elements

# Visual — universal, works everywhere
cua screenshot                     # capture screen → base64
cua click 735 478                  # click at coordinates
cua type "hello world"             # type text
cua hotkey cmd c                   # keyboard shortcut

# Reflection engine — learning plugin
cua reflect_predict "task desc"    # pre-task: get relevant memories
cua reflect_post '{"task_description":"...","outcome":"success","trajectory":[...]}'
cua reflect_status                 # stats
cua reflect_toggle                 # enable/disable
```

## Structure

```
capy-mac-cua/
├── SKILL.md                    # Claude Code skill file
├── capy_cua.py                 # Main controller (625 lines)
├── plugins/
│   └── reflection.py           # Reflection engine plugin (deletable)
├── capy_memory/                # Learning engine package
│   ├── db.py                   # SQLite schema
│   ├── validate.py             # 4D quality scoring
│   ├── store.py                # Write operations
│   ├── retrieve.py             # Hybrid FTS5+TF-IDF+RRF search
│   ├── proactive.py            # 3-strategy proactive retrieval
│   └── reflect.py              # LLM post-mortem generator
├── capy_memory_cli.py          # capy-memory CLI entry point
├── install.sh                  # One-command installer
└── references/
    └── reflection.md           # Reflection engine full reference
```

## Reflection Engine

Ported from [siddhi](https://github.com/ndpvt-web/siddhi). After each task, `cua reflect_post` calls Haiku to generate generalizable lessons, runs them through a 4D quality filter (specificity + actionability + coherence + novelty), deduplicates via TF-IDF cosine similarity, and stores in SQLite. Before each task, `cua reflect_predict` retrieves the most relevant past lessons using hybrid FTS5 + TF-IDF + RRF(K=60) search.

The reflection plugin can be removed entirely (`rm ~/capy_cua/plugins/reflection.py`) without affecting any core `cua` commands.

## Install as Claude Skill

Copy `SKILL.md` and `references/` to `~/.claude/skills/capy-mac-cua/`:

```bash
mkdir -p ~/.claude/skills/capy-mac-cua/references
cp SKILL.md ~/.claude/skills/capy-mac-cua/
cp references/reflection.md ~/.claude/skills/capy-mac-cua/references/
```
