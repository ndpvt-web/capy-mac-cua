#!/usr/bin/env python3
"""
capy_cua.py v2 - HappyCapy Mac Desktop Controller (Hybrid: Visual + AX Tree)
Allows HappyCapy AI to see and control the Mac desktop.

TWO MODES:
  VISUAL  — screenshot + cliclick (works everywhere, slower ~1.5s)
  AX TREE — native accessibility API via capy-ax binary (~1.5s, pixel-perfect,
             finds elements by label — no coordinates needed for native apps)

HYBRID STRATEGY (from siddhi/ax-grounding.js):
  1. AX FIRST  — query accessibility tree, semantic/fuzzy match (~1.5s, exact)
  2. VISUAL    — screenshot fallback for web content, Canvas, Electron apps

Usage:
  python3 ~/capy_cua/capy_cua.py <action> [args...]

VISUAL ACTIONS:
  screenshot                      Take screenshot → JSON {image_b64, format}
  click X Y                       Left click at pixel coordinates
  double_click X Y                Double click
  right_click X Y                 Right click
  move X Y                        Move mouse cursor
  drag X1 Y1 X2 Y2               Click-drag from point to point
  type "TEXT"                     Type text into focused app
  key KEY                         Press key (return, space, tab, esc, up, down…)
  hotkey MODIFIERS KEY            e.g. "hotkey cmd c"  "hotkey cmd,shift s"
  scroll X Y up|down [AMOUNT]    Scroll at position
  screen_size                     Get screen width × height
  mouse_pos                       Get cursor position
  clipboard_get                   Read clipboard text
  clipboard_set TEXT              Write text to clipboard
  open TARGET                     Open URL or file path
  front_app                       Get name of frontmost app
  launch APP                      Launch/activate an application
  run APPLESCRIPT                 Execute an AppleScript string

AX TREE ACTIONS (faster for native apps — no screenshot needed):
  ax_clickable [QUERY]            List clickable elements (optional fuzzy filter)
  ax_fields [QUERY]               List text input fields (optional fuzzy filter)
  ax_tree [DEPTH]                 Dump full AX tree to depth (default 5)
  ax_focused                      Get currently focused element
  ax_find QUERY [ROLE]            Fuzzy-find element by title/description
  ax_click QUERY [ROLE]           Find element by label and click it directly
  ax_type QUERY TEXT              Find text field and type into it
  ax_snap X Y [RADIUS]            Snap coordinates to nearest AX element center
"""

import sys
import json
import base64
import subprocess
import os

# Path to capy-ax binary (from siddhi / ~/Projects/atlas/)
CAPY_AX = "/opt/homebrew/bin/capy-ax"

# ── Optional plugin loader ─────────────────────────────────────────────────
# Plugins live in ~/capy_cua/plugins/*.py and expose an ACTIONS dict.
# Delete a plugin file to remove it. Core cua is never modified by plugins.
_PLUGINS = {}
try:
    import importlib as _imp, glob as _glob
    _plugin_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins")
    sys.path.insert(0, os.path.dirname(_plugin_dir))
    for _pf in sorted(_glob.glob(os.path.join(_plugin_dir, "[!_]*.py"))):
        _pname = os.path.basename(_pf)[:-3]
        try:
            _mod = _imp.import_module(f"plugins.{_pname}")
            if hasattr(_mod, "ACTIONS"):
                _PLUGINS.update(_mod.ACTIONS)
        except Exception:
            pass
except Exception:
    pass
# ──────────────────────────────────────────────────────────────────────────


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def run_cmd(cmd, input_bytes=None, timeout=30):
    result = subprocess.run(cmd, capture_output=True, input=input_bytes, timeout=timeout)
    return (
        result.stdout.decode("utf-8", errors="replace"),
        result.stderr.decode("utf-8", errors="replace"),
        result.returncode,
    )


def ok(**kwargs):
    print(json.dumps({"ok": True, **kwargs}))


def err(msg):
    print(json.dumps({"ok": False, "error": msg}))
    sys.exit(1)


# ---------------------------------------------------------------------------
# AX TREE helpers (capy-ax binary from siddhi)
# ---------------------------------------------------------------------------

def _ax_query(command, *extra_args, timeout=20):
    """Run capy-ax and return parsed JSON. Raises on failure."""
    stdout, stderr, rc = run_cmd([CAPY_AX, command] + list(extra_args), timeout=timeout)
    if rc != 0:
        raise RuntimeError(stderr.strip() or f"capy-ax {command} failed (rc={rc})")
    return json.loads(stdout)


def _fuzzy_score(title, query):
    """Return similarity score 0-100. Higher = better match."""
    if not title:
        return 0
    t = title.lower()
    q = query.lower()
    if t == q:
        return 100
    if t.startswith(q):
        return 85
    if q in t:
        return 70
    if t in q:
        return 60
    # character overlap ratio
    common = sum(1 for c in q if c in t)
    return int(common / max(len(q), 1) * 40)


def _search_elements(elements, query, role_filter=None):
    """5-tier fuzzy cascade search through AX elements."""
    q = query.lower()
    scored = []
    for el in elements:
        title = el.get("title", "") or ""
        desc = el.get("description", "") or ""
        role = el.get("role", "") or ""

        if role_filter and role.lower() not in role_filter.lower():
            continue

        # Combine title + description for matching
        combined = (title + " " + desc).strip()
        score = _fuzzy_score(combined, query)

        # Boost for role relevance
        if q in role.lower():
            score = max(score, 50)

        if score > 0:
            scored.append((score, el))

    scored.sort(key=lambda x: -x[0])
    return [el for _, el in scored]


# ---------------------------------------------------------------------------
# AX TREE actions
# ---------------------------------------------------------------------------

def ax_clickable(query=None):
    try:
        data = _ax_query("clickable")
    except Exception as e:
        err(str(e))
    elements = data.get("clickable", [])
    if query:
        elements = _search_elements(elements, query)
    ok(app=data.get("app"), count=len(elements), elements=elements[:60])


def ax_fields(query=None):
    try:
        data = _ax_query("text-fields")
    except Exception as e:
        err(str(e))
    fields = data.get("textFields", [])
    if query:
        fields = _search_elements(fields, query)
    ok(app=data.get("app"), count=len(fields), fields=fields)


def ax_tree(depth=5):
    try:
        data = _ax_query("tree", str(depth))
    except Exception as e:
        err(str(e))
    ok(app=data.get("app"), tree=data.get("tree"))


def ax_focused():
    try:
        data = _ax_query("focused")
    except Exception as e:
        err(str(e))
    ok(app=data.get("app"), focused=data.get("focused"))


def ax_find(query, role_filter=None):
    """Fuzzy-find elements across clickable + text fields."""
    try:
        clickable_data = _ax_query("clickable")
        fields_data = _ax_query("text-fields")
    except Exception as e:
        err(str(e))

    all_els = clickable_data.get("clickable", []) + fields_data.get("textFields", [])
    matches = _search_elements(all_els, query, role_filter)

    if not matches:
        ok(found=False, query=query, matches=[])
        return

    ok(
        found=True,
        query=query,
        top=matches[0],
        matches=matches[:10],
        app=clickable_data.get("app"),
    )


def ax_click(query, role_filter=None):
    """Find element by label and click it — no coordinates needed."""
    try:
        data = _ax_query("clickable")
    except Exception as e:
        err(str(e))

    elements = data.get("clickable", [])
    matches = _search_elements(elements, query, role_filter)

    if not matches:
        err(f"ax_click: no element found matching '{query}'")

    best = matches[0]
    x = best.get("x")
    y = best.get("y")
    w = best.get("width", 0)
    h = best.get("height", 0)

    if x is None or y is None:
        err(f"ax_click: element '{best.get('title')}' has no position")

    # Click center of element
    cx = int(x + w / 2)
    cy = int(y + h / 2)

    _, stderr, rc = run_cmd(["cliclick", f"c:{cx},{cy}"])
    if rc != 0:
        err(f"ax_click cliclick failed: {stderr}")

    ok(
        clicked=True,
        query=query,
        element=best.get("title") or best.get("description") or best.get("role"),
        role=best.get("role"),
        x=cx, y=cy,
        app=data.get("app"),
    )


def ax_type(query, text):
    """Find text field by label, click it, then type text."""
    try:
        data = _ax_query("text-fields")
    except Exception as e:
        err(str(e))

    fields = data.get("textFields", [])
    # Also search clickable for combo boxes / search fields
    try:
        cdata = _ax_query("clickable")
        extra = [e for e in cdata.get("clickable", [])
                 if e.get("role") in ("AXComboBox", "AXSearchField")]
        fields = fields + extra
    except Exception:
        pass

    matches = _search_elements(fields, query)

    if not matches:
        err(f"ax_type: no text field found matching '{query}'")

    best = matches[0]
    x = best.get("x")
    y = best.get("y")
    w = best.get("width", 0)
    h = best.get("height", 0)

    if x is None or y is None:
        err(f"ax_type: field '{best.get('title')}' has no position")

    cx = int(x + w / 2)
    cy = int(y + h / 2)

    # Click to focus
    run_cmd(["cliclick", f"c:{cx},{cy}"])

    # Type text
    _, stderr, rc = run_cmd(["cliclick", f"t:{text}"])
    if rc != 0:
        escaped = text.replace('"', '\\"')
        script = f'tell application "System Events" to keystroke "{escaped}"'
        _, stderr2, rc2 = run_cmd(["osascript", "-e", script])
        if rc2 != 0:
            err(f"ax_type failed: {stderr} / {stderr2}")

    ok(
        typed=True,
        query=query,
        field=best.get("title") or best.get("role"),
        text=text,
        x=cx, y=cy,
    )


def ax_snap(x, y, radius=30):
    """Snap coordinates to nearest AX element center within radius pixels."""
    try:
        data = _ax_query("clickable")
    except Exception as e:
        err(str(e))

    elements = data.get("clickable", [])
    x, y, radius = int(x), int(y), int(radius)

    best_dist = float("inf")
    best_el = None

    for el in elements:
        ex = el.get("x")
        ey = el.get("y")
        ew = el.get("width", 0)
        eh = el.get("height", 0)
        if ex is None or ey is None:
            continue
        cx = int(ex + ew / 2)
        cy = int(ey + eh / 2)
        dist = ((cx - x) ** 2 + (cy - y) ** 2) ** 0.5
        if dist < best_dist:
            best_dist = dist
            best_el = el
            best_cx, best_cy = cx, cy

    if best_el and best_dist <= radius:
        ok(
            snapped=True,
            original_x=x, original_y=y,
            x=best_cx, y=best_cy,
            distance=round(best_dist),
            element=best_el.get("title") or best_el.get("role"),
            role=best_el.get("role"),
        )
    else:
        ok(
            snapped=False,
            x=x, y=y,
            nearest_dist=round(best_dist) if best_el else None,
            nearest=best_el.get("title") or best_el.get("role") if best_el else None,
        )


# ---------------------------------------------------------------------------
# VISUAL actions (screenshot + cliclick)
# ---------------------------------------------------------------------------

def screenshot():
    path = "/tmp/capy_screen.png"
    _, stderr, rc = run_cmd(["screencapture", "-x", path])
    if rc != 0:
        err(f"screencapture failed: {stderr}")
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode()
    os.unlink(path)
    ok(image_b64=data, format="png")


def click(x, y):
    _, stderr, rc = run_cmd(["cliclick", f"c:{x},{y}"])
    if rc != 0:
        err(f"click failed: {stderr}")
    ok(x=int(x), y=int(y))


def double_click(x, y):
    _, stderr, rc = run_cmd(["cliclick", f"dc:{x},{y}"])
    if rc != 0:
        err(f"double_click failed: {stderr}")
    ok(x=int(x), y=int(y))


def right_click(x, y):
    _, stderr, rc = run_cmd(["cliclick", f"rc:{x},{y}"])
    if rc != 0:
        err(f"right_click failed: {stderr}")
    ok(x=int(x), y=int(y))


def move(x, y):
    _, stderr, rc = run_cmd(["cliclick", f"m:{x},{y}"])
    if rc != 0:
        err(f"move failed: {stderr}")
    ok(x=int(x), y=int(y))


def drag(x1, y1, x2, y2):
    _, stderr, rc = run_cmd(["cliclick", f"dd:{x1},{y1}", f"dm:{x2},{y2}", f"du:{x2},{y2}"])
    if rc != 0:
        err(f"drag failed: {stderr}")
    ok(from_x=int(x1), from_y=int(y1), to_x=int(x2), to_y=int(y2))


def type_text(text):
    _, stderr, rc = run_cmd(["cliclick", f"t:{text}"])
    if rc != 0:
        escaped = text.replace('"', '\\"')
        script = f'tell application "System Events" to keystroke "{escaped}"'
        _, stderr2, rc2 = run_cmd(["osascript", "-e", script])
        if rc2 != 0:
            err(f"type failed: cliclick: {stderr} | osascript: {stderr2}")
    ok(text=text)


def key(keyname):
    key_map = {
        "return": "return", "enter": "return",
        "space": "space", "tab": "tab",
        "esc": "esc", "escape": "esc",
        "delete": "delete", "backspace": "delete",
        "fwd_delete": "fwd-delete",
        "up": "arrow-up", "down": "arrow-down",
        "left": "arrow-left", "right": "arrow-right",
        "pgup": "page-up", "pgdn": "page-down",
        "home": "home", "end": "end",
    }
    for i in range(1, 17):
        key_map[f"f{i}"] = f"f{i}"
    mapped = key_map.get(keyname.lower(), keyname.lower())
    _, stderr, rc = run_cmd(["cliclick", f"kp:{mapped}"])
    if rc != 0:
        err(f"key '{keyname}' failed: {stderr}")
    ok(key=keyname)


def hotkey(modifiers, keyname):
    mod_map = {
        "cmd": "command down", "command": "command down",
        "shift": "shift down",
        "ctrl": "control down", "control": "control down",
        "alt": "option down", "option": "option down",
    }
    mods = [m.strip() for m in modifiers.split(",")]
    mod_str = ", ".join(mod_map.get(m.lower(), m + " down") for m in mods)
    script = f'tell application "System Events" to keystroke "{keyname}" using {{{mod_str}}}'
    _, stderr, rc = run_cmd(["osascript", "-e", script])
    if rc != 0:
        err(f"hotkey failed: {stderr}")
    ok(modifiers=modifiers, key=keyname)


def scroll(x, y, direction, amount=3):
    amount = int(amount)
    delta = -amount if direction.lower() in ("down", "d") else amount
    script = f"""
tell application "System Events"
    scroll at {{{x}, {y}}} by {delta}
end tell
"""
    _, stderr, rc = run_cmd(["osascript", "-e", script])
    if rc != 0:
        err(f"scroll failed: {stderr}")
    ok(x=int(x), y=int(y), direction=direction, amount=amount)


def screen_size():
    script = 'tell application "Finder" to get bounds of window of desktop'
    stdout, stderr, rc = run_cmd(["osascript", "-e", script])
    if rc != 0:
        err(f"screen_size failed: {stderr}")
    parts = [p.strip() for p in stdout.strip().split(",")]
    ok(width=int(parts[2]), height=int(parts[3]))


def mouse_pos():
    stdout, stderr, rc = run_cmd(["cliclick", "p:."])
    if rc != 0:
        err(f"mouse_pos failed: {stderr}")
    parts = stdout.strip().split(",")
    ok(x=int(parts[0]), y=int(parts[1]))


def clipboard_get():
    stdout, stderr, rc = run_cmd(["pbpaste"])
    if rc != 0:
        err(f"clipboard_get failed: {stderr}")
    ok(text=stdout)


def clipboard_set(text):
    _, stderr, rc = run_cmd(["pbcopy"], input_bytes=text.encode())
    if rc != 0:
        err(f"clipboard_set failed: {stderr}")
    ok(text=text)


def open_target(target):
    _, stderr, rc = run_cmd(["open", target])
    if rc != 0:
        err(f"open failed: {stderr}")
    ok(target=target)


def front_app():
    try:
        data = _ax_query("frontapp")
        ok(app=data.get("app"), pid=data.get("pid"))
    except Exception:
        script = 'tell application "System Events" to get name of first application process whose frontmost is true'
        stdout, stderr, rc = run_cmd(["osascript", "-e", script])
        if rc != 0:
            err(f"front_app failed: {stderr}")
        ok(app=stdout.strip())


def launch(app):
    script = f'tell application "{app}" to activate'
    _, stderr, rc = run_cmd(["osascript", "-e", script])
    if rc != 0:
        err(f"launch failed: {stderr}")
    ok(app=app)


def run_applescript(script):
    stdout, stderr, rc = run_cmd(["osascript", "-e", script])
    if rc != 0:
        err(f"applescript failed: {stderr}")
    ok(result=stdout.strip())


# ---------------------------------------------------------------------------
# Main dispatcher
# ---------------------------------------------------------------------------

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    action = sys.argv[1].lower()
    args = sys.argv[2:]

    try:
        # --- AX TREE ---
        if action == "ax_clickable":
            ax_clickable(args[0] if args else None)
        elif action == "ax_fields":
            ax_fields(args[0] if args else None)
        elif action == "ax_tree":
            ax_tree(int(args[0]) if args else 5)
        elif action == "ax_focused":
            ax_focused()
        elif action == "ax_find":
            ax_find(args[0], args[1] if len(args) > 1 else None)
        elif action == "ax_click":
            ax_click(args[0], args[1] if len(args) > 1 else None)
        elif action == "ax_type":
            ax_type(args[0], args[1])
        elif action == "ax_snap":
            radius = int(args[2]) if len(args) > 2 else 30
            ax_snap(args[0], args[1], radius)

        # --- VISUAL ---
        elif action == "screenshot":
            screenshot()
        elif action == "click":
            click(args[0], args[1])
        elif action == "double_click":
            double_click(args[0], args[1])
        elif action == "right_click":
            right_click(args[0], args[1])
        elif action == "move":
            move(args[0], args[1])
        elif action == "drag":
            drag(args[0], args[1], args[2], args[3])
        elif action == "type":
            type_text(args[0])
        elif action == "key":
            key(args[0])
        elif action == "hotkey":
            hotkey(args[0], args[1])
        elif action == "scroll":
            amount = args[3] if len(args) > 3 else 3
            scroll(args[0], args[1], args[2], amount)
        elif action == "screen_size":
            screen_size()
        elif action == "mouse_pos":
            mouse_pos()
        elif action == "clipboard_get":
            clipboard_get()
        elif action == "clipboard_set":
            clipboard_set(args[0])
        elif action == "open":
            open_target(args[0])
        elif action == "front_app":
            front_app()
        elif action == "launch":
            launch(args[0])
        elif action == "run":
            run_applescript(args[0])
        elif action in _PLUGINS:
            _PLUGINS[action](*args)
        else:
            err(f"Unknown action: '{action}'. Run without args to see usage.")

    except IndexError:
        err(f"Not enough arguments for action: {action}")
    except Exception as e:
        err(f"Error in {action}: {str(e)}")


if __name__ == "__main__":
    main()
