"""WS-A18: explicit whole-computer READ access in Workspace Mode -- offline.

The real guard (v7, under Node) decides reads outside the workspace; the
authorization needs a separately typed confirmation. No model, no socket.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import workspace_mode as wm
from ai_dev_orchestrator.agent.config import load_agent_config

from test_ws1_workspace_mode import GUARD, NODE, Out, _roots, answers, env  # noqa: F401

WC = {"workspace": {"exclude": [], "access": "whole_computer_read"}}


def test_the_authorization_needs_the_typed_confirmation_and_binds_the_access(env):
    profile = env.write_profile(**WC)
    config, _ = load_agent_config(profile)
    out = Out()
    assert wm.prompt_authorization(config, ask=answers("session", "yes"), out=out, profile_path=profile) is None
    assert "WHOLE-COMPUTER READ ACCESS" in out.text
    record = wm.prompt_authorization(config, ask=answers("session", "whole-computer"), out=Out(), profile_path=profile)
    assert record["whole_computer_read_acknowledged"] is True
    assert record["subject"]["access"] == "whole_computer_read"
    plain, _ = load_agent_config(env.write_profile())
    assert wm.authorization_subject(plain)["access"] == "recursive"  # a folder profile's subject is unchanged


def test_the_policy_carries_external_read_only_when_granted(env, tmp_path):
    for overrides, expected in (({}, False), (WC, True)):
        config, _ = load_agent_config(env.write_profile(**overrides))
        policy = ph.build_guard_policy(role="reviewer", workspace_root=env.repo, allowed_tools=["read", "ls"], editable=[],
                                       config=config, budgets=config.reviewer.budgets, audit_log=tmp_path / "a.jsonl",
                                       commands=False)
        assert ("external_read" in policy) is expected


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_real_guard_v7_decides_reads_outside_the_workspace(env, tmp_path):
    outside = tmp_path / "elsewhere"
    (outside / "lib").mkdir(parents=True)
    (outside / "lib" / "util.py").write_text("X = 1\n", encoding="utf-8")
    (outside / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (outside / ".ssh").mkdir()
    (outside / ".ssh" / "config").write_text("Host x\n", encoding="utf-8")
    (outside / "settings.env.example").write_text("A=\n", encoding="utf-8")
    denied = tmp_path / "aido-home-like"
    denied.mkdir()
    (denied / "authorization.json").write_text("{}", encoding="utf-8")
    config, _ = load_agent_config(env.write_profile(**WC))
    base = ph.build_guard_policy(role="implementer", workspace_root=env.repo, allowed_tools=["read", "ls", "grep", "find", "write"],
                                 editable=["calc/ops.py"], config=config, budgets=config.implementer.budgets,
                                 audit_log=tmp_path / "a.jsonl", commands=False)
    base["external_read"]["denied_prefixes"].append(str(denied))
    folder_only = {k: v for k, v in base.items() if k != "external_read"}
    driver = tmp_path / "d.mjs"
    driver.write_text(
        "import { pathToFileURL } from 'node:url';\n"
        "const [g, p, c] = process.argv.slice(2);\n"
        "const { Guard, GUARD_VERSION } = await import(pathToFileURL(g).href);\n"
        "const guard = new Guard(JSON.parse(p));\n"
        "console.log(JSON.stringify({v: GUARD_VERSION, d: JSON.parse(c).map((x) => { const d = guard.decide(x.tool, x.input, 'id'); "
        "return d === undefined ? 'allow' : 'block:' + d.reason; })}));\n",
        encoding="utf-8",
    )
    cases = [
        {"tool": "read", "input": {"path": str(outside / "lib" / "util.py")}},   # 0 allowed
        {"tool": "ls", "input": {"path": str(outside / "lib")}},                 # 1 allowed
        {"tool": "grep", "input": {"path": str(outside), "pattern": "X"}},       # 2 grep stays in the workspace
        {"tool": "read", "input": {"path": str(outside / ".env")}},              # 3 excluded name
        {"tool": "read", "input": {"path": str(outside / ".ssh" / "config")}},   # 4 excluded directory
        {"tool": "read", "input": {"path": str(denied / "authorization.json")}}, # 5 protected location
        {"tool": "read", "input": {"path": str(outside / "settings.env.example")}},  # 6 template allowed
        {"tool": "write", "input": {"path": str(outside / "lib" / "util.py")}},  # 7 never a write outside
        {"tool": "read", "input": {"path": str(outside / "missing.txt")}},      # 8 does not exist
        {"tool": "read", "input": {"path": "calc/ops.py"}},                      # 9 the workspace as before
    ]
    run = lambda pol: json.loads(subprocess.run(  # noqa: E731
        [NODE, str(driver), str(GUARD), json.dumps(pol), json.dumps(cases)], capture_output=True, text=True,
        timeout=60, check=True).stdout.strip().splitlines()[-1])
    got = run(base)
    assert got["v"] == "aido-pi-guard.v7"
    d = got["d"]
    assert d[0] == d[1] == d[6] == d[9] == "allow", d
    for i in (2, 3, 4, 5, 7, 8):
        assert d[i].startswith("block:"), (i, d[i])
    # Without the grant, everything outside is refused exactly as in v6.
    d2 = run(folder_only)["d"]
    assert d2[9] == "allow" and all(x.startswith("block:") for x in d2[:9])
