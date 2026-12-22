"""WS-A16: the optional Tester in Workspace Mode -- offline.

Reuses the WS-1 fixture (a dirty synthetic Git workspace under tmp_path) with
pytest commands, and the scripted fake Pi through the real launch, guard
policy, AIDO verification, review, acceptance and apply path; the real guard
(under Node) for the Tester's write policy. No model, no socket.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.config import AgentConfigError, load_agent_config
from ai_dev_orchestrator.agent.session import accept_session, approve_session_by_authorization, run_session

from test_ws1_workspace_mode import (  # noqa: F401 - fixtures and helpers
    APPROVE, ENV, GUARD, NODE, OPS, OPS_SUB, Out, _roots, answers, env, plan, plan_reply, session_auth,
)

TESTER_TEST = "from calc import ops\n\n\ndef test_sub_from_the_tester():\n    assert ops.sub(7, 2) == 5\n"
BUDGETS = {"wall_clock_seconds": 60, "idle_timeout_seconds": 30, "max_turns": 20, "max_tool_calls": 50, "max_command_runs": 0}


def _python_with_pytest() -> str:
    """The synthetic project's interpreter. It needs pytest itself: under
    run_installed_acceptance.py this process runs on the installed AIDO
    environment, which has none, and pytest comes from another environment."""
    candidate = Path(pytest.__file__).resolve().parents[3] / "Scripts" / "python.exe"
    return str(candidate) if candidate.is_file() else sys.executable


def pytest_profile(env, tester=True, **overrides):
    base = [ "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    cfg = {
        "commands": {
            "tests": {"executable": _python_with_pytest(), "args": base + ["tests"], "timeout_seconds": 60,
                      "description": "run the whole suite"},
            "test_one": {"executable": _python_with_pytest(), "args": list(base), "timeout_seconds": 60,
                         "description": "run selected tests",
                         "parameters": {"kind": "pytest_node", "prefixes": ["tests/"], "max_args": 6, "min_args": 1,
                                        "allowed_flags": ["-x"]}},
        },
    }
    if tester:
        cfg["tester"] = {"model": "gpt-oss-20b", "context_window": 100000, "max_output_tokens": 8192,
                         "budgets": dict(BUDGETS)}
    cfg.update(overrides)
    return env.write_profile(**cfg)


def run_to_candidate(env, profile, *, tester_steps, implementer_steps):
    auth = session_auth(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests/test_ops.py"])}],
                 tester=tester_steps, implementer=implementer_steps, reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, auth, "ok")
    assert approve_session_by_authorization(run, auth, out=Out(), environ=ENV) == "approve"
    return run, run_session(run, out=Out(), environ=ENV)


def test_a_disabled_tester_makes_no_model_call_and_verification_still_runs(env):
    run, result = run_to_candidate(env, pytest_profile(env, tester=False), tester_steps=[],
                                   implementer_steps=[{"writes": {"calc/ops.py": OPS_SUB}}])
    assert result["status"] == "verified", result
    assert not [o for o in env.observations() if o["role"] == "tester"]
    assert "tester" not in result and not (run / "tester.json").exists()


def test_the_tester_writes_failing_tests_first_and_they_join_every_verification(env):
    run, result = run_to_candidate(
        env, pytest_profile(env),
        tester_steps=[{"writes": {"tests/test_tester_sub.py": TESTER_TEST}, "final_text": "Wrote a sub() test."}],
        implementer_steps=[{"writes": {"calc/ops.py": OPS_SUB}, "final_text": "Added sub()."}],
    )
    assert result["status"] == "verified", result
    tester = rd.read_json(run / "tester.json")
    assert tester["status"] == "ok" and list(tester["created"]) == ["tests/test_tester_sub.py"]
    # AIDO observed the Tester's test FAIL before the implementation existed.
    assert tester["observed_before_implementation"]["command_passed"] is False
    before = rd.read_json(run / "verification" / "t1.json")
    assert before["argv"][-1] == "tests/test_tester_sub.py" and not before["passed"]
    # The candidate's verification ran it too, and passed.
    v = rd.read_json(run / "verification" / "r1.json")
    assert v["passed"] and v["argv"][-1] == "tests/test_tester_sub.py"
    imp_prompt = [o for o in env.observations() if o["role"] == "implementer"][0]["stdin"]
    assert "Tests written by the independent Tester" in imp_prompt and "tests/test_tester_sub.py" in imp_prompt
    assert result["tester_files"] == {"tests/test_tester_sub.py": tester["created"]["tests/test_tester_sub.py"]}
    # Accepted: the Tester's test is applied with the change and runs in the real folder's check.
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    post = rd.read_json(run / rd.APPLY_FILE)["post_apply_verification"]
    assert post["passed"] and post["argv"][-1] == "tests/test_tester_sub.py"
    assert (env.repo / "tests" / "test_tester_sub.py").read_text(encoding="utf-8") == TESTER_TEST


def test_a_tester_that_changes_production_code_stops_the_run(env):
    run, result = run_to_candidate(
        env, pytest_profile(env),
        tester_steps=[{"writes": {"calc/ops.py": OPS + "# tester was here\n", "tests/test_x.py": TESTER_TEST}}],
        implementer_steps=[{"writes": {"calc/ops.py": OPS_SUB}}],
    )
    assert result["status"] == "tester_scope_violation" and not result["acceptable"]
    assert any("changed existing file calc/ops.py" in v for v in rd.read_json(run / "tester.json")["violations"])
    assert not [o for o in env.observations() if o["role"] == "implementer"]


def test_the_implementer_may_not_change_the_testers_tests(env):
    weakened = "def test_sub_from_the_tester():\n    assert True\n"
    run, result = run_to_candidate(
        env, pytest_profile(env),
        tester_steps=[{"writes": {"tests/test_tester_sub.py": TESTER_TEST}}],
        implementer_steps=[{"writes": {"calc/ops.py": OPS_SUB, "tests/test_tester_sub.py": weakened}}],
    )
    assert result["status"] == "tester_tests_modified" and not result["acceptable"]


@pytest.mark.parametrize("overrides, message", [
    ({"workspace": None}, "Workspace Mode"),
    ({"tester": {"model": "qwen3.8-27b", "context_window": 100000, "max_output_tokens": 8192, "budgets": BUDGETS}},
     "must differ"),
])
def test_tester_configuration_is_refused_outside_its_domain(env, overrides, message):
    profile = pytest_profile(env)
    import yaml

    data = yaml.safe_load(profile.read_text(encoding="utf-8"))
    for k, v in overrides.items():
        if v is None:
            data.pop(k, None)
            data["editable_paths"] = ["calc/ops.py"]
        else:
            data[k] = v
    profile.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(AgentConfigError) as err:
        load_agent_config(profile)
    assert message in str(err.value)


def test_a_tester_needs_a_pytest_verify_command(env):
    profile = env.write_profile(tester={"model": "gpt-oss-20b", "context_window": 100000, "max_output_tokens": 8192,
                                        "budgets": dict(BUDGETS)})
    with pytest.raises(AgentConfigError) as err:
        load_agent_config(profile)
    assert "pytest" in str(err.value)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_real_guard_lets_the_tester_only_create_new_test_files(env, tmp_path):
    config, _ = load_agent_config(pytest_profile(env))
    policy = ph.build_guard_policy(role="tester", workspace_root=env.repo, allowed_tools=["read", "ls", "write"],
                                   editable=[], config=config, budgets=config.tester.budgets,
                                   audit_log=tmp_path / "a.jsonl", commands=False, create_paths=config.tester_prefixes,
                                   create_protected_paths=["tests/__init__.py", "tests/test_ops.py", "tests/test_extra.py"])
    assert policy["editable_paths"] == [] and policy["create_paths"] == ["tests/"] and policy["commands"] == {}
    driver = tmp_path / "d.mjs"
    driver.write_text(
        "import { pathToFileURL } from 'node:url';\n"
        "const [g, p, c] = process.argv.slice(2);\n"
        "const { Guard } = await import(pathToFileURL(g).href);\n"
        "const guard = new Guard(JSON.parse(p));\n"
        "console.log(JSON.stringify(JSON.parse(c).map((x) => { const d = guard.decide(x.tool, x.input, 'id'); "
        "return d === undefined ? 'allow' : 'block:' + d.reason; })));\n",
        encoding="utf-8",
    )
    cases = [{"tool": "write", "input": {"path": "tests/test_new.py"}},     # 0 new test file
             {"tool": "write", "input": {"path": "tests/test_ops.py"}},     # 1 existing test: refused
             {"tool": "write", "input": {"path": "calc/ops.py"}},           # 2 production code: refused
             {"tool": "write", "input": {"path": "calc/new.py"}},           # 3 new production file: refused
             {"tool": "edit", "input": {"path": "tests/test_new.py"}},      # 4 no edit tool
             {"tool": "aido_run_command", "input": {"command_id": "tests"}}]  # 5 no commands
    proc = subprocess.run([NODE, str(driver), str(GUARD), json.dumps(policy), json.dumps(cases)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    d = json.loads(proc.stdout.strip().splitlines()[-1])
    assert d[0] == "allow"
    for i in (1, 2, 3, 4, 5):
        assert d[i].startswith("block:"), (i, d[i])
