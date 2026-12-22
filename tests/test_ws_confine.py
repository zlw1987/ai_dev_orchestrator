"""WS-A17: Workspace Mode command confinement (Windows Low integrity in a
kill-on-close job) -- real Windows behaviour, offline.

These tests run real processes at Low integrity under pytest ``tmp_path``:
the launcher itself, AIDO's verification in a Workspace Mode run, and the real
guard (under Node) running the implementer's command. They prove what Windows
enforces (writes to ordinary, Medium-labelled files are refused; descendants
end with the command) and what is not (reads, and writes to Low-labelled
folders elsewhere). No model, no socket.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ai_dev_orchestrator.agent import confine as cf
from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent import workspace_mode as wm
from ai_dev_orchestrator.agent.config import load_agent_config
from ai_dev_orchestrator.agent.session import accept_session, approve_session_by_authorization, run_session

from test_ws1_workspace_mode import (  # noqa: F401 - fixtures and helpers
    APPROVE, ENV, GUARD, NODE, OPS_SUB, Out, _roots, answers, env, plan, plan_reply, session_auth,
)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows Low integrity confinement")

PROBE = """\
import os, subprocess, sys, time
results = {}
try:
    open("inside.txt", "w").write("ok\\n"); results["inside"] = "ok"
except OSError as exc:
    results["inside"] = type(exc).__name__
try:
    open(sys.argv[1], "w").write("escaped\\n"); results["outside"] = "WROTE"
except OSError as exc:
    results["outside"] = type(exc).__name__
results["read"] = open(sys.argv[2], encoding="utf-8").read().strip()
subprocess.Popen([sys.executable, "-c", "import os, time; open('child.pid', 'w').write(str(os.getpid())); time.sleep(120)"])
time.sleep(2)
print(results)
sys.exit(5)
"""


def _alive(pid: int) -> bool:
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
    k32.CloseHandle(ctypes.c_void_p(h))
    return code.value == 259  # STILL_ACTIVE


def test_the_launcher_refuses_outside_writes_allows_reads_and_ends_descendants(tmp_path):
    copy, tmp, outside = tmp_path / "copy", tmp_path / "lowtmp", tmp_path / "outside"
    for d in (copy, outside):
        d.mkdir()
    (copy / "probe.py").write_text(PROBE, encoding="utf-8")
    (outside / "readme.txt").write_text("readable\n", encoding="utf-8")
    cf.prepare(copy, tmp)
    argv = cf.wrap([sys.executable, "-B", "probe.py", str(outside / "escape.txt"), str(outside / "readme.txt")], tmp)
    done = subprocess.run(argv, cwd=copy, capture_output=True, text=True, timeout=120)
    assert done.returncode == 5, done.stderr  # the command's own exit code
    results = eval(done.stdout.strip().splitlines()[-1])  # noqa: S307 - our own probe's dict literal
    assert results == {"inside": "ok", "outside": "PermissionError", "read": "readable"}
    assert (copy / "inside.txt").is_file() and not (outside / "escape.txt").exists()
    pid = int((copy / "child.pid").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _alive(pid), "the grandchild outlived the command"


def test_low_integrity_is_not_directory_isolation(tmp_path):
    """The documented limit, shown for real: a directory OUTSIDE the copy that
    is labelled Low accepts a confined command's write."""
    copy, tmp, low_elsewhere = tmp_path / "copy", tmp_path / "lowtmp", tmp_path / "low-elsewhere"
    copy.mkdir()
    (tmp_path / "readme.txt").write_text("readable\n", encoding="utf-8")
    (copy / "probe.py").write_text(PROBE, encoding="utf-8")
    cf.prepare(copy, tmp)
    cf.label_low(low_elsewhere)
    argv = cf.wrap([sys.executable, "-B", "probe.py", str(low_elsewhere / "written.txt"), str(tmp_path / "readme.txt")], tmp)
    done = subprocess.run(argv, cwd=copy, capture_output=True, text=True, timeout=120)
    results = eval(done.stdout.strip().splitlines()[-1])  # noqa: S307 - our own probe's dict literal
    assert results["outside"] == "WROTE" and (low_elsewhere / "written.txt").is_file()
    assert "not directory isolation" in cf.CHILD_EFFECTS


def test_a_confined_workspace_run_verifies_in_low_integrity_and_cannot_write_outside(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    escape = outside / "escape.txt"
    test_escape = (
        "import unittest\n\n\nclass T(unittest.TestCase):\n"
        "    def test_cannot_write_outside(self):\n"
        f"        with self.assertRaises(PermissionError):\n"
        f"            open({str(escape)!r}, 'w').write('x')\n"
    )
    (env.repo / "tests" / "test_escape.py").write_text(test_escape, encoding="utf-8", newline="")
    profile = env.write_profile(**{"workspace": {"exclude": [], "confine_commands": "low_integrity"}})
    auth = session_auth(profile)
    assert auth["subject"]["confine_commands"] == "low_integrity"
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops", "tests.test_escape"])}],
                 implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, auth, "ok")
    o = Out()
    assert approve_session_by_authorization(run, auth, out=o, environ=ENV) == "approve"
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified", result
    rec = rd.read_json(run / "verification" / "r1.json")
    assert rec["passed"] and rec["confinement"] == "low_integrity" and "reads and network NOT confined" in rec["child_effects"]
    assert rec["argv"][1:4] == ["-I", "-m", "ai_dev_orchestrator.agent.lowil"]
    assert not escape.exists()
    # The verification in the REAL folder after acceptance is confined too,
    # without relabeling the folder (AIDO only labels its own temp directory).
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    post = rd.read_json(run / rd.APPLY_FILE)["post_apply_verification"]
    assert post["passed"] and post["confinement"] == "low_integrity"
    assert not escape.exists()
    label = subprocess.run(["icacls", str(env.repo)], capture_output=True, text=True).stdout
    assert "Low Mandatory Level" not in label  # the user's folder was never relabeled


def test_the_policy_wraps_implementer_commands_only_when_confined(env, tmp_path):
    config, _ = load_agent_config(env.write_profile(**{"workspace": {"exclude": [], "confine_commands": "low_integrity"}}))
    kw = dict(role="implementer", workspace_root=tmp_path, allowed_tools=["read", ph.COMMAND_TOOL], editable=[],
              config=config, budgets=config.implementer.budgets, audit_log=tmp_path / "a.jsonl", commands=True)
    plain = ph.build_guard_policy(**kw)
    confined = ph.build_guard_policy(**kw, confine_tmp=tmp_path / "lowtmp")
    for cid, prof in config.commands.items():
        assert plain["commands"][cid]["argv"] == [prof.executable, *prof.args]
        assert confined["commands"][cid]["argv"] == cf.wrap([prof.executable, *prof.args], tmp_path / "lowtmp")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_real_guard_runs_the_implementer_command_confined(tmp_path):
    root, tmp, outside = tmp_path / "ws", tmp_path / "lowtmp", tmp_path / "outside"
    for d in (root, outside):
        d.mkdir()
    (outside / "readme.txt").write_text("readable\n", encoding="utf-8")
    (root / "probe.py").write_text(PROBE, encoding="utf-8")
    cf.prepare(root, tmp)
    argv = cf.wrap([sys.executable, "-B", "probe.py", str(outside / "escape.txt"), str(outside / "readme.txt")], tmp)
    policy = {"schema": "aido-agent-guard-policy.v2", "role": "implementer", "workspace_root": str(root),
              "allowed_tools": ["read", "aido_run_command"], "editable_paths": [], "create_paths": [],
              "create_protected_paths": [],
              "commands": {"probe": {"argv": argv, "timeout_seconds": 60, "max_output_bytes": 10000, "description": "p"}},
              "child_env_names": ["SYSTEMROOT", "SystemRoot", "WINDIR", "PATH", "PATHEXT", "COMSPEC"],
              "max_tool_calls": 5, "max_command_runs": 5, "audit_log_path": str(tmp_path / "a.jsonl")}
    driver = tmp_path / "d.mjs"
    driver.write_text(
        "import { pathToFileURL } from 'node:url';\n"
        "const [g, p] = process.argv.slice(2);\n"
        "const { Guard } = await import(pathToFileURL(g).href);\n"
        "const guard = new Guard(JSON.parse(p));\n"
        "const r = await guard.runCommand('probe');\n"
        "console.log(JSON.stringify({code: r.exitCode, out: r.output.toString()}));\n",
        encoding="utf-8",
    )
    proc = subprocess.run([NODE, str(driver), str(GUARD), json.dumps(policy)], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout.strip().splitlines()[-1])
    assert got["code"] == 5, got
    assert "'outside': 'PermissionError'" in got["out"] and "'inside': 'ok'" in got["out"]
    assert not (outside / "escape.txt").exists()


def test_init_can_enable_confinement(env, tmp_path):
    from test_ws1_workspace_mode import _defaults

    _defaults(tmp_path)
    path = wm.ensure_profile(str(env.repo), python=sys.executable, confine=True)
    config, _ = load_agent_config(path)
    assert config.workspace.confine_commands == "low_integrity"
    note = wm.execution_note(config)
    assert "LOW INTEGRITY" in note and "NOT strict folder isolation" in note and "NOT network-confined" in note


def test_labeling_works_and_is_verified_without_inherited_full_control(tmp_path):
    """The live finding: under a folder where the user has only Modify
    rights, icacls 'succeeds' without setting the label. AIDO grants the owner
    full control of its own directory first and verifies the label."""
    d = tmp_path / "modify-only"
    d.mkdir()
    sid = cf._user_sid()
    subprocess.run(["icacls", str(d), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)M",
                    "/grant:r", "*S-1-5-18:(OI)(CI)F"], check=True, capture_output=True)
    assert not cf.is_low(d)
    cf.label_low(d)
    assert cf.is_low(d)
    (d / "later").mkdir()
    assert cf.is_low(d / "later")  # inherited by what AIDO creates there afterwards
