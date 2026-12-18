"""P1-AGENT-1: supervised multi-file agent session, offline.

Synthetic Git repositories under tmp_path; a scripted fake Pi harness
(tests/agent_fake_pi.py) launched through the real production launch and
supervision path; a synthetic verification script under tmp_path. No model,
no socket, no real project.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.config import AgentConfigError, load_agent_config
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session,
    run_session,
    start_session,
    status_text,
)

HERE = Path(__file__).resolve().parent
KEY = "test-key-123456"
BASE_URL = "https://llm.example.invalid:8443/v1"
ENV = {"AIDO_LITELLM_BASE_URL": BASE_URL, "AIDO_LITELLM_API_KEY": KEY}

OPS = "def add(a, b):\n    return a + b\n"
REPORT = "from calc.ops import add\n\n\ndef total(values):\n    result = 0\n    for v in values:\n        result = add(result, v)\n    return str(result)\n"
# The task: add mul() to ops and a product() to report, used together.
OPS_DONE = OPS + "\n\ndef mul(a, b):\n    return a * b\n"
REPORT_DONE = REPORT.replace("from calc.ops import add", "from calc.ops import add, mul") + (
    "\n\ndef product(values):\n    result = 1\n    for v in values:\n        result = mul(result, v)\n    return str(result)\n"
)
REPORT_BUGGY = REPORT_DONE.replace("result = 1\n", "result = 0\n")

CHECK = """\
import sys
sys.path.insert(0, '.')
from calc import ops, report
assert ops.add(2, 3) == 5, 'add'
assert report.total([1, 2, 3]) == '6', 'total'
assert hasattr(ops, 'mul') and ops.mul(3, 4) == 12, 'mul'
assert report.product([2, 3, 4]) == '24', 'product: got %r' % (report.product([2, 3, 4]),)
print('ALL CHECKS PASSED')
"""

VALID_REVIEW = json.dumps({
    "verdict": "approve",
    "summary": "mul and product are correct and minimal.",
    "findings": [{"severity": "nit", "category": "maintainability", "line": None,
                  "message": "calc/report.py: product duplicates total's loop shape.",
                  "suggested_action": "Consider a shared fold helper later."}],
    "residual_risks": [],
    "human_notes": [],
})


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture(autouse=True)
def _lock_root(tmp_path, monkeypatch):
    # P1-AGENT-2 (F-4): operation locks live under tmp_path, never in %LOCALAPPDATA%.
    from ai_dev_orchestrator.agent import locks

    monkeypatch.setattr(locks, "LOCK_ROOT", tmp_path / "locks")


@pytest.fixture
def env(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "calc").mkdir(parents=True)
    _git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Test"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        _git(repo, "config", k, v)
    (repo / "calc" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "calc" / "ops.py").write_text(OPS, encoding="utf-8", newline="")
    (repo / "calc" / "report.py").write_text(REPORT, encoding="utf-8", newline="")
    (repo / "README.md").write_text("calc\n", encoding="utf-8")
    (repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")

    tools = tmp_path / "tools"
    tools.mkdir()
    check = tools / "check.py"
    check.write_text(CHECK, encoding="utf-8")
    fake = tools / "fake_pi" / "cli.js.py"
    fake.parent.mkdir()
    shutil.copy(HERE / "agent_fake_pi.py", fake)

    def write_config(**overrides) -> Path:
        budgets = {"wall_clock_seconds": 60, "idle_timeout_seconds": 30, "max_turns": 20, "max_tool_calls": 50, "max_command_runs": 5}
        cfg = {
            "schema": "aido-agent-session-config.v1",
            "workspace_path": str(repo),
            "runs_root": str(tmp_path / "runs"),
            "editable_paths": ["calc/ops.py", "calc/report.py"],
            "commands": {"tests": {"executable": sys.executable, "args": ["-I", "-B", str(check)], "timeout_seconds": 60, "description": "run the checks"}},
            "verification": {"command": "tests"},
            "harness": {"kind": "pi", "node_executable": sys.executable, "pi_cli_js": str(fake)},
            "provider": {"kind": "litellm", "endpoint": {"scheme": "https", "host": "llm.example.invalid", "port": 8443, "base_path": "/v1"}},
            "implementer": {"model": "minimax-m3", "context_window": 100000, "max_output_tokens": 8192, "budgets": dict(budgets)},
            "reviewer": {"model": "gpt-oss-20b", "context_window": 100000, "max_output_tokens": 8192, "thinking": "low", "supports_reasoning_effort": True, "budgets": dict(budgets)},
            "correction": {"max_rounds": 2},
        }
        for dotted, value in overrides.items():
            node = cfg
            *parents, last = dotted.split(".")
            for p in parents:
                node = node[p]
            node[last] = value
        path = tmp_path / "agent.yaml"
        path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        return path

    def scenario(**roles) -> None:
        (fake.parent / "scenario.json").write_text(json.dumps(roles), encoding="utf-8")

    def observations() -> list[dict]:
        p = fake.parent / "observations.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    task = tmp_path / "task.md"
    task.write_text("# Add multiplication\nAdd mul(a, b) to calc/ops.py and product(values) to calc/report.py using it.\n", encoding="utf-8")

    class E:
        pass

    e = E()
    e.repo, e.tmp, e.task, e.write_config, e.scenario, e.observations = repo, tmp_path, task, write_config, scenario, observations
    return e


def _answers(*values):
    # An exhausted script is the end of input (as at a closed terminal): the
    # shared prompt helper treats it as an interruption, never as a decision.
    it = iter(values)

    def ask(_prompt):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    return ask


def _approved_run(e, **overrides) -> Path:
    run = start_session(e.write_config(**overrides), e.task)
    assert approve_session(run, ask=_answers("approve", "transmit"), out=lambda s: None, environ=ENV) == "approve"
    return run


# -- config ---------------------------------------------------------------------


def test_config_refuses_same_model_for_implementer_and_reviewer(env):
    with pytest.raises(AgentConfigError, match="must differ"):
        load_agent_config(env.write_config(**{"reviewer.model": "minimax-m3"}))


def test_config_refuses_plaintext_without_ack_and_globs(env):
    with pytest.raises(AgentConfigError, match="allow_insecure_http"):
        load_agent_config(env.write_config(**{"provider.endpoint": {"scheme": "http", "host": "h.invalid", "port": 80, "base_path": "/v1"}}))
    with pytest.raises(AgentConfigError, match="exact repo-relative"):
        load_agent_config(env.write_config(editable_paths=["calc/*.py"]))
    with pytest.raises(AgentConfigError, match="verification.command"):
        load_agent_config(env.write_config(verification={"command": "nope"}))


def test_config_refuses_unknown_keys_and_relative_executables(env):
    with pytest.raises(AgentConfigError):
        load_agent_config(env.write_config(extra_field=True))
    with pytest.raises(AgentConfigError, match="absolute"):
        load_agent_config(env.write_config(**{"harness.node_executable": "node"}))


# -- start / approve ------------------------------------------------------------


def test_start_binds_head_editable_and_harness(env):
    run = start_session(env.write_config(), env.task)
    plan = rd.read_json(run / rd.PLAN_FILE)
    assert plan["workspace"]["head"] == _git(env.repo, "rev-parse", "HEAD").strip()
    assert set(plan["workspace"]["editable"]) == {"calc/ops.py", "calc/report.py"}
    assert plan["harness"]["guard_sha256"]
    assert rd.derive_stage(run) == "awaiting_session_approval"
    assert "agent-approve" in status_text(run)


def test_start_refuses_dirty_repo_and_untracked_editable(env):
    (env.repo / "calc" / "ops.py").write_text(OPS + "# dirty\n", encoding="utf-8")
    with pytest.raises(AgentSessionRefused) as info:
        start_session(env.write_config(), env.task)
    assert info.value.category == "workspace_git_state_untrusted"
    _git(env.repo, "checkout", "--", "calc/ops.py")
    with pytest.raises(AgentSessionRefused) as info:
        start_session(env.write_config(editable_paths=["calc/ops.py", "calc/new.py"]), env.task)
    assert info.value.category == "editable_not_tracked"


def test_approve_checks_endpoint_and_records_once(env):
    run = start_session(env.write_config(), env.task)
    with pytest.raises(AgentSessionRefused) as info:
        approve_session(run, ask=_answers("approve"), out=lambda s: None, environ={"AIDO_LITELLM_BASE_URL": "https://other.invalid:8443/v1"})
    assert info.value.category == "endpoint_mismatch"
    assert approve_session(run, ask=_answers("approve", "nope"), out=lambda s: None, environ=ENV) == "cancelled"
    assert not (run / rd.APPROVAL_FILE).exists()
    assert approve_session(run, ask=_answers("approve", "transmit"), out=lambda s: None, environ=ENV) == "approve"
    record = rd.read_json(run / rd.APPROVAL_FILE)
    assert record["plan_sha256"] == rd.plan_sha256(run) and record["transmission_confirmed"] is True
    assert rd.derive_stage(run) == "approved_ready_to_run"
    with pytest.raises(AgentSessionRefused):
        approve_session(run, ask=_answers("approve", "transmit"), out=lambda s: None, environ=ENV)


def test_run_requires_approval(env):
    run = start_session(env.write_config(), env.task)
    with pytest.raises(AgentSessionRefused) as info:
        run_session(run, out=lambda s: None, environ=ENV)
    assert info.value.category == "wrong_stage"


# -- run ------------------------------------------------------------------------


def test_happy_path_multi_file_review_and_acceptance(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}, "final_text": "Added mul and product."}],
        reviewer=[{"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["status"] == "verified" and result["acceptable"] is True
    assert [c["path"] for c in result["changes"]["changes"]] == ["calc/ops.py", "calc/report.py"]
    assert result["review"]["status"] == "valid" and result["review"]["verdict"] == "approve"
    assert result["correction_rounds_used"] == 0
    assert result["orchestrator_committed"] is False and result["real_repository_written"] is False
    # the real repository is untouched until acceptance
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS
    assert rd.derive_stage(run) == "awaiting_acceptance"
    head = _git(env.repo, "rev-parse", "HEAD")

    shown = []
    assert accept_session(run, ask=_answers("accept"), out=shown.append) == "accept"
    assert "COMPLETE DIFF" in "\n".join(shown) and "+def mul(a, b):" in "\n".join(shown)
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_DONE
    assert (env.repo / "calc" / "report.py").read_text(encoding="utf-8") == REPORT_DONE
    apply = rd.read_json(run / rd.APPLY_FILE)
    assert apply["post_apply_verification"]["passed"] is True
    assert sorted(apply["git_status_after_apply"]) == [" M calc/ops.py", " M calc/report.py"]
    assert _git(env.repo, "rev-parse", "HEAD") == head  # nothing committed
    assert _git(env.repo, "diff", "--cached") == ""  # nothing staged
    assert rd.derive_stage(run) == "accepted_applied_verified"


def test_harness_launch_is_isolated_and_credential_is_env_only(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}}],
        reviewer=[{"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    run_session(run, out=lambda s: None, environ=ENV)
    impl, rev = env.observations()
    for o in (impl, rev):
        assert o["key_value_matches"] is True
        assert KEY not in o["models_json"] and "$AIDO_LITELLM_API_KEY" in o["models_json"]
        assert not [n for n in o["env_names"] if n.startswith("AIDO_") and n not in ("AIDO_LITELLM_API_KEY", "AIDO_AGENT_POLICY_FILE")]
        assert "AIDO_LITELLM_BASE_URL" not in o["env_names"]
        settings = json.loads(o["settings_json"])
        assert settings["retry"]["enabled"] is False and settings["cacheWarming"] == "off"
        assert settings["defaultProjectTrust"] == "never"
        for flag in ("--no-extensions", "--no-skills", "--no-context-files", "--no-mcp", "--offline", "-na"):
            assert flag in o["argv"]
    # P1-AGENT-2 (R-2): the implementer works in the session copy; the reviewer
    # reads the fresh copy AIDO verified (baseline + candidate post-images).
    assert Path(impl["cwd"]).resolve() == (run / "workspace").resolve()
    assert Path(rev["cwd"]).resolve() == (run / "verify" / "r1").resolve()
    tools = impl["argv"][impl["argv"].index("--tools") + 1].split(",")
    assert tools == ["read", "ls", "edit", "write", "aido_run_command"]
    assert rev["argv"][rev["argv"].index("--tools") + 1] == "read,ls"
    assert impl["argv"][impl["argv"].index("--model") + 1] == "aido/minimax-m3"
    assert rev["argv"][rev["argv"].index("--model") + 1] == "aido/gpt-oss-20b"
    assert "Add mul(a, b)" in impl["stdin"]
    # no temp agent dir (it holds the endpoint) survives the run
    assert not Path(impl["argv"][impl["argv"].index("--agent-dir") + 1]).exists()


def test_correction_round_feeds_aido_observed_failure_and_continues_session(env):
    env.scenario(
        implementer=[
            {"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_BUGGY}},
            {"writes": {"calc/report.py": REPORT_DONE}, "final_text": "Fixed the product seed."},
        ],
        reviewer=[{"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["status"] == "verified" and result["correction_rounds_used"] == 1
    assert [v["passed"] for v in result["verifications"]] == [False, True]
    second = env.observations()[1]
    assert second["role"] == "implementer" and "--session" in second["argv"]
    assert "AIDO verification failed" in second["stdin"] and "product: got '0'" in second["stdin"]


def test_correction_bound_is_enforced(env):
    env.scenario(implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_BUGGY}}])
    run = _approved_run(env, **{"correction.max_rounds": 1})
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["status"] == "verification_failed" and result["acceptable"] is False
    assert len(result["implementer_rounds"]) == 2 and result["review"]["status"] == "skipped"
    assert rd.derive_stage(run) == "failed"
    assert all(o["role"] == "implementer" for o in env.observations())


def test_scope_violation_fails_closed(env):
    env.scenario(implementer=[{"writes": {"calc/ops.py": OPS_DONE, "README.md": "tampered\n"}}])
    run = _approved_run(env)
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["status"] == "scope_violation" and result["acceptable"] is False
    assert result["changes"]["scope_violations"] == [{"path": "README.md", "kind": "modified_non_editable"}]
    assert result["verifications"] == []


def test_stall_is_terminal_without_correction_or_review(env):
    env.scenario(implementer=[{"sleep": 30}])
    run = _approved_run(env, **{"implementer.budgets.idle_timeout_seconds": 2})
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["status"] == "implementer_stalled" and result["acceptable"] is False
    rnd = result["implementer_rounds"][0]
    assert rnd["killed_by_aido"] is True and "not a claim" in rnd["wait_policy"]
    assert len(env.observations()) == 1


def test_provider_error_and_unproven_guard_are_terminal(env):
    env.scenario(implementer=[{"stop": "error"}])
    run = _approved_run(env)
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["status"] == "implementer_provider_error"
    assert "<url>" in result["implementer_rounds"][0]["error_message"]
    env.scenario(implementer=[{"no_guard": True, "writes": {"calc/ops.py": OPS_DONE}}])
    for f in env.tmp.glob("tools/fake_pi/counter-*.txt"):
        f.unlink()
    run2 = _approved_run(env)
    assert run_session(run2, out=lambda s: None, environ=ENV)["status"] == "implementer_harness_failed"


def test_reviewer_unusable_output_gets_one_compact_retry_without_tools(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}}],
        reviewer=[{"final_text": "```json\n" + VALID_REVIEW + "\n```"}, {"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    result = run_session(run, out=lambda s: None, environ=ENV)
    review = result["review"]
    assert review["status"] == "valid"
    assert [a["classification"] for a in review["attempts"]] == ["unusable_output", "valid_review"]
    second = env.observations()[2]
    assert "--no-tools" in second["argv"] and "NEW, independent review attempt" in second["stdin"]


def test_reviewer_stall_means_no_review_and_stronger_acceptance(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}}],
        reviewer=[{"sleep": 30}],
    )
    run = _approved_run(env, **{"reviewer.budgets.idle_timeout_seconds": 2})
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["acceptable"] is True and result["review"]["status"] == "unavailable"
    assert len(result["review"]["attempts"]) == 1  # a stall is never retried
    assert accept_session(run, ask=_answers("accept"), out=lambda s: None) == "cancelled"
    assert accept_session(run, ask=_answers("accept-without-review", "y"), out=lambda s: None) == "accept"
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_DONE


def test_reject_leaves_repository_untouched(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}}],
        reviewer=[{"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    run_session(run, out=lambda s: None, environ=ENV)
    assert accept_session(run, ask=_answers("reject"), out=lambda s: None) == "reject"
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS
    assert rd.derive_stage(run) == "rejected"


def test_apply_refuses_if_repository_moved_after_review(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}}],
        reviewer=[{"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    run_session(run, out=lambda s: None, environ=ENV)
    (env.repo / "calc" / "ops.py").write_text(OPS + "# human edit\n", encoding="utf-8")
    assert accept_session(run, ask=_answers("accept"), out=lambda s: None) == "apply_refused"
    assert (env.repo / "calc" / "report.py").read_text(encoding="utf-8") == REPORT
    assert rd.derive_stage(run) == "apply_refused"


def test_approval_is_single_use_and_bound_to_unchanged_repo(env):
    env.scenario(implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}}], reviewer=[{"final_text": VALID_REVIEW}])
    run = _approved_run(env)
    run_session(run, out=lambda s: None, environ=ENV)
    with pytest.raises(AgentSessionRefused):
        run_session(run, out=lambda s: None, environ=ENV)
    run2 = _approved_run(env)
    (env.repo / "README.md").write_text("changed\n", encoding="utf-8")
    _git(env.repo, "commit", "-qam", "move head")
    with pytest.raises(AgentSessionRefused) as info:
        run_session(run2, out=lambda s: None, environ=ENV)
    assert info.value.category == "workspace_changed"
    assert not (run2 / rd.RUN_STARTED_FILE).exists()


def test_key_and_base_url_never_persist_in_run_directory(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}, "echo_key": True}],
        reviewer=[{"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    run_session(run, out=lambda s: None, environ=ENV)
    for path in run.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert KEY.encode() not in data, path
            assert BASE_URL.encode() not in data, path


def test_tool_budget_termination_still_verifies_changes(env):
    env.scenario(
        implementer=[{"writes": {"calc/ops.py": OPS_DONE, "calc/report.py": REPORT_DONE}, "terminate": True, "stop": "aborted"}],
        reviewer=[{"final_text": VALID_REVIEW}],
    )
    run = _approved_run(env)
    result = run_session(run, out=lambda s: None, environ=ENV)
    assert result["implementer_rounds"][0]["outcome"] == "tool_budget_exhausted"
    assert result["status"] == "verified"
