"""P1-AGENT-1: the Pi guard extension's policy decisions, run under real Node.

The guard is plain JavaScript; a small Node driver imports it and calls
``Guard.decide`` / ``Guard.runCommand`` directly. No Pi, no model, no socket.
Skipped when Node is not installed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[1] / "src" / "ai_dev_orchestrator" / "agent" / "pi_guard.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

DRIVER = r"""
import { pathToFileURL } from "node:url";
const [guardPath, policyJson, casesJson] = process.argv.slice(2);
const { Guard, commandToolDefinition } = await import(pathToFileURL(guardPath).href);
const guard = new Guard(JSON.parse(policyJson));
const out = [];
for (const c of JSON.parse(casesJson)) {
  if (c.run) {
    const r = await guard.runCommand(c.run);
    out.push({ exitCode: r.exitCode, timedOut: r.timedOut, truncated: r.truncated, text: r.output.toString("utf8") });
  } else {
    const d = guard.decide(c.tool, c.input);
    out.push(d === undefined ? "allow" : (d.terminate ? "terminate" : "block"));
  }
}
const tool = commandToolDefinition(guard);
out.push({ toolName: tool.name, enum: tool.parameters.properties.command_id.enum });
console.log(JSON.stringify(out));
"""


def _run(tmp_path: Path, policy: dict, cases: list[dict], env_extra: dict | None = None) -> list:
    driver = tmp_path / "driver.mjs"
    driver.write_text(DRIVER, encoding="utf-8")
    import os

    env = dict(os.environ)
    env.update(env_extra or {})
    proc = subprocess.run(
        [NODE, str(driver), str(GUARD), json.dumps(policy), json.dumps(cases)],
        capture_output=True, text=True, timeout=120, env=env,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "pkg" / "b.py").write_text("y = 2\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_a.py").write_text("", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("secret\n", encoding="utf-8")
    return root


def _policy(ws: Path, tmp_path: Path, **over) -> dict:
    policy = {
        "schema": "aido-agent-guard-policy.v1",
        "role": "implementer",
        "workspace_root": str(ws),
        "allowed_tools": ["read", "ls", "grep", "find", "edit", "write", "aido_run_command"],
        "editable_paths": ["pkg/a.py", "pkg/b.py"],
        "commands": {
            "hello": {"argv": [sys.executable, "-c", "import os,sys;print('hi', sorted(k for k in os.environ if k.startswith('AIDO')));sys.exit(3)"], "timeout_seconds": 30, "max_output_bytes": 10000, "description": "say hi"},
            "big": {"argv": [sys.executable, "-c", "print('x'*5000)"], "timeout_seconds": 30, "max_output_bytes": 100, "description": "big output"},
            "slow": {"argv": [sys.executable, "-c", "import time;time.sleep(30)"], "timeout_seconds": 1, "max_output_bytes": 100, "description": "slow"},
        },
        "child_env_names": ["SYSTEMROOT", "PATH", "TEMP", "TMP"],
        "max_tool_calls": 100,
        "max_command_runs": 3,
        "audit_log_path": str(tmp_path / "audit.jsonl"),
    }
    policy.update(over)
    return policy


def test_path_policy_decisions(ws, tmp_path):
    outside = str(tmp_path / "outside.txt")
    cases = [
        {"tool": "read", "input": {"path": "pkg/a.py"}},
        {"tool": "read", "input": {"path": "tests/test_a.py"}},
        {"tool": "read", "input": {"path": "../outside.txt"}},
        {"tool": "read", "input": {"path": outside}},
        {"tool": "read", "input": {"path": "~/x"}},
        {"tool": "ls", "input": {}},
        {"tool": "grep", "input": {"pattern": "x", "path": ".."}},
        {"tool": "grep", "input": {"pattern": "x", "glob": "../**"}},
        {"tool": "edit", "input": {"path": "pkg/a.py", "edits": []}},
        {"tool": "write", "input": {"path": "pkg\\b.py", "content": ""}},
        {"tool": "write", "input": {"path": "PKG/A.PY", "content": ""}},
        {"tool": "write", "input": {"path": "tests/test_a.py", "content": ""}},
        {"tool": "write", "input": {"path": "pkg/new.py", "content": ""}},
        {"tool": "write", "input": {"path": "@pkg/a.py", "content": ""}},
        {"tool": "write", "input": {"path": str(ws / "pkg" / "a.py"), "content": ""}},
        {"tool": "edit", "input": {"path": "pkg/../pkg/a.py", "edits": []}},
        {"tool": "bash", "input": {"command": "echo hi"}},
        {"tool": "powershell", "input": {"command": "dir"}},
    ]
    out = _run(tmp_path, _policy(ws, tmp_path), cases)
    assert out[:-1] == [
        "allow", "allow", "block", "block", "block", "allow", "block", "block",
        "allow", "allow",
        # a case-variant spelling resolves to the real file on Windows and is allowed
        # only because realpath canonicalizes it to the exact editable spelling
        "allow" if sys.platform == "win32" else "block",
        "block", "block", "block", "allow", "allow", "block", "block",
    ]
    audit = [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all(r["event"] == "tool_call" for r in audit)
    assert sum(r["decision"] == "blocked" for r in audit) == out[:-1].count("block")


def test_unknown_tool_is_blocked_even_if_allowed_by_name_list(ws, tmp_path):
    out = _run(tmp_path, _policy(ws, tmp_path, allowed_tools=["read", "mystery"]), [
        {"tool": "mystery", "input": {}},
        {"tool": "write", "input": {"path": "pkg/a.py", "content": ""}},
    ])
    assert out[:-1] == ["block", "block"]


def test_reviewer_policy_cannot_write(ws, tmp_path):
    policy = _policy(ws, tmp_path, role="reviewer", allowed_tools=["read", "ls"], editable_paths=[], commands={})
    out = _run(tmp_path, policy, [
        {"tool": "read", "input": {"path": "pkg/a.py"}},
        {"tool": "edit", "input": {"path": "pkg/a.py", "edits": []}},
        {"tool": "aido_run_command", "input": {"command_id": "hello"}},
    ])
    assert out[:-1] == ["allow", "block", "block"]


def test_tool_and_command_budgets_terminate(ws, tmp_path):
    out = _run(tmp_path, _policy(ws, tmp_path, max_tool_calls=3, max_command_runs=1), [
        {"tool": "aido_run_command", "input": {"command_id": "hello"}},
        {"tool": "aido_run_command", "input": {"command_id": "hello"}},
        {"tool": "read", "input": {"path": "pkg/a.py"}},
        {"tool": "read", "input": {"path": "pkg/a.py"}},
        {"tool": "aido_run_command", "input": {"command_id": "nope"}},
    ])
    assert out[:-1] == ["allow", "terminate", "allow", "terminate", "terminate"]


def test_command_runs_fixed_argv_with_minimal_env_cap_and_timeout(ws, tmp_path):
    out = _run(
        tmp_path,
        _policy(ws, tmp_path),
        [{"run": "hello"}, {"run": "big"}, {"run": "slow"}],
        env_extra={"AIDO_LITELLM_API_KEY": "must-not-leak", "AIDO_AGENT_POLICY_FILE": "x"},
    )
    hello, big, slow, tool = out
    assert hello["exitCode"] == 3 and "hi []" in hello["text"]  # no AIDO_* name reached the child
    assert big["truncated"] is True and len(big["text"]) == 100
    assert slow["timedOut"] is True and slow["exitCode"] is None
    assert tool == {"toolName": "aido_run_command", "enum": ["hello", "big", "slow"]}


GA1_DRIVER = r"""
import { pathToFileURL } from "node:url";
const [guardPath, policyJson, casesJson] = process.argv.slice(2);
const { Guard, commandToolDefinition, GUARD_VERSION } = await import(pathToFileURL(guardPath).href);
const guard = new Guard(JSON.parse(policyJson));
const decisions = JSON.parse(casesJson).map((c) => {
  const d = guard.decide(c.tool, c.input, "id");
  return d === undefined ? "allow" : "block:" + d.reason;
});
console.log(JSON.stringify({ version: GUARD_VERSION, description: commandToolDefinition(guard).description, decisions }));
"""


def test_ga1_descriptions_state_min_args_like_aido_and_refusals_are_unchanged(ws, tmp_path):
    """GA-1 (P1-DAILY-RELIABILITY): a command that needs targets is described
    as requiring them, in AIDO's own words, while what the guard allows or
    refuses is exactly v4's (wording only)."""
    from types import SimpleNamespace

    from ai_dev_orchestrator.agent.config import CommandParameters
    from ai_dev_orchestrator.agent.session import command_descriptions

    noop = [sys.executable, "-c", "pass"]
    specs = {
        "test_one": {"kind": "pytest_node", "prefixes": ["tests/"], "max_args": 3, "min_args": 1, "allowed_flags": ["-x"]},
        "unit": {"kind": "python_module", "prefixes": ["tests."], "max_args": 2, "min_args": 2},
        "legacy": {"kind": "pytest_node", "prefixes": ["tests/"], "max_args": 3},
    }
    commands = {cid: {"argv": noop, "timeout_seconds": 5, "max_output_bytes": 100, "description": f"run {cid}", "parameters": spec}
                for cid, spec in specs.items()}
    commands["fixed"] = {"argv": noop, "timeout_seconds": 5, "max_output_bytes": 100, "description": "run fixed"}
    policy = _policy(ws, tmp_path, schema="aido-agent-guard-policy.v2", allowed_tools=["aido_run_command"],
                     create_paths=[], commands=commands, max_command_runs=20)
    cases = [
        {"tool": "aido_run_command", "input": {"command_id": "test_one"}},
        {"tool": "aido_run_command", "input": {"command_id": "test_one", "args": ["-x"]}},
        {"tool": "aido_run_command", "input": {"command_id": "test_one", "args": ["tests/test_a.py", "-x"]}},
        {"tool": "aido_run_command", "input": {"command_id": "unit"}},
        {"tool": "aido_run_command", "input": {"command_id": "unit", "args": ["tests.test_a"]}},
        {"tool": "aido_run_command", "input": {"command_id": "unit", "args": ["tests.test_a", "tests.test_b"]}},
        {"tool": "aido_run_command", "input": {"command_id": "legacy"}},
        {"tool": "aido_run_command", "input": {"command_id": "fixed"}},
    ]
    driver = tmp_path / "ga1.mjs"
    driver.write_text(GA1_DRIVER, encoding="utf-8")
    proc = subprocess.run([NODE, str(driver), str(GUARD), json.dumps(policy), json.dumps(cases)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout.strip().splitlines()[-1])
    assert got["version"] == "aido-pi-guard.v7"  # v7 (WS-A18) adds optional whole-computer read; v5/v6 decisions unchanged

    # Enforcement: exactly v4's decisions (only the refusal wording changed).
    d = got["decisions"]
    assert d[0].startswith("block:") and "needs at least 1 target argument(s); running it without one is not authorized" in d[0]
    assert "use a specific test file or test id" in d[0] and "test target" not in d[0]
    assert d[1].startswith("block:") and "needs at least 1 target argument(s), not only flags" in d[1]
    assert d[2] == "allow"
    assert d[3].startswith("block:") and "use a specific module or test id" in d[3]
    assert d[4].startswith("block:") and "needs at least 2 target argument(s)" in d[4]
    assert d[5] == "allow" and d[6] == "allow" and d[7] == "allow"

    # Description: required targets stated; identical to AIDO's own wording.
    desc = got["description"]
    aido = command_descriptions(SimpleNamespace(commands={
        cid: SimpleNamespace(description=c["description"],
                             parameters=CommandParameters(**c["parameters"]) if "parameters" in c else None)
        for cid, c in commands.items()
    }))
    for cid in ("test_one", "unit"):
        assert f"{cid}: {aido[cid]}" in desc
        assert "requires at least" in aido[cid] and "running it without one is refused" in aido[cid]
    assert "test_one: run test_one (requires at least 1 and up to 3 args: pytest node ids" in desc
    assert "unit: run unit (requires at least 2 and up to 2 args: dotted module/test ids under tests.;" in desc
    assert "legacy: run legacy (optional args: up to 3 pytest node ids" in desc and "no args = the full command" in desc
    assert "fixed: run fixed (no arguments)" in desc
    # The misleading v4 wording never appears for a command that needs targets.
    for part in desc.split("; "):
        if part.startswith(("test_one:", "unit:")):
            assert "optional" not in part and "full command" not in part

