"""
capy-learning: LLM auto post-mortem generator.

Ported from siddhi/modules/learning.js generatePostMortem().
Uses Haiku (fast, cheap) for reflection generation.

Config: ~/.capy-learning/config.json  {"gateway_url": "...", "gateway_key": "..."}
"""

import json
import os
import re

CONFIG_PATH = os.path.expanduser("~/.capy-learning/config.json")
MODEL = "anthropic/claude-haiku-4.5"   # fast + cheap for reflection

# Exact prompt from siddhi generatePostMortem()
POSTMORTEM_PROMPT = """\
You are analyzing a computer-use agent's task execution to extract reusable lessons.

TASK: "{task_description}"
OUTCOME: {outcome}
ITERATIONS: {iterations}
LOOPS DETECTED: {loops_detected}
STAGNATIONS: {stagnations_detected}
DURATION: {duration_s}s

EXECUTION SUMMARY:
{execution_summary}

AGENT'S FINAL RESPONSE:
{final_text}

Analyze this execution and respond in EXACTLY this JSON format (no other text):
{{
  "task_type": "<2-4 word category, e.g. 'app_launch', 'web_search', 'file_management', 'settings_change', 'text_editing'>",
  "lessons": [
    "<lesson 1: concise, generalizable insight that applies to FUTURE similar tasks>",
    "<lesson 2: another insight (if applicable)>"
  ],
  "reflection": "<1-2 sentence summary of what happened and why>",
  "failure_points": ["<what went wrong, if anything>"],
  "effective_strategies": ["<what worked well>"]
}}

RULES:
- Lessons must be GENERALIZABLE (not task-specific). "Use Cmd+Space for Spotlight" not "Used Cmd+Space to open Safari".
- Lessons must be ACTIONABLE. "Click the center of buttons, not edges" not "The agent clicked things".
- Maximum 4 lessons. Quality over quantity.
- If task succeeded with no issues, 1-2 lessons max.
- failure_points should be empty [] if task succeeded cleanly."""


def _load_config() -> dict:
    """Load gateway config. Returns {} if not configured."""
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(gateway_url: str, gateway_key: str) -> None:
    """Write gateway credentials to config file."""
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump({"gateway_url": gateway_url, "gateway_key": gateway_key}, f, indent=2)


def _format_trajectory(task_data: dict) -> str:
    """
    Format trajectory into EXECUTION SUMMARY string.
    Matches siddhi formatTrajectoryForReflection().

    Accepts either:
    - Full trajectory: task_data["nodes"] list with action, relativeTime, flags
    - capy-cua simplified: task_data["trajectory"] list with action, output, timestamp, success
    - Minimal: task_data["actions_used"], what_worked, what_failed
    """
    nodes = task_data.get("nodes") or []
    lines = []

    if nodes:
        # Full siddhi-style nodes
        for node in nodes:
            flags = node.get("flags") or []
            flag_str = f" [{', '.join(flags)}]" if flags else ""
            action = node.get("action")
            if action is None:
                action_str = "initial_state"
            elif isinstance(action, str):
                action_str = action
            elif isinstance(action, dict):
                action_str = action.get("raw") or action.get("description") or json.dumps(action)
            else:
                action_str = str(action)
            rel_ms = node.get("relativeTime") or 0
            time_s = rel_ms / 1000 if rel_ms >= 100 else float(rel_ms)
            node_id = node.get("id") or f"step-{node.get('index', '?')}"
            lines.append(f"  {node_id} (+{time_s:.1f}s): {action_str}{flag_str}")

        checkpoints = task_data.get("checkpoints") or []
        if checkpoints:
            lines.append("\nCHECKPOINTS:")
            for cp in checkpoints:
                lines.append(f"  [{cp.get('stepNumber','?')}]: {cp.get('description','')}")

        task_plan = task_data.get("taskPlan")
        if task_plan:
            lines.append("\nTASK PLAN:")
            for step in (task_plan.get("steps") or []):
                done = "(DONE)" if step.get("done") else "(PENDING)"
                lines.append(f"  {step.get('n','?')}. {step.get('desc','')} {done}")

    else:
        # capy-cua simplified trajectory (action, output, timestamp, success)
        trajectory = task_data.get("trajectory") or []
        if trajectory:
            start_ts = trajectory[0].get("timestamp", 0) if trajectory else 0
            for i, node in enumerate(trajectory):
                ts = node.get("timestamp", 0)
                rel_s = (ts - start_ts) / 1000 if ts and start_ts and ts >= start_ts else 0.0
                action_str = node.get("action", "(unknown)")
                success = node.get("success", True)
                output = node.get("output", "")
                flag_str = "" if success else " [failure]"
                detail = f" → {str(output)[:80]}" if output else ""
                lines.append(f"  step-{i} (+{rel_s:.1f}s): {action_str}{flag_str}{detail}")
        else:
            # Minimal fallback: actions_used list
            actions = task_data.get("actions_used") or []
            if isinstance(actions, str):
                try:
                    actions = json.loads(actions)
                except Exception:
                    actions = [actions]
            for i, a in enumerate(actions):
                lines.append(f"  step-{i} (+?s): {a}")

        what_worked = task_data.get("what_worked")
        what_failed = task_data.get("what_failed")
        if what_worked:
            lines.append(f"\n  What worked: {what_worked}")
        if what_failed:
            lines.append(f"  What failed: {what_failed}")

    return "\n".join(lines) if lines else "  (no execution details provided)"


def _call_llm(prompt: str, config: dict) -> str | None:
    """
    Call AI Gateway chat completions via curl subprocess.
    (curl works where Python urllib gets 403 from the gateway — known quirk.)
    """
    import subprocess, tempfile

    url = config.get("gateway_url", "https://ai-gateway.happycapy.ai")
    key = config.get("gateway_key", "")

    if not key:
        raise RuntimeError(
            "AI Gateway key not configured. Run: capy-memory setup <gateway_url> <api_key>"
        )

    body = json.dumps({
        "model": MODEL,
        "max_tokens": 600,
        "temperature": 0.2,
        "messages": [{"role": "user", "content": prompt}],
    })

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
        tmp.write(body)
        tmp_path = tmp.name

    try:
        result = subprocess.run(
            [
                "curl", "-s",
                "-X", "POST",
                "-H", f"Authorization: Bearer {key}",
                "-H", "Content-Type: application/json",
                "-H", "Accept-Encoding: identity",
                "-d", f"@{tmp_path}",
                f"{url.rstrip('/')}/api/v1/chat/completions",
            ],
            capture_output=True, text=True, timeout=35
        )
    finally:
        os.unlink(tmp_path)

    if result.returncode != 0:
        raise RuntimeError(f"curl failed (rc={result.returncode}): {result.stderr[:200]}")

    raw = result.stdout.strip()
    if not raw:
        raise RuntimeError("Empty response from gateway")

    data = json.loads(raw)
    if "error" in data:
        raise RuntimeError(f"Gateway error: {data['error']}")

    return data["choices"][0]["message"]["content"]


def generate_postmortem(task_data: dict) -> dict:
    """
    Generate a structured reflection via LLM for a completed cua task.
    Matches siddhi generatePostMortem() exactly.

    Full trajectory fields (siddhi-style):
      taskDescription / task_description : str
      success                            : bool
      totalSteps / iterations            : int
      loopsDetected                      : int
      stagnationsDetected                : int
      duration                           : int (ms)
      nodes                              : list[dict]
      checkpoints                        : list[dict]
      taskPlan                           : dict with steps[]
      finalText                          : str

    capy-cua fields:
      task_description : str
      outcome          : str (success|failure|partial)
      trajectory       : list[dict] with action, output, timestamp, success
      actions_used     : list[str]  (fallback if no trajectory)
      what_worked      : str
      what_failed      : str
      iterations       : int
      duration_s       : float
      app              : str
      runtime          : str

    Returns reflection dict with: task_type, lessons[], reflection,
    failure_points[], effective_strategies[], outcome, app, runtime.
    """
    config = _load_config()

    # Normalize field names (support both siddhi and capy-cua formats)
    task_desc = (task_data.get("task_description")
                 or task_data.get("taskDescription")
                 or "unknown task")

    # Outcome
    success_field = task_data.get("success")
    outcome_str = task_data.get("outcome", "")
    if success_field is True:
        outcome_display = "SUCCESS"
        outcome_stored = "success"
    elif success_field is False:
        outcome_display = "FAILURE"
        outcome_stored = "failure"
    elif outcome_str.lower() == "success":
        outcome_display = "SUCCESS"
        outcome_stored = "success"
    elif outcome_str.lower() == "failure":
        outcome_display = "FAILURE"
        outcome_stored = "failure"
    elif outcome_str.lower() == "partial":
        outcome_display = "PARTIAL"
        outcome_stored = "partial"
    else:
        outcome_display = outcome_str.upper() or "UNKNOWN"
        outcome_stored = outcome_str.lower() or "unknown"

    iterations = task_data.get("iterations") or task_data.get("totalSteps") or 1
    loops_detected = task_data.get("loopsDetected") or 0
    stagnations = task_data.get("stagnationsDetected") or 0

    # Duration: siddhi uses ms, capy-cua uses seconds
    duration_ms = task_data.get("duration")
    duration_s_raw = task_data.get("duration_s", 0)
    if duration_ms is not None:
        duration_s = round(duration_ms / 1000, 1)
    else:
        duration_s = round(float(duration_s_raw or 0), 1)

    final_text = (task_data.get("finalText") or task_data.get("final_text") or "")[:500]

    execution_summary = _format_trajectory(task_data)

    prompt = POSTMORTEM_PROMPT.format(
        task_description=task_desc,
        outcome=outcome_display,
        iterations=iterations,
        loops_detected=loops_detected,
        stagnations_detected=stagnations,
        duration_s=duration_s,
        execution_summary=execution_summary,
        final_text=final_text or "(not recorded)",
    )

    content = _call_llm(prompt, config)
    if not content:
        raise RuntimeError("LLM returned empty response")

    match = re.search(r'\{[\s\S]*\}', content)
    if not match:
        raise RuntimeError(f"No JSON in LLM response: {content[:200]}")

    parsed = json.loads(match.group())

    reflection = {
        "task_description": task_desc,
        "task_type": parsed.get("task_type") or "unknown",
        "outcome": outcome_stored,
        "iterations": iterations,
        "loops_detected": loops_detected,
        "stagnations_detected": stagnations,
        "duration_s": duration_s,
        "reflection": parsed.get("reflection") or "",
        "lessons": parsed.get("lessons") or [],
        "failure_points": parsed.get("failure_points") or [],
        "effective_strategies": parsed.get("effective_strategies") or [],
        "app": task_data.get("app", "unknown"),
        "runtime": task_data.get("runtime", "unknown"),
        "confidence": 1.0,
    }

    if not reflection["lessons"]:
        raise RuntimeError("LLM did not generate any lessons")

    return reflection
