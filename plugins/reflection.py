"""
capy-cua Reflection Plugin
Adds reflection engine actions to cua as an optional, deletable module.

Enable:   cua reflect_toggle   (or just keep this file present)
Disable:  cua reflect_toggle   (creates ~/.capy-learning/disabled flag)
Remove:   rm ~/capy_cua/plugins/reflection.py  (core cua is unaffected)

Actions added:
  cua reflect_predict "<task>"   — pre-task: retrieve relevant memories
  cua reflect_post    '<json>'   — post-task: generate + store reflection
  cua reflect_status             — show stats and enabled state
  cua reflect_toggle             — flip enabled/disabled flag

reflect_post task_json fields:
  Required: task_description, outcome (success|failure|partial)
  Optional: trajectory (list of {action, output, timestamp, success})
            app, runtime, iterations, duration_s, what_worked, what_failed
"""

import json
import os
import subprocess

_LEARN_DIR = os.path.expanduser("~/.capy-learning")
_DISABLED_FLAG = os.path.join(_LEARN_DIR, "disabled")


def _enabled() -> bool:
    return not os.path.exists(_DISABLED_FLAG)


def _run_memory(args: list, timeout: int = 40) -> dict:
    result = subprocess.run(
        ["capy-memory"] + args,
        capture_output=True, text=True, timeout=timeout
    )
    try:
        return json.loads(result.stdout.strip())
    except Exception:
        return {"ok": False, "error": (result.stderr or result.stdout)[:300].strip()}


def _print(data: dict):
    print(json.dumps(data))


# ── Action handlers ──────────────────────────────────────────────────────────

def reflect_predict(*args):
    """Pre-task: retrieve relevant memories for context injection."""
    if not _enabled():
        _print({"ok": True, "disabled": True, "context_block": ""})
        return
    task_desc = " ".join(args) if args else ""
    if not task_desc:
        _print({"ok": False, "error": "Usage: cua reflect_predict \"<task description>\""})
        return
    _print(_run_memory(["predict", task_desc]))


def reflect_post(*args):
    """Post-task: run LLM post-mortem → 4D validate → store reflection."""
    if not _enabled():
        _print({"ok": True, "disabled": True})
        return
    task_json = args[0] if args else "{}"
    # Validate it's parseable JSON before sending
    try:
        json.loads(task_json)
    except json.JSONDecodeError as e:
        _print({"ok": False, "error": f"Invalid JSON: {e}"})
        return
    _print(_run_memory(["reflect", task_json]))


def reflect_status(*args):
    """Show reflection engine stats and enabled state."""
    result = _run_memory(["stats"], timeout=10)
    result["enabled"] = _enabled()
    result["plugin_path"] = os.path.abspath(__file__)
    _print(result)


def reflect_toggle(*args):
    """Flip enabled/disabled without touching any other files."""
    os.makedirs(_LEARN_DIR, exist_ok=True)
    if _enabled():
        open(_DISABLED_FLAG, "w").close()
        _print({"ok": True, "enabled": False,
                "message": "Reflection plugin disabled (flag: ~/.capy-learning/disabled)"})
    else:
        os.remove(_DISABLED_FLAG)
        _print({"ok": True, "enabled": True,
                "message": "Reflection plugin enabled"})


# ── Plugin registry (maps cua action name → handler) ─────────────────────────

ACTIONS = {
    "reflect_predict": reflect_predict,
    "reflect_post":    reflect_post,
    "reflect_status":  reflect_status,
    "reflect_toggle":  reflect_toggle,
}
