---
name: capy-mac-cua
description: >
  Hybrid Mac desktop controller for controlling a user's Mac Air M2 via cua CLI.
  Combines AX accessibility tree (fast, label-based, native apps) with visual
  screenshot + coordinates (universal fallback for web/Electron/any app).
  Includes a self-improving reflection engine that learns from every task.

  USE THIS SKILL whenever you need to: control or interact with the Mac desktop,
  click buttons or UI elements, type text, take screenshots, launch apps, use
  keyboard shortcuts, scroll, drag, read the clipboard, or perform any GUI task
  on the user's Mac. Also use when the user asks to "do X on my Mac", "open X",
  "click X", "type X", or any instruction that requires Mac desktop interaction.
  Use the reflection engine workflow before and after every Mac task.
---

# capy-mac-cua — Hybrid Mac Desktop Controller

## Core Architecture

```
AX TREE FIRST  (~1.5s, no screenshot needed)
  → capy-ax binary → fuzzy-match by label → click element center
  FALLBACK: screenshot → read base64 → view → click X Y coords
```

**AX for:** native macOS apps (Finder, Safari toolbar, Mail, Notes, Xcode, System Preferences…)
**Visual for:** web page content, Electron apps (VS Code, Slack, Discord, Figma), browser tabs

## Critical AX Fallback Rule

AX only sees **native AppKit/SwiftUI elements**. The moment the target is rendered by a non-Mac runtime, AX returns nothing useful — switch to screenshot + coords immediately, do not retry AX.

Switch to visual when inside:
- Any browser tab / web app (HappyCapy UI, Gmail, Notion, any website)
- Electron or cross-platform apps (VS Code, Slack, Discord, Figma, etc.)
- Canvas, games, custom renderers

## Mac Setup

- Bridge: `br_991fcd03713e5b520d5fff55` | UserId: `usr_01KG4F0QDRJS58MQH1J0BYRQQA`
- `cua` binary: `/opt/homebrew/bin/cua` → `~/capy_cua/capy_cua.py`
- `capy-ax` binary: `/opt/homebrew/bin/capy-ax`
- Screen: **1470 × 956**

## Bridge Call Template

```bash
curl -s -X POST -H "Authorization: Bearer $CAPY_SECRET" -H "Content-Type: application/json" \
  -d '{"userId":"usr_01KG4F0QDRJS58MQH1J0BYRQQA","bridgeId":"br_991fcd03713e5b520d5fff55",
       "command":"terminal/exec","payload":{"command":"cua <ACTION> [ARGS]","timeout":20}}' \
  "https://happycapy.ai/api/bridge/command"
```

---

## AX Tree Commands

| Command | What it does | Example |
|---------|--------------|---------|
| `ax_find "QUERY"` | Fuzzy-find elements by label, return top 10 | `cua ax_find "Save"` |
| `ax_click "QUERY"` | Find by label and click directly | `cua ax_click "New Project"` |
| `ax_type "FIELD" "TEXT"` | Find text field, click it, type | `cua ax_type "Search" "hello"` |
| `ax_snap X Y [RADIUS]` | Snap screenshot coords to nearest AX center | `cua ax_snap 130 230 30` |
| `ax_clickable [FILTER]` | List all clickable elements (max 60) | `cua ax_clickable "button"` |
| `ax_fields [FILTER]` | List text input fields | `cua ax_fields` |
| `ax_tree [DEPTH]` | Full AX tree to depth N (default 5) | `cua ax_tree 3` |
| `ax_focused` | Get currently focused element | `cua ax_focused` |

`ax_find` / `ax_click` uses a 5-tier cascade: exact match → starts-with → substring → reverse substring → char overlap.

`ax_click` returns: `{"ok":true,"clicked":true,"element":"Skill Store","role":"AXButton","x":128,"y":227}`

---

## Visual Commands

| Command | Example |
|---------|---------|
| `screenshot` | Returns `{image_b64, format:"png"}` |
| `click X Y` | `cua click 735 478` |
| `double_click X Y` | `cua double_click 400 300` |
| `right_click X Y` | `cua right_click 400 300` |
| `move X Y` | `cua move 200 100` |
| `drag X1 Y1 X2 Y2` | `cua drag 100 100 500 300` |
| `type "TEXT"` | `cua type "hello world"` |
| `key KEY` | `cua key return` · `cua key esc` · `cua key tab` |
| `hotkey MODS KEY` | `cua hotkey cmd c` · `cua hotkey cmd,shift s` |
| `scroll X Y up\|down [N]` | `cua scroll 735 400 down 5` |
| `screen_size` | `{"width":1470,"height":956}` |
| `mouse_pos` | `{"x":548,"y":593}` |
| `clipboard_get` | Returns clipboard text |
| `clipboard_set "TEXT"` | Sets clipboard |
| `front_app` | `{"app":"Safari","pid":78931}` |
| `launch "APP"` | `cua launch "Finder"` |
| `open "TARGET"` | `cua open "https://..."` or file path |
| `run "APPLESCRIPT"` | Raw osascript |

### Screenshot Pipeline

```bash
# 1. Capture on Mac
cua screenshot   # OR: screencapture -x /tmp/capy_screen.png via terminal/exec

# 2. If using screencapture, read via bridge files/read
bridge: files/read  path:/tmp/capy_screen.png  encoding:base64

# 3. Decode in sandbox and view
import base64
img = base64.b64decode(result["data"]["content"])
with open("/tmp/mac_view.png","wb") as f: f.write(img)
# Then: Read tool → view image → identify element positions
```

When describing a click after viewing a screenshot, always say what is visually at that location — never just bare coordinates. Say "click the blue Submit button in the bottom-right" not "click 1100 820".

---

## Hybrid Workflow (Optimal Pattern)

```
1. front_app / ax_find   → identify what's on screen without a screenshot
2. ax_click "label"      → click native elements by name (fastest path)
3. If web/Electron/unknown → screenshot → identify coords → click X Y
4. ax_snap X Y           → if you have coords from a screenshot, snap to nearest AX element to improve accuracy
5. ax_focused            → confirm the right field is focused before typing
```

**When to call ax_find first:** If unsure whether the target element exists or what it's called, run `cua ax_find "query"` to check the top matches before committing to `ax_click`.

**After clicking:** AX cache is stale — the next `ax_find`/`ax_click` will re-scan fresh automatically.

---

## Reflection Engine (capy-learning Plugin)

The reflection engine is a plugin that learns from every task. It lives at `~/capy_cua/plugins/reflection.py` and can be deleted or toggled without affecting the core `cua` commands.

### Toggle and Status

```bash
cua reflect_status    # show stats, enabled state, and plugin path
cua reflect_toggle    # flip on/off (creates ~/.capy-learning/disabled flag)
```

### Task Workflow with Learning

Run these around every Mac task:

```bash
# BEFORE the task
CONTEXT=$(cua reflect_predict "describe what you're about to do")
# → inject result["context_block"] into your planning

# ... do the task, collect trajectory ...

# AFTER the task (success or failure)
cua reflect_post '{
  "task_description": "what you attempted",
  "outcome": "success",
  "app": "Safari",
  "runtime": "web",
  "trajectory": [
    {"action": "ax_click New Tab button in toolbar", "output": "{\"ok\":true}", "timestamp": 1700000000000, "success": true},
    {"action": "cua click address bar at top of browser window", "output": "focused", "timestamp": 1700000001500, "success": true}
  ],
  "iterations": 2,
  "duration_s": 3.1
}'
```

**trajectory** is the key field — it should be a sequence of every cua call made, with a human-readable description of what was clicked/typed (not bare coordinates), the output, timestamp, and success flag. Omit if not available; `actions_used`, `what_worked`, `what_failed` are accepted as fallback.

**lessons[] format** (siddhi-exact): free-form, generalizable, max 4. The LLM generates them — do not hardcode.
- Good: `"Use ax_click for native toolbar elements — faster and more reliable than screenshot+coords"`
- Bad: `"When app=Safari use ax_click"` — too narrow, not generalizable

See `references/reflection.md` for the full schema, 4D quality filter details, and retrieval architecture.

---

## Key Notes

- `capy-ax` cold start ~1.5s — AX commands scan the full tree each call
- AX in browsers only sees the **native toolbar** (address bar, tabs) — never web page DOM
- For any content inside a browser tab: screenshot + visual coordinates, always
- `ax_find` before `ax_click` when label is uncertain — costs 1.5s but prevents misclicks
- `cua` is a thin shell wrapper: editing `~/capy_cua/capy_cua.py` takes effect immediately
