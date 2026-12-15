"""Agent dispatcher (groundwork). Reads one task, checks it against agents/registry.yaml, and returns a status.
Today provider = none: a valid task is queued and waits. When a provider is connected, run_agent() is the one place
to call it. Outward actions always stop at human approval.

Usage: python -m agents.dispatch task.json        (or JSON inside a GitHub issue body, between ```json fences)
"""
import json
import re
import sys
from pathlib import Path

import yaml

REG = Path(__file__).with_name("registry.yaml")


def registry() -> dict:
    return yaml.safe_load(REG.read_text())


def parse(text: str) -> dict:
    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    return json.loads(m.group(1) if m else text)


def check(task: dict, reg: dict) -> list:
    errs = []
    for k in ("schema", "task_type", "agent", "drug", "inputs", "human_approval", "created_from", "run_date"):
        if k not in task:
            errs.append(f"missing field: {k}")
    if task.get("schema") != "agent-task/1":
        errs.append("schema must be agent-task/1")
    tt = reg["task_types"].get(task.get("task_type", ""))
    if not tt:
        errs.append(f"unknown task_type: {task.get('task_type')}")
    elif tt["agent"] != task.get("agent"):
        errs.append(f"task_type {task['task_type']} belongs to agent {tt['agent']}, not {task.get('agent')}")
    agent = reg["agents"].get(task.get("agent", ""), {})
    if agent.get("outward_actions") and task.get("human_approval") is not True:
        errs.append("this agent can act outside (send, bid, ask for quotes): human_approval must be true")
    return errs


def run_agent(task: dict, reg: dict) -> str:
    """The single hook for a future provider (for example xAI Grok). Not connected: returns the queued status."""
    p = reg["provider"]
    if not p.get("connected"):
        return f"queued: the {p.get('name', 'agent')} bot is not connected yet (agents/registry.yaml provider.connected = false)"
    raise NotImplementedError(f"provider {p['name']} is named but not built; see agents/registry.yaml")


def dispatch(text: str) -> tuple:
    reg = registry()
    try:
        task = parse(text)
    except (ValueError, json.JSONDecodeError) as e:
        return False, f"rejected: the task JSON does not parse ({e})"
    errs = check(task, reg)
    if errs:
        return False, "rejected: " + "; ".join(errs)
    a = task["agent"]
    role = reg["agents"].get(a, {}).get("role") or reg["orchestrator"]["role"]
    gate = " Human approval is required before any outward action." if task["human_approval"] else ""
    return True, (f"valid task {task['task_type']} for agent {a} ({role}). Drug: {task['drug']['molecule']}, "
                  f"{task['drug']['dosage_form_group']}. Status: {run_agent(task, reg)}.{gate}")


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "-"
    ok, msg = dispatch(sys.stdin.read() if src == "-" else Path(src).read_text())
    print(msg)
    sys.exit(0 if ok else 1)
