"""WS-1 Workspace Mode -- offline.

Synthetic Git repositories under tmp_path with uncommitted changes, untracked,
ignored and credential files; the scripted fake Pi (tests/agent_fake_pi.py)
through the real launch and supervision path; the real guard extension under
real Node for the policy decisions; synthetic tests run by the real unittest
runner. No model, no socket, no real project.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from ai_dev_orchestrator.agent import locks
from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import projects as pj
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent import workspace_mode as wm
from ai_dev_orchestrator.agent.config import AgentConfigError, AgentSessionConfig, load_agent_config
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    _validate_commands,
    accept_session,
    approve_session_by_authorization,
    run_session,
)
from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused, observe_workspace

HERE = Path(__file__).resolve().parent
GUARD = HERE.parents[0] / "src" / "ai_dev_orchestrator" / "agent" / "pi_guard.js"
NODE = shutil.which("node")
KEY = "test-key-123456"
BASE_URL = "https://llm.example.invalid:8443/v1"
ENV = {"AIDO_LITELLM_BASE_URL": BASE_URL, "AIDO_LITELLM_API_KEY": KEY}

OPS = "def add(a, b):\n    return a + b\n"
OPS_SUB = OPS + "\n\ndef sub(a, b):\n    return a - b\n"
TEST_OPS = ("import unittest\n\nfrom calc import ops\n\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n        self.assertEqual(ops.add(2, 3), 5)\n")
# Imports an UNTRACKED module: passes only if untracked files reach the copy.
TEST_EXTRA = ("import unittest\n\nfrom calc import extra\n\n\nclass T(unittest.TestCase):\n"
              "    def test_extra(self):\n        self.assertEqual(extra.VALUE, 7)\n")
TEST_SUB = ("import unittest\n\nfrom calc import ops, util\n\n\nclass T(unittest.TestCase):\n"
            "    def test_sub(self):\n        self.assertEqual(ops.sub(5, 3), 2)\n"
            "    def test_util(self):\n        self.assertEqual(util.double(2), 4)\n")
APPROVE = json.dumps({"verdict": "approve", "summary": "Correct.", "findings": [], "residual_risks": [], "human_notes": []})
REQ = "Add sub(a, b) to calc/ops.py, with a unit test.\n"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def plan_reply(*, modify=(), create=(), targets=()) -> str:
    body = {
        "objective": "Do the task.",
        "acceptance_criteria": ["The requested behaviour exists and is tested."],
        "modify": [{"path": p, "reason": "needed"} for p in modify],
        "create": [{"path": p, "reason": "new tests"} for p in create],
        "verification_targets": [{"target": t, "reason": "covers it"} for t in targets],
        "commands": [],
        "approach": ["Change the module, add a test."],
        "uncertainties": [],
        "questions": [],
    }
    return f"I inspected the workspace.\n{pr.PLAN_BEGIN}\n{json.dumps(body, indent=1)}\n{pr.PLAN_END}\n"


def answers(*values):
    it = iter(values)

    def ask(_prompt):
        try:
            return next(it)
        except StopIteration:  # pragma: no cover - a test asked more than it scripted
            raise AssertionError(f"unexpected prompt: {_prompt}")

    return ask


class Out(list):
    def __call__(self, line):
        self.append(line)

    @property
    def text(self):
        return "\n".join(self)


@pytest.fixture(autouse=True)
def _roots(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, "LOCK_ROOT", tmp_path / "locks")
    monkeypatch.setattr(pj, "PROJECTS_ROOT", tmp_path / "projects")
    monkeypatch.setattr(wm, "WORKSPACES_ROOT", tmp_path / "aido-workspaces")
    monkeypatch.setattr(wm, "DEFAULTS_PATH", tmp_path / "workspace-defaults.yaml")


@pytest.fixture
def env(tmp_path: Path):
    repo = tmp_path / "repo"
    for d in ("calc", "tests"):
        (repo / d).mkdir(parents=True)
    _git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Test"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false"),
                 ("core.autocrlf", "false")):
        _git(repo, "config", k, v)
    files = {
        "calc/__init__.py": "", "calc/ops.py": OPS, "tests/__init__.py": "", "tests/test_ops.py": TEST_OPS,
        "README.md": "calc\n", "CLAUDE.md": "Keep functions small.\n", ".gitignore": "ignored_dir/\n*.log\n",
    }
    for rel, text in files.items():
        (repo / rel).write_text(text, encoding="utf-8", newline="")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    # The human's working state: an uncommitted change, untracked files, an
    # ignored directory, a credential file and a local database.
    (repo / "README.md").write_text("calc\n\nWORK IN PROGRESS by the human\n", encoding="utf-8", newline="")
    (repo / "notes").mkdir()
    (repo / "notes" / "todo.md").write_text("- remember the milk\n", encoding="utf-8", newline="")
    (repo / "calc" / "extra.py").write_text("VALUE = 7\n", encoding="utf-8", newline="")
    (repo / "tests" / "test_extra.py").write_text(TEST_EXTRA, encoding="utf-8", newline="")
    (repo / "ignored_dir").mkdir()
    (repo / "ignored_dir" / "big.txt").write_text("ignored\n", encoding="utf-8")
    (repo / ".env").write_text("API_TOKEN=should-never-be-copied\n", encoding="utf-8")
    (repo / "data.sqlite3").write_bytes(b"SQLite format 3\x00 business data")
    tools = tmp_path / "tools"
    fake = tools / "fake_pi" / "cli.js.py"
    fake.parent.mkdir(parents=True)
    shutil.copy(HERE / "agent_fake_pi.py", fake)
    budgets = {"wall_clock_seconds": 60, "idle_timeout_seconds": 30, "max_turns": 20, "max_tool_calls": 50,
               "max_command_runs": 5}

    def profile_dict(**overrides) -> dict:
        cfg = {
            "schema": "aido-agent-session-config.v3",
            "workspace_path": str(repo),
            "runs_root": str(tmp_path / "runs"),
            "editable_paths": [],
            "workspace": {"exclude": []},
            "commands": {
                "tests": {"executable": sys.executable, "args": ["-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                          "timeout_seconds": 60, "description": "run the whole suite"},
                "test_one": {"executable": sys.executable, "args": ["-B", "-m", "unittest"], "timeout_seconds": 60,
                             "description": "run selected tests",
                             "parameters": {"kind": "python_module", "prefixes": ["tests."], "max_args": 4,
                                            "min_args": 1, "allowed_flags": ["-v"]}},
            },
            "verification": {"command": "tests"},
            "harness": {"kind": "pi", "node_executable": sys.executable, "pi_cli_js": str(fake)},
            "provider": {"kind": "litellm", "endpoint": {"scheme": "https", "host": "llm.example.invalid", "port": 8443,
                                                         "base_path": "/v1"}},
            "implementer": {"model": "qwen3.8-27b", "context_window": 100000, "max_output_tokens": 8192,
                            "thinking_format": "qwen-chat-template", "budgets": dict(budgets)},
            "reviewer": {"model": "minimax-m3", "context_window": 100000, "max_output_tokens": 8192, "tools": "none",
                         "budgets": dict(budgets)},
            "planner": {"model": "minimax-m3", "context_window": 100000, "max_output_tokens": 8192,
                        "budgets": dict(budgets, max_command_runs=0)},
            "planning": {"verify_with": "test_one", "mandatory_targets": [], "protected_paths": ["CLAUDE.md"]},
            "correction": {"max_rounds": 1, "on_review": "off"},
        }
        for dotted, value in overrides.items():
            node = cfg
            *parents, last = dotted.split(".")
            for p in parents:
                node = node[p]
            node[last] = value
        return cfg

    def write_profile(**overrides) -> Path:
        path = wm.profile_path_for(str(repo))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(profile_dict(**overrides)), encoding="utf-8")
        return path

    def scenario(**roles) -> None:
        (fake.parent / "scenario.json").write_text(json.dumps(roles), encoding="utf-8")
        for f in [*fake.parent.glob("counter-*.txt"), fake.parent / "observations.jsonl"]:
            if f.exists():
                f.unlink()

    def observations() -> list[dict]:
        p = fake.parent / "observations.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    class E:
        pass

    e = E()
    e.repo, e.tmp = repo, tmp_path
    e.profile_dict, e.write_profile, e.scenario, e.observations = profile_dict, write_profile, scenario, observations
    return e


def session_auth(profile: Path) -> dict:
    config, _ = load_agent_config(profile)
    record = wm.prompt_authorization(config, ask=answers("session"), out=Out(), profile_path=profile)
    assert record is not None and record["scope"] == "session"
    return record


def plan(profile: Path, auth: dict, *typed, out=None):
    out = out if out is not None else Out()
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers(*typed), out=out, environ=ENV,
                       workspace_authorization=auth)
    return run, out


def status(repo: Path) -> set[str]:
    return set(_git(repo, "status", "--porcelain", "--untracked-files=all").splitlines())


# -- configuration ------------------------------------------------------------------------------


def test_workspace_block_needs_v3_and_replaces_editable_and_create(env):
    AgentSessionConfig.model_validate(env.profile_dict())
    with pytest.raises(ValueError, match="replaces editable_paths"):
        AgentSessionConfig.model_validate(env.profile_dict(editable_paths=["calc/"]))
    with pytest.raises(ValueError, match="replaces editable_paths"):
        AgentSessionConfig.model_validate(env.profile_dict(create={"paths": ["calc/"]}))
    with pytest.raises(ValueError, match="workspace.exclude"):
        AgentSessionConfig.model_validate(env.profile_dict(workspace={"exclude": ["../outside"]}))
    config = AgentSessionConfig.model_validate(env.profile_dict())
    assert config.create_paths == [""] and config.create_limits == (40, 1024 * 1024)


@pytest.mark.parametrize("rel, excluded", [
    (".env", True), ("config/.env.local", True), (".env.example", False), ("keys/server.pem", True),
    ("home/.ssh/config", True), ("id_ed25519", True), ("db.sqlite3", True), ("data/app.db", True),
    ("node_modules/x/index.js", True), (".venv/Lib/site.py", True), ("src/.git/config", True),
    ("credentials.json", True), ("src/credentials_helper.py", False), ("docs/secret_sauce.md", False),
    ("src/app.py", False), ("tests/test_keys.py", False),
])
def test_built_in_exclusions(rel, excluded):
    assert (wm.excluded_reason(rel) is not None) == excluded


def test_profile_exclude_patterns():
    pats = ["docs/VENDOR_*", "data/", "*.csv"]
    assert wm.excluded_reason("docs/VENDOR_REPORT.md", pats)
    assert wm.excluded_reason("data/x/y.json", pats)
    assert wm.excluded_reason("reports/q1.csv", pats)
    assert bool(wm.excluded_reason("docs/vendor_report.md", pats)) == (os.name == "nt")  # Windows names fold case
    assert wm.excluded_reason("docs/PLAN.md", pats) is None


# -- the snapshot -------------------------------------------------------------------------------


def test_snapshot_is_the_working_tree_as_it_is(env):
    config, _ = load_agent_config(env.write_profile())
    before = status(env.repo)
    obs = observe_workspace(config)
    files = set(obs.tracked)
    assert {"README.md", "calc/ops.py", "notes/todo.md", "calc/extra.py", "tests/test_extra.py"} <= files
    assert not files & {".env", "data.sqlite3", "ignored_dir/big.txt"}
    assert obs.mode == "workspace" and "README.md" in obs.modified and "notes/todo.md" in obs.untracked
    reasons = dict(obs.excluded)
    assert ".env" in reasons and "data.sqlite3" in reasons
    assert "ignored_dir/big.txt" not in files and "ignored_dir/big.txt" not in reasons  # Git ignores it: never seen
    assert status(env.repo) == before  # observing writes nothing


def test_dirty_tree_is_accepted_but_a_controlled_profile_still_refuses_it(env):
    config, _ = load_agent_config(env.write_profile())
    observe_workspace(config)
    controlled = env.profile_dict(editable_paths=["calc/"], create={"paths": ["tests/"]})
    controlled.pop("workspace")
    with pytest.raises(AgentWorkspaceRefused) as err:
        observe_workspace(AgentSessionConfig.model_validate(controlled))
    assert err.value.category == "workspace_git_state_untrusted"


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_junction_and_its_content_are_never_snapshotted(env, tmp_path):
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside the workspace\n", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(env.repo / "linked"))
    config, _ = load_agent_config(env.write_profile())
    obs = observe_workspace(config)
    assert not any(p.startswith("linked") for p in obs.tracked)
    assert any(p.startswith("linked") for p, _why in obs.excluded)


def test_profile_exclusions_and_size_limits(env):
    config, _ = load_agent_config(env.write_profile(workspace={"exclude": ["notes/"]}))
    obs = observe_workspace(config)
    assert "notes/todo.md" not in obs.tracked
    config, _ = load_agent_config(env.write_profile(workspace={"exclude": [], "max_files": 3}))
    with pytest.raises(AgentWorkspaceRefused) as err:
        observe_workspace(config)
    assert err.value.category == "workspace_too_large"


# -- end to end ---------------------------------------------------------------------------------


def test_end_to_end_dirty_workspace_unplanned_files_kept_changes(env):
    profile = env.write_profile()
    auth = session_auth(profile)
    env.scenario(
        planner=[{"final_text": plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py"],
                                            targets=["tests.test_sub", "tests.test_extra"])}],
        # The implementer also changes a file the plan did not name and creates
        # an unplanned module: no scope prompt, no approval needed.
        implementer=[{"writes": {"calc/ops.py": OPS_SUB, "tests/test_sub.py": TEST_SUB,
                                 "calc/util.py": "def double(x):\n    return 2 * x\n",
                                 "calc/__init__.py": "# calc package\n"},
                      "blocked_writes": [".env", ".git/hooks/pre-commit"]}],
        reviewer=[{"final_text": APPROVE}],
    )
    run, out = plan(profile, auth, "ok")
    config, _ = load_agent_config(run / rd.CONFIG_FILE)
    assert config.workspace is not None and config.editable_paths == [] and config.create_paths == [""]
    planned = rd.read_json(run / rd.PLAN_FILE)
    assert planned["workspace"]["mode"] == "workspace" and planned["workspace"]["snapshot"]["untracked"] >= 3
    assert "CLAUDE.md" not in planned["authority"]["editable_paths"]
    authority = rd.read_json(Path(rd.read_json(run / pl.RUN_PLANNING_REF)["planning_dir"]) / pl.AUTHORITY_FILE)
    assert authority["kind"] == "workspace_authorization"

    o = Out()
    assert approve_session_by_authorization(run, auth, out=o, environ=ENV) == "approve"
    approval = rd.read_json(run / rd.APPROVAL_FILE)
    assert approval["source"] == "workspace_authorization" and approval["workspace_authorization"]["scope"] == "session"
    assert "WORKSPACE MODE" in o.text

    result = run_session(run, out=Out(), environ=ENV, ask=None)  # no human needed during the run
    assert result["status"] == "verified", result
    assert sorted(c["path"] for c in result["changes"]["changes"]) == [
        "calc/__init__.py", "calc/ops.py", "calc/util.py", "tests/test_sub.py"]
    assert "scope_expansions" not in result
    assert {u["path"] for u in result.get("unanswered_scope_requests", [])} == {".env", ".git/hooks/pre-commit"}
    assert all(not u["grantable"] for u in result["unanswered_scope_requests"])
    # The untracked module reached the verification copy (tests.test_extra passed there).
    v = rd.read_json(run / "verification" / "r1.json")
    assert v["passed"] and v["argv"][-2:] == ["tests.test_sub", "tests.test_extra"]
    # The models never got the excluded files: not in any copy AIDO made.
    for copy in (run / "baseline", run / "workspace", run / "verify" / "r1"):
        assert not (copy / ".env").exists() and not (copy / "data.sqlite3").exists() and not (copy / "ignored_dir").exists()
    policy = rd.read_json(run / "rounds" / "r1-implementer" / "guard-policy.json")
    assert policy["create_paths"] == [""] and ".git" in policy["create_excluded_dir_names"]
    assert "ignored_dir/" in policy["create_excluded_dir_prefixes"]

    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    assert rd.derive_stage(run) == "accepted_applied_verified"
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_SUB
    assert (env.repo / "calc" / "util.py").is_file()
    # The human's own uncommitted and untracked work is untouched.
    assert "WORK IN PROGRESS" in (env.repo / "README.md").read_text(encoding="utf-8")
    assert (env.repo / "notes" / "todo.md").read_text(encoding="utf-8") == "- remember the milk\n"
    assert (env.repo / ".env").read_text(encoding="utf-8").startswith("API_TOKEN")
    assert not (env.repo / ".git" / "hooks" / "pre-commit").exists()
    st = status(env.repo)
    assert " M README.md" in st and " M calc/ops.py" in st and "?? calc/util.py" in st
    assert _git(env.repo, "rev-list", "--count", "HEAD").strip() == "1"  # nothing committed


def _verified_run(env, writes, profile=None):
    profile = profile or env.write_profile()
    auth = session_auth(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"])}],
                 implementer=[{"writes": writes}], reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, auth, "ok")
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    return run, run_session(run, out=Out(), environ=ENV)


def test_a_file_the_human_changed_meanwhile_is_never_overwritten(env):
    run, result = _verified_run(env, {"calc/ops.py": OPS_SUB})
    assert result["status"] == "verified"
    (env.repo / "calc" / "ops.py").write_text(OPS + "# the human's edit\n", encoding="utf-8", newline="")
    assert accept_session(run, ask=answers("accept"), out=Out()) == "apply_refused"
    assert "the human's edit" in (env.repo / "calc" / "ops.py").read_text(encoding="utf-8")


def test_other_concurrent_edits_are_kept_and_reported_not_failed(env):
    run, result = _verified_run(env, {"calc/ops.py": OPS_SUB})
    (env.repo / "notes" / "todo.md").write_text("- edited while the agent worked\n", encoding="utf-8", newline="")
    out = Out()
    assert accept_session(run, ask=answers("accept"), out=out) == "accept"
    assert rd.derive_stage(run) == "accepted_applied_verified"
    post = rd.read_json(run / rd.APPLY_FILE)["post_apply_verification"]
    assert post["workspace_files_changed_by_you_since_snapshot"] == ["notes/todo.md"]
    assert post["workspace_files_changed_during_verification"] == []
    assert "your own edits" in out.text
    assert (env.repo / "notes" / "todo.md").read_text(encoding="utf-8") == "- edited while the agent worked\n"


def test_a_creation_inside_an_ignored_directory_fails_closed(env):
    _run, result = _verified_run(env, {"calc/ops.py": OPS_SUB, "ignored_dir/evil.py": "x = 1\n"})
    assert result["status"] == "scope_violation"
    assert {"path": "ignored_dir/evil.py", "kind": "created_in_unsnapshotted_dir"} in result["changes"]["scope_violations"]
    assert not (env.repo / "ignored_dir" / "evil.py").exists()


@pytest.mark.parametrize("path, kind", [(".git/hooks/pre-commit", "created_in_git_metadata"),
                                        ("config/.env", "created_excluded_name"),
                                        ("certs/server.pem", "created_excluded_name")])
def test_forbidden_creations_fail_closed(env, path, kind):
    _run, result = _verified_run(env, {"calc/ops.py": OPS_SUB, path: "x\n"})
    assert result["status"] == "scope_violation"
    assert {"path": path, "kind": kind} in result["changes"]["scope_violations"]


def test_protected_file_change_fails_closed(env):
    _run, result = _verified_run(env, {"calc/ops.py": OPS_SUB, "CLAUDE.md": "rewritten\n"})
    assert result["status"] == "scope_violation"


# -- authorization ------------------------------------------------------------------------------


def test_no_authorization_no_planning(env):
    profile = env.write_profile()
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    with pytest.raises(pl.PlanningRefused) as err:
        pl.plan_task(profile, REQ.encode(), ask=answers(), out=Out(), environ=ENV)
    assert err.value.category == "workspace_authorization_missing"
    assert env.observations() == []
    config, _ = load_agent_config(profile)
    assert wm.prompt_authorization(config, ask=answers("cancel"), out=Out(), profile_path=profile) is None
    assert not wm.authorization_path(profile).exists()


def test_persistent_authorization_grant_reuse_stale_expire_revoke(env):
    profile = env.write_profile()
    config, _ = load_agent_config(profile)
    rec = wm.prompt_authorization(config, ask=answers("persistent"), out=Out(), profile_path=profile)
    assert rec["scope"] == "persistent" and wm.authorization_path(profile).is_file()
    got, why = wm.check_authorization(profile, config)
    assert why == "valid" and got["_sha256"]
    # Any change of endpoint, models, exclusions or protections makes it stale.
    for override in ({"provider.endpoint.host": "other.example.invalid"}, {"workspace": {"exclude": ["x/"]}},
                     {"planning.protected_paths": []}, {"reviewer.model": "gpt-oss-20b"}):
        changed = AgentSessionConfig.model_validate(env.profile_dict(**override))
        assert wm.check_authorization(profile, changed)[0] is None
    later = rd.utc_now() + timedelta(days=91)
    assert "expired" in wm.check_authorization(profile, config, now=later)[1]
    assert wm.revoke_authorization(profile) is not None
    assert wm.check_authorization(profile, config)[0] is None


def test_plaintext_endpoint_needs_its_own_yes(env):
    profile = env.write_profile(**{"provider.endpoint.scheme": "http", "provider.allow_insecure_http": True})
    config, _ = load_agent_config(profile)
    out = Out()
    assert wm.prompt_authorization(config, ask=answers("session", "n"), out=out, profile_path=profile) is None
    assert "NOT TLS-ENCRYPTED" in out.text
    rec = wm.prompt_authorization(config, ask=answers("session", "y"), out=Out(), profile_path=profile)
    assert rec["plaintext_acknowledged"] is True


def test_revoked_persistent_authorization_stops_the_run_before_any_transmission(env):
    profile = env.write_profile()
    config, _ = load_agent_config(profile)
    auth = wm.prompt_authorization(config, ask=answers("persistent"), out=Out(), profile_path=profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"])}],
                 implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, auth, "ok")
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    wm.revoke_authorization(profile)
    with pytest.raises(AgentSessionRefused) as err:
        run_session(run, out=Out(), environ=ENV)
    assert err.value.category == "workspace_authorization_missing"
    assert [o["role"] for o in env.observations()] == ["planner"]  # implementer never launched


def test_recovery_continues_an_interrupted_workspace_session(env):
    profile = env.write_profile()
    config, _ = load_agent_config(profile)
    auth = wm.prompt_authorization(config, ask=answers("persistent"), out=Out(), profile_path=profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"])}],
                 implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, auth, "ok")
    assert rd.derive_stage(run) == "awaiting_session_approval"
    # Later (a new terminal): the persistent authorization approves the same run.
    again, why = wm.check_authorization(profile, config)
    approve_session_by_authorization(run, again, out=Out(), environ=ENV)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified"
    planner_runs = [o for o in env.observations() if o["role"] == "planner"]
    assert len(planner_runs) == 1  # planning was not repeated
    assert accept_session(run, ask=answers("cancel"), out=Out()) == "cancelled"
    assert accept_session(run, ask=answers("reject"), out=Out()) == "reject"
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS


# -- commands, discovery, profile ---------------------------------------------------------------


def test_project_interpreter_in_an_excluded_venv_is_allowed_elsewhere_refused(env):
    venv_py = env.repo / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"MZ")
    cfg = env.profile_dict()
    cfg["commands"]["tests"]["executable"] = str(venv_py)
    _validate_commands(AgentSessionConfig.model_validate(cfg))
    inside = env.repo / "tools" / "python.exe"
    inside.parent.mkdir()
    inside.write_bytes(b"MZ")
    cfg["commands"]["tests"]["executable"] = str(inside)
    with pytest.raises(AgentSessionRefused) as err:
        _validate_commands(AgentSessionConfig.model_validate(cfg))
    assert err.value.category == "command_executable_inside_workspace"
    controlled = env.profile_dict(editable_paths=["calc/"])
    controlled.pop("workspace")
    controlled["commands"]["tests"]["executable"] = str(venv_py)
    with pytest.raises(AgentSessionRefused):
        _validate_commands(AgentSessionConfig.model_validate(controlled))


def _defaults(tmp_path):
    node = tmp_path / "node.exe"
    cli = tmp_path / "cli.js"
    node.write_bytes(b"")
    cli.write_bytes(b"")
    return wm.write_defaults(endpoint={"scheme": "https", "host": "llm.example.invalid", "port": 8443, "base_path": "/v1"},
                             planner="minimax-m3", implementer="qwen3.8-27b", reviewer="minimax-m3",
                             harness={"node_executable": str(node), "pi_cli_js": str(cli)})


def test_profile_is_discovered_without_onboarding_and_never_rewritten(env, tmp_path):
    with pytest.raises(wm.WorkspaceModeError) as err:
        wm.ensure_profile(str(env.repo))
    assert err.value.category == "workspace_defaults_missing"
    _defaults(tmp_path)
    with pytest.raises(wm.WorkspaceModeError) as err:
        wm.ensure_profile(str(env.repo))
    assert err.value.category == "python_not_found"
    venv_py = env.repo / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"MZ")
    (env.repo / ".venv" / "Lib" / "site-packages" / "pytest").mkdir(parents=True)
    out = Out()
    path = wm.ensure_profile(str(env.repo), out=out)
    config, raw = load_agent_config(path)
    assert config.workspace is not None and config.workspace_path == str(env.repo)
    assert config.commands["tests"].executable == str(venv_py) and "pytest" in config.commands["tests"].args
    assert config.commands["test_one"].parameters.prefixes == ["tests/"]
    assert config.planning.protected_paths == ["CLAUDE.md"]
    assert (config.planner.model, config.implementer.model, config.reviewer.model) == ("minimax-m3", "qwen3.8-27b", "minimax-m3")
    assert not Path(config.runs_root).resolve().is_relative_to(env.repo.resolve())
    assert "Workspace profile created" in out.text
    path.write_bytes(raw + b"# the human's own note\n")
    assert wm.ensure_profile(str(env.repo)) == path and path.read_bytes().endswith(b"note\n")
    ok, lines = pj.check_project(path, ENV)
    text = "\n".join(lines)
    assert "Workspace Mode" in text and "no persistent workspace authorization" in text


# -- the real guard (v6) under Node ---------------------------------------------------------------


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_real_guard_v6_workspace_decisions(tmp_path):
    root = tmp_path / "ws"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "src" / "blob.bin").write_bytes(b"\x00\x01")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s\n", encoding="utf-8")
    links = []
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(root / "src" / "jn"))
        links = ["src/jn/secret.txt"]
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
    spec = {"kind": "pytest_node", "prefixes": ["tests/", "src/"], "max_args": 3, "min_args": 1, "allowed_flags": ["-x"]}
    policy = {"schema": "aido-agent-guard-policy.v2", "role": "implementer", "workspace_root": str(root),
              "allowed_tools": ["read", "ls", "grep", "find", "edit", "write", "aido_run_command"],
              "editable_paths": ["src/a.py"], "create_paths": [""], "create_protected_paths": ["src/blob.bin"],
              "create_excluded_dir_names": [".git", ".venv", "node_modules"], "create_excluded_name_globs": [".env", "*.pem"],
              "create_allowed_template_suffixes": [".example"], "create_excluded_dir_prefixes": ["build/"],
              "commands": {"test_one": {"argv": [sys.executable, "-c", "pass"], "timeout_seconds": 5, "max_output_bytes": 100,
                                        "description": "t", "parameters": spec}},
              "max_tool_calls": 50, "max_command_runs": 9, "audit_log_path": str(tmp_path / "a.jsonl")}
    cases = [
        {"tool": "write", "input": {"path": "src/a.py"}},                     # 0 editable
        {"tool": "write", "input": {"path": "newpkg/mod.py"}},                # 1 new file anywhere
        {"tool": "write", "input": {"path": "top.py"}},                       # 2 new file at the root
        {"tool": "write", "input": {"path": ".env"}},                         # 3 credential name
        {"tool": "write", "input": {"path": ".env.example"}},                 # 4 template allowed
        {"tool": "write", "input": {"path": ".git/hooks/pre-commit"}},        # 5 git metadata
        {"tool": "write", "input": {"path": "build/out.txt"}},                # 6 unsnapshotted dir
        {"tool": "write", "input": {"path": "src/blob.bin"}},                 # 7 existing non-editable
        {"tool": "write", "input": {"path": "../escape.py"}},                 # 8 traversal
        {"tool": "read", "input": {"path": str(outside / "secret.txt")}},     # 9 absolute outside
        {"tool": "read", "input": {"path": "src/../../outside/secret.txt"}},  # 10 traversal read
        {"tool": "aido_run_command", "input": {"command_id": "test_one", "args": ["../outside/x.py"]}},  # 11
        {"tool": "aido_run_command", "input": {"command_id": "test_one", "args": [str(outside / "x.py")]}},  # 12
        {"tool": "bash", "input": {"command": "type ..\\outside\\secret.txt"}},  # 13 no shell
        {"tool": "write", "input": {"path": "keys/server.PEM"}},              # 14 case-insensitive name
    ]
    cases += [{"tool": "read", "input": {"path": p}} for p in links] + [{"tool": "write", "input": {"path": "src/jn/new.py"}} for _ in links]
    proc = subprocess.run([NODE, str(driver), str(GUARD), json.dumps(policy), json.dumps(cases)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout.strip().splitlines()[-1])
    assert got["v"] == "aido-pi-guard.v7"
    d = got["d"]
    assert d[0] == d[1] == d[2] == d[4] == "allow"
    for i in (3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14):
        assert d[i].startswith("block:"), (i, d[i])
    assert "excluded name" in d[3] and "excluded name" in d[5]
    for extra in d[15:]:
        assert extra.startswith("block:") and "outside" in extra


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_v5_style_policies_decide_as_before(tmp_path):
    root = tmp_path / "ws"
    (root / "calc").mkdir(parents=True)
    driver = tmp_path / "d.mjs"
    driver.write_text(
        "import { pathToFileURL } from 'node:url';\n"
        "const [g, p, c] = process.argv.slice(2);\n"
        "const { Guard } = await import(pathToFileURL(g).href);\n"
        "const guard = new Guard(JSON.parse(p));\n"
        "console.log(JSON.stringify(JSON.parse(c).map((x) => { const d = guard.decide(x.tool, x.input, 'id'); "
        "return d === undefined ? 'allow' : 'block'; })));\n",
        encoding="utf-8",
    )
    policy = {"schema": "aido-agent-guard-policy.v2", "role": "implementer", "workspace_root": str(root),
              "allowed_tools": ["write"], "editable_paths": [], "create_paths": ["calc/"], "commands": {},
              "max_tool_calls": 20, "max_command_runs": 0, "audit_log_path": str(tmp_path / "a.jsonl")}
    cases = [{"tool": "write", "input": {"path": p}} for p in ("calc/new.py", "top.py", "calc/.env", "other/x.py")]
    proc = subprocess.run([NODE, str(driver), str(GUARD), json.dumps(policy), json.dumps(cases)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    # Without the v6 fields: calc/.env is creatable exactly as in v5.
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == ["allow", "block", "allow", "block"]


# -- bounded correction and the CLI ------------------------------------------------------------


def test_bounded_correction_in_workspace_mode(env):
    profile = env.write_profile()
    auth = session_auth(profile)
    broken = OPS + "\n\ndef sub(a, b):\n    return a + b\n"
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], create=["tests/test_sub2.py"],
                                                     targets=["tests.test_sub2"])}],
                 implementer=[{"writes": {"calc/ops.py": broken, "tests/test_sub2.py": TEST_SUB.replace(
                     "from calc import ops, util", "from calc import ops").replace(
                     "    def test_util(self):\n        self.assertEqual(util.double(2), 4)\n", "")}},
                              {"writes": {"calc/ops.py": OPS_SUB}}],
                 reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, auth, "ok")
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified" and result["correction_rounds_used"] == 1
    assert [v["passed"] for v in result["verifications"]] == [False, True]


def test_cli_agent_do_workspace_end_to_end(env, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from ai_dev_orchestrator.agent import commands as cm
    from ai_dev_orchestrator.cli import app

    profile = env.write_profile()
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"])}],
                 implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    monkeypatch.setattr(cm, "_require_terminal", lambda: None)
    typed = iter(["1", "ok", "1"])  # authorize for this task, plan ok, accept
    monkeypatch.setattr("builtins.input", lambda _p="": next(typed))
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    res = CliRunner().invoke(app, ["agent-do", "--workspace", str(env.repo), "--task", REQ,
                                   "--transmit-approved-source", "--real-agent"])
    assert res.exit_code == 0, res.output
    assert "WORKSPACE AUTHORIZATION" in res.output and "stage: accepted_applied_verified" in res.output
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_SUB
    assert "WORK IN PROGRESS" in (env.repo / "README.md").read_text(encoding="utf-8")
    assert not wm.authorization_path(profile).exists()  # session-only: nothing persistent recorded
    # Usage errors.
    res = CliRunner().invoke(app, ["agent-do", "--workspace", str(env.repo), "--project", "x",
                                   "--transmit-approved-source", "--real-agent"])
    assert res.exit_code == 1 and "--workspace takes no --project" in res.output


def test_cli_agent_workspace_setup_check_authorize_revoke(env, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from ai_dev_orchestrator.agent import commands as cm
    from ai_dev_orchestrator.cli import app

    runner = CliRunner()
    src = tmp_path / "projects" / "src.yaml"
    src.parent.mkdir(parents=True, exist_ok=True)
    legacy = env.profile_dict(editable_paths=["calc/"])
    legacy.pop("workspace")
    src.write_text(yaml.safe_dump(legacy), encoding="utf-8")
    res = runner.invoke(app, ["agent-workspace", "--setup", "--from-project", "src"])
    assert res.exit_code == 0, res.output
    assert "llm.example.invalid:8443/v1" in res.output and wm.DEFAULTS_PATH.is_file()
    res = runner.invoke(app, ["agent-workspace", "--setup", "--from-project", "src"])
    assert res.exit_code == 1 and "already exists" in res.output
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    profile = env.write_profile()
    res = runner.invoke(app, ["agent-workspace", "--workspace", str(env.repo), "--check"])
    assert res.exit_code == 0, res.output
    assert "READY" in res.output and "Workspace Mode" in res.output
    monkeypatch.setattr(cm, "_require_terminal", lambda: None)
    typed = iter(["1"])  # persistent (the only authorize choice besides cancel)
    monkeypatch.setattr("builtins.input", lambda _p="": next(typed))
    res = runner.invoke(app, ["agent-workspace", "--workspace", str(env.repo), "--authorize"])
    assert res.exit_code == 0, res.output
    assert wm.authorization_path(profile).is_file()
    res = runner.invoke(app, ["agent-workspace", "--workspace", str(env.repo), "--revoke"])
    assert res.exit_code == 0 and "Revoked" in res.output and not wm.authorization_path(profile).exists()
    res = runner.invoke(app, ["agent-workspace", "--workspace", str(env.repo)])
    assert res.exit_code == 1


def test_workspace_plan_must_name_a_verification_target(env):
    profile = env.write_profile()
    auth = session_auth(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])},
                          {"final_text": plan_reply(modify=["calc/ops.py"])}])
    out = Out()
    run = pl.plan_task(profile, REQ.encode(), ask=answers("stop"), out=out, environ=ENV, workspace_authorization=auth)
    assert run is None
    assert "name at least one verification target" in out.text


def test_discovery_uses_the_git_visible_snapshot(env, tmp_path):
    _defaults(tmp_path)
    venv_py = env.repo / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"MZ")
    # An ignored copy of the tests elsewhere must not become a test location.
    (env.repo / "ignored_dir" / "tests").mkdir(parents=True)
    (env.repo / "ignored_dir" / "tests" / "test_dup.py").write_text("", encoding="utf-8")
    path = wm.ensure_profile(str(env.repo))
    config, _ = load_agent_config(path)
    assert config.commands["test_one"].parameters.prefixes == ["tests."]  # unittest: no pytest in the venv
    assert "unittest" in config.commands["tests"].args


def test_project_venv_inside_the_workspace_runs_every_verification(env):
    import venv

    venv.create(env.repo / ".venv", with_pip=False)
    py = env.repo / ".venv" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    cfg = env.profile_dict()
    for c in cfg["commands"].values():
        c["executable"] = str(py)
    path = wm.profile_path_for(str(env.repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    config, _ = load_agent_config(path)
    assert not any(p.startswith(".venv") for p in observe_workspace(config).tracked)  # never in the snapshot
    run, result = _verified_run(env, {"calc/ops.py": OPS_SUB}, profile=path)
    assert result["status"] == "verified"
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    post = rd.read_json(run / rd.APPLY_FILE)["post_apply_verification"]
    assert post["ran"] and post["passed"] and post["argv"][0] == str(py)
    assert rd.derive_stage(run) == "accepted_applied_verified"


def test_init_with_exclusions_writes_them_and_honours_them_in_discovery(env, tmp_path):
    _defaults(tmp_path)
    venv_py = env.repo / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"MZ")
    (env.repo / "scratch_tests").mkdir()
    (env.repo / "scratch_tests" / "test_old.py").write_text("", encoding="utf-8")  # untracked, not ignored
    path = wm.ensure_profile(str(env.repo), exclude=["scratch_tests/", "notes/"], mandatory_targets=["tests.test_ops"])
    config, _ = load_agent_config(path)
    assert config.workspace.exclude == ["scratch_tests/", "notes/"]
    assert config.planning.mandatory_targets == ["tests.test_ops"]
    assert config.commands["test_one"].parameters.prefixes == ["tests."]
    assert "notes/todo.md" not in observe_workspace(config).tracked
