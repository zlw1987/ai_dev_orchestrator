"""P1-AUTOPLAN-1: repository-aware planning, project authority profile vs task
scope, planner-selected verification, scope expansion and the daily workflow --
offline.

Synthetic Git repositories under tmp_path; the scripted fake Pi
(tests/agent_fake_pi.py) through the real launch and supervision path; the real
guard extension under real Node for the policy decisions; synthetic test files
run by the real unittest runner. No model, no socket, no real project.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from ai_dev_orchestrator.agent import locks
from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import projects as pj
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.candidate import CandidateIntegrityError, load_candidate
from ai_dev_orchestrator.agent.config import AgentConfigError, load_agent_config
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session,
    render_plan,
    run_session,
    start_session_text,
    status_text,
)

HERE = Path(__file__).resolve().parent
GUARD = HERE.parents[0] / "src" / "ai_dev_orchestrator" / "agent" / "pi_guard.js"
NODE = shutil.which("node")
KEY = "test-key-123456"
BASE_URL = "https://llm.example.invalid:8443/v1"
ENV = {"AIDO_LITELLM_BASE_URL": BASE_URL, "AIDO_LITELLM_API_KEY": KEY}

OPS = "def add(a, b):\n    return a + b\n"
TEST_OPS = ("import unittest\n\nfrom calc import ops\n\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n        self.assertEqual(ops.add(2, 3), 5)\n")
FMT = "def fmt(x):\n    return str(x)\n"
TEST_FMT = ("import unittest\n\nfrom calc import fmt\n\n\nclass T(unittest.TestCase):\n"
            "    def test_fmt(self):\n        self.assertEqual(fmt.fmt(3), '3')\n")
OPS_SUB = OPS + "\n\ndef sub(a, b):\n    return a - b\n"
TEST_SUB = ("import unittest\n\nfrom calc import ops\n\n\nclass T(unittest.TestCase):\n"
            "    def test_sub(self):\n        self.assertEqual(ops.sub(5, 3), 2)\n")
FMT_PAD = FMT + "\n\ndef pad(x, n):\n    return str(x).rjust(n)\n"
TEST_PAD = ("import unittest\n\nfrom calc import fmt\n\n\nclass T(unittest.TestCase):\n"
            "    def test_pad(self):\n        self.assertEqual(fmt.pad(3, 3), '  3')\n")
APPROVE = json.dumps({"verdict": "approve", "summary": "Correct.", "findings": [], "residual_risks": [], "human_notes": []})


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def plan_reply(*, modify=(), create=(), targets=(), commands=(), objective="Do the task.", questions=(), prose=True) -> str:
    body = {
        "objective": objective,
        "acceptance_criteria": ["The requested behaviour exists and is tested."],
        "modify": [{"path": p, "reason": "needed"} for p in modify],
        "create": [{"path": p, "reason": "new tests"} for p in create],
        "verification_targets": [{"target": t, "reason": "covers it"} for t in targets],
        "commands": list(commands),
        "approach": ["Read the module, change it, add a test."],
        "uncertainties": [],
        "questions": list(questions),
    }
    head = "I inspected the repository.\n" if prose else ""
    return f"{head}{pr.PLAN_BEGIN}\n{json.dumps(body, indent=1)}\n{pr.PLAN_END}\n"


@pytest.fixture(autouse=True)
def _roots(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, "LOCK_ROOT", tmp_path / "locks")
    monkeypatch.setattr(pj, "PROJECTS_ROOT", tmp_path / "projects")


@pytest.fixture
def env(tmp_path: Path):
    repo = tmp_path / "repo"
    for d in ("calc", "calc/vendor", "tests"):
        (repo / d).mkdir(parents=True)
    _git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Test"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false"),
                 ("core.autocrlf", "false")):
        _git(repo, "config", k, v)
    files = {
        "calc/__init__.py": "", "calc/ops.py": OPS, "calc/fmt.py": FMT, "calc/vendor/lib.py": "V = 1\n",
        "tests/__init__.py": "", "tests/test_ops.py": TEST_OPS, "tests/test_fmt.py": TEST_FMT,
        "README.md": "calc\n", "CLAUDE.md": "Keep functions small.\n", "setup.py": "# setup\n",
    }
    for rel, text in files.items():
        (repo / rel).write_text(text, encoding="utf-8", newline="")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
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
            "editable_paths": ["calc/"],
            "create": {"paths": ["calc/", "tests/"], "max_files": 5},
            "commands": {
                "tests": {"executable": sys.executable, "args": ["-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                          "timeout_seconds": 60, "description": "run the whole suite"},
                "test_one": {"executable": sys.executable, "args": ["-B", "-m", "unittest"], "timeout_seconds": 60,
                             "description": "run selected tests",
                             "parameters": {"kind": "python_module", "prefixes": ["tests."], "max_args": 4,
                                            "min_args": 1, "allowed_flags": ["-v"]}},
                "lint": {"executable": sys.executable, "args": ["-c", "print('lint ok')"], "timeout_seconds": 30,
                         "description": "lint"},
            },
            "verification": {"command": "tests"},
            "harness": {"kind": "pi", "node_executable": sys.executable, "pi_cli_js": str(fake)},
            "provider": {"kind": "litellm", "endpoint": {"scheme": "https", "host": "llm.example.invalid", "port": 8443,
                                                         "base_path": "/v1"}},
            "implementer": {"model": "qwen3.8-27b", "context_window": 100000, "max_output_tokens": 8192,
                            "thinking_format": "qwen-chat-template", "budgets": dict(budgets)},
            "reviewer": {"model": "minimax-m3", "context_window": 100000, "max_output_tokens": 8192, "tools": "none",
                         "budgets": dict(budgets)},
            "planner": {"model": "qwen3.8-27b", "context_window": 100000, "max_output_tokens": 8192,
                        "thinking_format": "qwen-chat-template", "budgets": dict(budgets, max_command_runs=0)},
            "planning": {"verify_with": "test_one", "mandatory_targets": ["tests.test_ops"],
                         "protected_paths": ["calc/vendor/"]},
            "correction": {"max_rounds": 1, "on_review": "off"},
        }
        for dotted, value in overrides.items():
            node = cfg
            *parents, last = dotted.split(".")
            for p in parents:
                node = node[p]
            if value is None:
                node.pop(last, None)
            else:
                node[last] = value
        return cfg

    def write_profile(**overrides) -> Path:
        path = tmp_path / "projects" / "calc.yaml"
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


def grant(profile: Path, out=None) -> None:
    assert pl.grant_consent(profile, ask=answers("grant", "transmit"), out=out or Out(), environ=ENV) == "granted"


def plan(profile: Path, request: str, *typed, pairing="primary", out=None):
    out = out if out is not None else Out()
    run = pl.plan_task(profile, request.encode("utf-8"), ask=answers(*typed), out=out, environ=ENV, pairing=pairing)
    return run, out


def execute(run: Path, *, scope_answers=()):
    assert approve_session(run, ask=answers("approve", "transmit"), out=Out(), environ=ENV) == "approve"
    out = Out()
    result = run_session(run, out=out, environ=ENV, ask=answers(*scope_answers) if scope_answers else None)
    return result, out


REQ_A = "Add sub(a, b) to calc/ops.py that subtracts b from a, with a unit test.\n"
REQ_B = "Add pad(x, n) to calc/fmt.py that right-aligns str(x) to width n, with a unit test.\n"


# -- profile schema ---------------------------------------------------------------


def test_v3_profile_loads_and_v2_v1_boundaries_hold(env, tmp_path):
    config, _ = load_agent_config(env.write_profile())
    assert config.is_v3 and config.is_v2 and config.planner.model == "qwen3.8-27b"
    assert config.commands["test_one"].parameters.min_args == 1

    def bad(**over):
        p = tmp_path / "bad.yaml"
        p.write_text(yaml.safe_dump(env.profile_dict(**over)), encoding="utf-8")
        with pytest.raises(AgentConfigError):
            load_agent_config(p)

    bad(schema="aido-agent-session-config.v2")  # planner/planning need v3
    bad(planner=None)
    bad(**{"planning.verify_with": "tests"})  # no parameters
    bad(**{"planning.mandatory_targets": ["--rootdir=/"]})
    bad(**{"planning.mandatory_targets": ["other.test_x"]})  # outside prefixes
    bad(**{"planning.protected_paths": ["../x"]})
    bad(**{"commands.test_one.parameters.min_args": 9})  # above max_args
    v1 = env.profile_dict(schema="aido-agent-session-config.v1", planner=None, planning=None, create=None)
    v1["commands"]["test_one"]["parameters"] = None
    v1["commands"]["test_one"].pop("parameters")
    v1["commands"]["tests"]["parameters"] = {"kind": "python_module", "prefixes": ["tests."], "min_args": 1}
    p = tmp_path / "v1.yaml"
    p.write_text(yaml.safe_dump(v1), encoding="utf-8")
    with pytest.raises(AgentConfigError, match="v2"):
        load_agent_config(p)


def test_agent_init_planning_writes_a_v3_profile_with_the_po_pairing(env, tmp_path):
    cfg = pj.build_project_config(
        workspace=str(env.repo), python=sys.executable, test_runner="pytest", tests_dir="tests", editable=["calc/"],
        create=["tests/"], implementer="qwen3.8-27b", reviewer="minimax-m3", endpoint="https://h.invalid:443/v1",
        allow_insecure_http=False, node=sys.executable, pi_cli_js=sys.executable, tools_bin_dir=None,
        runs_root=str(tmp_path / "r"), max_rounds=2, on_review="auto", planner="qwen3.8-27b",
        mandatory_targets=["tests/test_ops.py"], protected_paths=["calc/vendor/"],
    )
    path = pj.write_project("calcplan", cfg)
    config, _ = load_agent_config(path)
    assert config.is_v3 and (config.planner.model, config.implementer.model, config.reviewer.model) == (
        "qwen3.8-27b", "qwen3.8-27b", "minimax-m3")
    assert config.commands["test_one"].parameters.min_args == 1
    assert config.planning.verify_with == "test_one" and config.planning.mandatory_targets == ["tests/test_ops.py"]
    assert pj.list_projects()[0]["planner"] == "qwen3.8-27b"
    # Without planning: the released v2 profile, unchanged (no min_args).
    cfg2 = pj.build_project_config(
        workspace=str(env.repo), python=sys.executable, test_runner="pytest", tests_dir="tests", editable=["calc/"],
        create=[], implementer="minimax-m3", reviewer="qwen3.8-27b", endpoint="https://h.invalid:443/v1",
        allow_insecure_http=False, node=sys.executable, pi_cli_js=sys.executable, tools_bin_dir=None,
        runs_root=str(tmp_path / "r"), max_rounds=2, on_review="auto",
    )
    assert cfg2["schema"].endswith(".v2") and "min_args" not in cfg2["commands"]["test_one"]["parameters"]


# -- the planner's reply contract ---------------------------------------------------


def test_plan_reply_is_parsed_strictly_never_repaired():
    assert pl.parse_plan_reply(plan_reply(modify=["calc/ops.py"])).modify[0].path == "calc/ops.py"
    bare = json.loads(plan_reply(modify=["a"], prose=False).split("\n", 1)[1].rsplit(pr.PLAN_END, 1)[0])
    for bad, kind in (
        (json.dumps(bare), "envelope"),
        (f"{pr.PLAN_BEGIN}\n```json\n{json.dumps(bare)}\n```\n{pr.PLAN_END}", "json"),
        (f"{pr.PLAN_BEGIN}\n{json.dumps(bare)}\n{pr.PLAN_END}\n{pr.PLAN_BEGIN}\n{{}}\n{pr.PLAN_END}", "envelope"),
        (f"{pr.PLAN_BEGIN}\n{json.dumps({**bare, 'extra': 1})}\n{pr.PLAN_END}", "schema"),
        (f"{pr.PLAN_BEGIN}\n{json.dumps({**bare, 'modify': [], 'create': []})}\n{pr.PLAN_END}", "schema"),
        (f"{pr.PLAN_BEGIN}\n{json.dumps({**bare, 'acceptance_criteria': 'x'})}\n{pr.PLAN_END}", "schema"),
        (f'{pr.PLAN_BEGIN}\n{{"objective": "a", "objective": "b"}}\n{pr.PLAN_END}', "json"),
        # Terminal control sequences in model text are rejected, never stripped.
        (f"{pr.PLAN_BEGIN}\n{json.dumps({**bare, 'objective': 'x' + chr(27) + '[2J'})}\n{pr.PLAN_END}", "schema"),
        (f"{pr.PLAN_BEGIN}\n{json.dumps({**bare, 'commands': ['a' + chr(0x9b)]})}\n{pr.PLAN_END}", "schema"),
    ):
        with pytest.raises(pl.PlanRejected) as exc:
            pl.parse_plan_reply(bad)
        assert exc.value.kind == kind


# -- planning authority ---------------------------------------------------------------


def test_no_authority_no_transmission(env):
    profile = env.write_profile()
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    with pytest.raises(pl.PlanningRefused) as exc:
        pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    assert exc.value.category == "planning_authority_missing"
    # Cancelling the per-task approval sends nothing either.
    out = Out()
    assert pl.plan_task(profile, REQ_A.encode(), ask=answers("no"), out=out, environ=ENV) is None
    assert "Nothing was recorded" in out.text
    assert env.observations() == []
    assert not (env.tmp / "runs" / "planning").exists() or not any((env.tmp / "runs" / "planning").iterdir())
    # End of input (Ctrl-Z / a closed console) at a prompt cancels; nothing is sent.
    def eof(_prompt):
        raise EOFError
    assert pl.plan_task(profile, REQ_A.encode(), ask=eof, out=Out(), environ=ENV) is None
    assert env.observations() == []


def test_per_task_planning_approval_then_plan_and_session(env):
    profile = env.write_profile()
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"])}])
    run, out = plan(profile, REQ_A, "plan", "transmit", "ok")
    assert run is not None and rd.derive_stage(run) == "awaiting_session_approval"
    pdir = Path(rd.read_json(run / pl.RUN_PLANNING_REF)["planning_dir"])
    auth = rd.read_json(pdir / pl.AUTHORITY_FILE)
    assert auth["kind"] == "per_task_approval" and auth["transmission_confirmed"] is True
    obs = env.observations()
    assert [o["role"] for o in obs] == ["planner"]
    # The planner gets read-only tools only, and the request.
    argv = obs[0]["argv"]
    tools = argv[argv.index("--tools") + 1].split(",")
    assert set(tools) <= {"read", "ls", "grep", "find"} and "write" not in tools and "aido_run_command" not in tools
    assert REQ_A.strip() in obs[0]["stdin"] and "CLAUDE.md" in obs[0]["stdin"]
    policy = json.loads((pdir / "rounds" / "p1-attempt-1" / "guard-policy.json").read_text(encoding="utf-8"))
    assert policy["role"] == "planner" and policy["editable_paths"] == [] and policy["commands"] == {}
    assert policy["create_paths"] == [] and policy["max_command_runs"] == 0


def test_project_consent_grant_reuse_stale_expired_revoke(env, monkeypatch):
    profile = env.write_profile()
    with pytest.raises(pl.PlanningRefused):
        pl.grant_consent(profile, ask=answers("grant"), out=Out(), valid_days=0, environ=ENV)
    out = Out()
    assert pl.grant_consent(profile, ask=answers("grant", "no"), out=out, environ=ENV) == "cancelled"
    assert not pl.consent_path(profile).exists()
    grant(profile)
    config, raw = load_agent_config(profile)
    record, why = pl.check_consent(profile, config, raw)
    assert why == "valid"
    with pytest.raises(pl.PlanningRefused, match="already exists"):
        pl.grant_consent(profile, ask=answers("grant", "transmit"), out=Out(), environ=ENV)
    # With a valid consent, planning asks nothing before the plan review.
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    run, out = plan(profile, REQ_A, "ok")
    assert run is not None and "Authorized by the project planning consent" in out.text
    # A changed profile makes the consent stale.
    profile.write_text(profile.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    config, raw = load_agent_config(profile)
    assert pl.check_consent(profile, config, raw)[1].startswith("STALE")
    with pytest.raises(pl.PlanningRefused, match="planning_authority|STALE"):
        pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    # Expired.
    later = rd.utc_now() + pl.timedelta(days=400)
    profile = env.write_profile()
    config, raw = load_agent_config(profile)
    assert "expired" in pl.check_consent(profile, config, raw, now=later)[1] or "STALE" in pl.check_consent(profile, config, raw, now=later)[1]
    pl.revoke_consent(profile, out=Out())
    assert not pl.consent_path(profile).exists()
    assert list(profile.parent.glob("calc.planning-consent.revoked-*.json"))
    grant(profile)
    monkeypatch.setattr(pl.rd, "utc_now", lambda: later)
    config, raw = load_agent_config(profile)
    assert "expired" in pl.check_consent(profile, config, raw)[1]


def test_consent_revoked_between_planning_and_replan_stops_replanning(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    assert pl.run_planner(ps, out=Out(), environ=ENV)["status"] == "valid"
    pl.revoke_consent(profile, out=Out())
    with pytest.raises(pl.PlanningRefused) as exc:
        pl.run_planner(ps, out=Out(), environ=ENV, feedback="again")
    assert exc.value.category == "planning_authority_missing"


# -- two different requests on ONE profile, end to end ------------------------------------


def test_two_requests_one_profile_end_to_end(env):
    profile = env.write_profile()
    profile_bytes = profile.read_bytes()
    grant(profile)

    # Request A: modify calc/ops.py, create tests/test_sub.py.
    env.scenario(
        planner=[{"final_text": plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py"],
                                            targets=["tests.test_sub"], commands=["lint"])}],
        implementer=[{"writes": {"calc/ops.py": OPS_SUB, "tests/test_sub.py": TEST_SUB}}],
        reviewer=[{"final_text": APPROVE}],
    )
    run_a, out = plan(profile, REQ_A, "ok")
    assert "[m1] calc/ops.py" in out.text and "tests.test_ops (mandatory)" in out.text
    config_a, _ = load_agent_config(run_a / rd.CONFIG_FILE)
    assert config_a.editable_paths == ["calc/ops.py"] and config_a.create_paths == ["tests/test_sub.py"]
    assert set(config_a.commands) == {"lint", "test_one", "task_verify"}
    assert config_a.commands["task_verify"].args[-2:] == ["tests.test_ops", "tests.test_sub"]
    assert config_a.commands["task_verify"].parameters is None and config_a.verification.command == "task_verify"
    assert config_a.commands["test_one"].parameters.min_args == 1
    task_a = (run_a / rd.TASK_FILE).read_text(encoding="utf-8")
    assert task_a.startswith(REQ_A) and "AIDO task plan" in task_a
    plan_a = rd.read_json(run_a / rd.PLAN_FILE)
    assert plan_a["planning"]["planning_id"] and "PLANNED TASK" in render_plan(plan_a, task_a)
    result, _ = execute(run_a)
    assert result["status"] == "verified" and result["review"]["verdict"] == "approve"
    v = rd.read_json(run_a / "verification" / "r1.json")
    assert v["argv"][-2:] == ["tests.test_ops", "tests.test_sub"] and v["passed"]
    assert accept_session(run_a, ask=answers("accept"), out=Out()) == "accept"
    assert rd.derive_stage(run_a) == "accepted_applied_verified"
    assert (env.repo / "tests" / "test_sub.py").read_text(encoding="utf-8") == TEST_SUB
    _git(env.repo, "add", "-A")
    _git(env.repo, "commit", "-q", "-m", "task A")

    # Request B on the SAME profile: a different file and different tests.
    env.scenario(
        planner=[{"final_text": plan_reply(modify=["calc/fmt.py"], create=["tests/test_pad.py"],
                                            targets=["tests.test_pad", "tests.test_fmt"])}],
        implementer=[{"writes": {"calc/fmt.py": FMT_PAD, "tests/test_pad.py": TEST_PAD}}],
        reviewer=[{"final_text": APPROVE}],
    )
    run_b, _ = plan(profile, REQ_B, "ok")
    config_b, _ = load_agent_config(run_b / rd.CONFIG_FILE)
    assert config_b.editable_paths == ["calc/fmt.py"] and config_b.create_paths == ["tests/test_pad.py"]
    assert config_b.commands["task_verify"].args[-3:] == ["tests.test_ops", "tests.test_pad", "tests.test_fmt"]
    result, _ = execute(run_b)
    assert result["status"] == "verified"
    assert accept_session(run_b, ask=answers("accept"), out=Out()) == "accept"
    assert rd.derive_stage(run_b) == "accepted_applied_verified"
    # The profile was never edited between the tasks, and the consent was reused.
    assert profile.read_bytes() == profile_bytes
    assert rd.read_json(Path(rd.read_json(run_b / pl.RUN_PLANNING_REF)["planning_dir"]) / pl.AUTHORITY_FILE)["kind"] == "project_consent"
    assert "?? tests/test_pad.py" in _git(env.repo, "status", "--porcelain")


# -- invalid plans and out-of-profile requests ----------------------------------------------


def test_invalid_plan_gets_one_continuation_then_a_valid_plan_is_used(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[
        {"final_text": plan_reply(modify=["calc/vendor/lib.py", "calc/missing.py"], commands=["rm_rf"])},
        {"final_text": plan_reply(modify=["calc/ops.py"])},
    ])
    out = Out()
    run, out = plan(profile, REQ_A, "ok", out=out)
    assert run is not None and "the plan was rejected" in out.text
    obs = env.observations()
    assert [o["role"] for o in obs] == ["planner", "planner"]
    assert "--session" in obs[1]["argv"] and "protected by the project profile" in obs[1]["stdin"]
    assert "not an existing tracked file" in obs[1]["stdin"] and "not a command of this project" in obs[1]["stdin"]
    rec = rd.read_json(Path(rd.read_json(run / pl.RUN_PLANNING_REF)["planning_dir"]) / "rounds" / "p1.json")
    assert [a["classification"] for a in rec["attempts"]] == ["invalid_plan", "valid_plan"]


def test_unusable_plan_twice_never_becomes_authority(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": "```json\n{}\n```"}])
    run, out = plan(profile, REQ_A, "stop")
    assert run is None and "NO USABLE PLAN" in out.text
    pdir = next((env.tmp / "runs" / "planning").iterdir())
    assert (pdir / pl.CANCELLED_FILE).exists() and not (pdir / pl.SCOPE_FILE).exists()
    assert not (pdir / "workspace").exists()
    rec = rd.read_json(pdir / "rounds" / "p1.json")
    assert rec["status"] == "invalid" and rec["plan"] is None and len(rec["attempts"]) == 2
    # A stalled planner is terminal: no second attempt.
    env.scenario(planner=[{"stop": "error"}])
    run, out = plan(profile, REQ_A, "stop")
    assert run is None and len(env.observations()) == 1


def test_out_of_profile_items_need_an_explicit_expansion_decision(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(
        planner=[{"final_text": plan_reply(modify=["calc/ops.py", "setup.py"], create=["docs/notes.md"])}],
        implementer=[{"writes": {"calc/ops.py": OPS_SUB, "setup.py": "# setup v2\n"}}],
        reviewer=[{"final_text": APPROVE}],
    )
    run, out = plan(profile, REQ_A, "ok", "expand m2", "remove c1", "ok")
    assert "NEEDS YOUR DECISION" in out.text and "Not yet" in out.text
    config, _ = load_agent_config(run / rd.CONFIG_FILE)
    assert config.editable_paths == ["calc/ops.py", "setup.py"] and config.create is None
    scope = rd.read_json(Path(rd.read_json(run / pl.RUN_PLANNING_REF)["planning_dir"]) / pl.SCOPE_FILE)
    assert scope["effective"]["expansions"] == ["setup.py"]
    typed = [e["typed"] for e in scope["scope"]["edit_log"]]
    assert typed == ["ok", "expand m2", "remove c1", "ok"]
    result, _ = execute(run)
    assert result["status"] == "verified" and {c["path"] for c in result["changes"]["changes"]} == {"calc/ops.py", "setup.py"}


def test_expansion_disabled_makes_out_of_profile_items_invalid(env):
    profile = env.write_profile(**{"planning.allow_scope_expansion": False})
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["setup.py"])}])
    run, out = plan(profile, REQ_A, "stop")
    assert run is None and "expansion is disabled" in out.text


def test_human_plan_edits_are_validated(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"],
                                                     questions=["Should sub accept floats?"])}])
    run, out = plan(profile, REQ_A, "remove t1", "test tests.nope", "test other.mod", "modify calc/vendor/lib.py",
                    "create tests/test_sub.py", "test tests.test_sub", "clarify floats are fine", "help",
                    "pairing reverse", "ok")
    assert "mandatory project verification target" in out.text
    assert "not added: tests.nope" in out.text and "not added: other.mod" in out.text
    assert "not added: calc/vendor/lib.py: protected" in out.text
    config, _ = load_agent_config(run / rd.CONFIG_FILE)
    assert config.commands["task_verify"].args[-2:] == ["tests.test_ops", "tests.test_sub"]
    assert (config.implementer.model, config.reviewer.model) == ("minimax-m3", "qwen3.8-27b")
    assert config.implementer.thinking_format == "openai" and config.reviewer.thinking_format == "qwen-chat-template"
    assert config.task_scope.pairing == "reverse"
    assert "floats are fine" in (run / rd.TASK_FILE).read_text(encoding="utf-8")


def test_replan_with_feedback_and_keeps_clarifications(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/fmt.py"])}, {"final_text": plan_reply(modify=["calc/ops.py"])}])
    run, out = plan(profile, REQ_A, "clarify subtraction only", "replan the request is about ops.py", "ok")
    config, _ = load_agent_config(run / rd.CONFIG_FILE)
    assert config.editable_paths == ["calc/ops.py"]
    assert "the request is about ops.py" in env.observations()[1]["stdin"]
    assert "subtraction only" in (run / rd.TASK_FILE).read_text(encoding="utf-8")


# -- the planner cannot write or execute ------------------------------------------------------


def test_planner_changing_its_copy_invalidates_the_plan(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"]), "generate": {"calc/ops.py": "x = 1\n"}}])
    run, out = plan(profile, REQ_A, "stop")
    assert run is None and "planning copy changed" in out.text


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_real_guard_blocks_planner_writes_and_commands_and_enforces_min_args(tmp_path):
    root = tmp_path / "ws"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_a.py").write_text("", encoding="utf-8")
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

    def run(policy, cases):
        proc = subprocess.run([NODE, str(driver), str(GUARD), json.dumps(policy), json.dumps(cases)],
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip().splitlines()[-1])

    planner = {"schema": "aido-agent-guard-policy.v2", "role": "planner", "workspace_root": str(root),
               "allowed_tools": ["read", "ls"], "editable_paths": [], "create_paths": [], "commands": {},
               "max_tool_calls": 20, "max_command_runs": 0, "audit_log_path": str(tmp_path / "a.jsonl")}
    got = run(planner, [
        {"tool": "read", "input": {"path": "tests/test_a.py"}},
        {"tool": "write", "input": {"path": "tests/test_a.py", "content": "x"}},
        {"tool": "edit", "input": {"path": "tests/test_a.py"}},
        {"tool": "aido_run_command", "input": {"command_id": "tests"}},
        {"tool": "read", "input": {"path": "../outside.txt"}},
    ])
    assert got[0] == "allow" and all(g.startswith("block:") for g in got[1:])
    spec = {"kind": "pytest_node", "prefixes": ["tests/"], "max_args": 3, "min_args": 1, "allowed_flags": ["-x"]}
    impl = {**planner, "role": "implementer", "allowed_tools": ["aido_run_command"], "max_command_runs": 9,
            "commands": {"test_one": {"argv": [sys.executable, "-c", "pass"], "timeout_seconds": 5,
                                      "max_output_bytes": 100, "description": "t", "parameters": spec},
                         "legacy": {"argv": [sys.executable, "-c", "pass"], "timeout_seconds": 5, "max_output_bytes": 100,
                                    "description": "t", "parameters": {**spec, "min_args": 0}}}}
    got = run(impl, [
        {"tool": "aido_run_command", "input": {"command_id": "test_one"}},
        {"tool": "aido_run_command", "input": {"command_id": "test_one", "args": ["-x"]}},
        {"tool": "aido_run_command", "input": {"command_id": "test_one", "args": ["tests/test_a.py", "-x"]}},
        {"tool": "aido_run_command", "input": {"command_id": "legacy"}},
    ])
    assert got[0].startswith("block:") and "at least 1" in got[0]
    assert got[1].startswith("block:") and got[2] == "allow" and got[3] == "allow"


# -- scope requests during the run --------------------------------------------------------------


def _planned_run(env, profile, implementer):
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"])}],
                 implementer=implementer, reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, REQ_A, "ok")
    return run


def test_scope_request_allowed_resumes_the_same_session_and_is_accepted(env):
    profile = env.write_profile()
    grant(profile)
    run = _planned_run(env, profile, [
        {"writes": {"calc/ops.py": OPS_SUB}, "blocked_writes": ["calc/fmt.py"], "final_text": "I need calc/fmt.py."},
        {"writes": {"calc/fmt.py": FMT + "\n# uses sub\n"}},
    ])
    result, out = execute(run, scope_answers=("allow",))
    assert "SCOPE REQUEST" in out.text and "inside the project profile" in out.text
    assert result["status"] == "verified"
    assert [r["trigger"] for r in result["implementer_rounds"]] == ["initial", "scope"]
    assert {c["path"] for c in result["changes"]["changes"]} == {"calc/ops.py", "calc/fmt.py"}
    assert result["correction_rounds_used"] == 0
    rec = rd.read_json(run / "scope-expansions" / "01.json")
    assert rec["decision"] == "allow" and rec["granted"][0]["path"] == "calc/fmt.py"
    obs = [o for o in env.observations() if o["role"] == "implementer"]
    assert "--session" in obs[1]["argv"] and "ALLOWED" in obs[1]["stdin"]
    policy2 = json.loads((run / "rounds" / "r2-implementer" / "guard-policy.json").read_text(encoding="utf-8"))
    assert "calc/fmt.py" in policy2["editable_paths"]
    load_candidate(run)  # the scope decision is honoured by the integrity check
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    assert rd.derive_stage(run) == "accepted_applied_verified"


def test_scope_request_for_a_new_file_on_a_task_planned_without_creations(env):
    profile = env.write_profile()
    grant(profile)
    run = _planned_run(env, profile, [
        {"writes": {"calc/ops.py": OPS_SUB}, "blocked_writes": ["calc/extra.py"]},
        {"writes": {"calc/extra.py": "X = 1\n"}},
    ])
    task_cfg = load_agent_config(Path(rd.read_json(run / pl.RUN_PLANNING_REF)["planning_dir"]) / pl.TASK_CONFIG_FILE)
    assert (task_cfg[0] if isinstance(task_cfg, tuple) else task_cfg).create is None
    result, _ = execute(run, scope_answers=("allow",))
    assert result["status"] == "verified"
    assert {c["path"]: c.get("kind") for c in result["changes"]["changes"]}["calc/extra.py"] == "create"
    load_candidate(run)
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    assert (env.repo / "calc" / "extra.py").read_text(encoding="utf-8") == "X = 1\n"


def test_scope_request_denied_or_unasked_never_widens(env):
    profile = env.write_profile()
    grant(profile)
    run = _planned_run(env, profile, [{"writes": {"calc/ops.py": OPS_SUB}, "blocked_writes": ["setup.py", "calc/vendor/lib.py"]}])
    # Outside the profile the choice is 'expand': 'allow' is not one of the
    # choices, so it is asked again (PO-AMEND-UX1), then denied explicitly.
    result, out = execute(run, scope_answers=("allow", "deny"))
    assert "OUTSIDE the project profile" in out.text and "protected by the project profile" in out.text
    assert "'allow' is not one of the choices." in out.text
    assert rd.read_json(run / "scope-expansions" / "01.json")["decision"] == "deny"
    assert result["status"] == "verified" and [c["path"] for c in result["changes"]["changes"]] == ["calc/ops.py"]
    assert len(result["implementer_rounds"]) == 1
    # agent-run (no human): reported, never asked, never granted.
    _git(env.repo, "status")
    run2 = _planned_run(env, profile, [{"writes": {"calc/ops.py": OPS_SUB}, "blocked_writes": ["calc/fmt.py"]}])
    result2, out2 = execute(run2)
    assert "no human at the terminal" in out2.text and not (run2 / "scope-expansions").exists()
    assert result2["unanswered_scope_requests"][0]["path"] == "calc/fmt.py"


def test_tampered_scope_decision_is_refused_at_acceptance(env):
    profile = env.write_profile()
    grant(profile)
    run = _planned_run(env, profile, [
        {"writes": {"calc/ops.py": OPS_SUB}, "blocked_writes": ["calc/fmt.py"]},
        {"writes": {"calc/fmt.py": FMT + "\n# x\n"}},
    ])
    execute(run, scope_answers=("allow",))
    rec = run / "scope-expansions" / "01.json"
    rec.write_text(rec.read_text(encoding="utf-8").replace('"allow"', '"allow" '), encoding="utf-8")
    with pytest.raises(CandidateIntegrityError) as exc:
        load_candidate(run)
    assert exc.value.category == "scope_decision_changed"
    with pytest.raises(AgentSessionRefused):
        accept_session(run, ask=answers("accept"), out=Out())


# -- changed baseline, recovery, manual compatibility ---------------------------------------------


def test_changed_baseline_after_planning_is_refused(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}],
                 implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    record = pl.run_planner(ps, out=Out(), environ=ENV)
    (env.repo / "README.md").write_text("changed\n", encoding="utf-8")
    _git(env.repo, "commit", "-qam", "moved")
    with pytest.raises(pl.PlanningRefused) as exc:
        pl.finalize(ps, pl._scope_from_record(record), out=Out())
    assert exc.value.category == "baseline_changed_since_planning"
    # Planned, then the HEAD moves before the run: the run refuses.
    run, _ = plan(profile, REQ_A, "ok")
    assert approve_session(run, ask=answers("approve", "transmit"), out=Out(), environ=ENV) == "approve"
    (env.repo / "README.md").write_text("again\n", encoding="utf-8")
    _git(env.repo, "commit", "-qam", "moved again")
    with pytest.raises(AgentSessionRefused) as exc2:
        run_session(run, out=Out(), environ=ENV)
    assert exc2.value.category in ("workspace_changed", "baseline_changed_since_planning")


def test_profile_changed_during_planning_is_refused(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    record = pl.run_planner(ps, out=Out(), environ=ENV)
    profile.write_text(profile.read_text(encoding="utf-8") + "\n# edit\n", encoding="utf-8")
    with pytest.raises(pl.PlanningRefused) as exc:
        pl.finalize(ps, pl._scope_from_record(record), out=Out())
    assert exc.value.category == "profile_changed_since_planning"


def test_recovery_a_planned_session_continues_with_the_standard_commands(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py"],
                                                     targets=["tests.test_sub"])}],
                 implementer=[{"writes": {"calc/ops.py": OPS_SUB, "tests/test_sub.py": TEST_SUB}}],
                 reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, REQ_A, "ok")
    # The terminal is lost here: the run directory is an ordinary session.
    assert "agent-approve" in status_text(run)
    assert approve_session(run, ask=answers("approve", "transmit"), out=Out(), environ=ENV) == "approve"
    assert run_session(run, out=Out(), environ=ENV)["status"] == "verified"
    assert "agent-accept" in status_text(run)
    # The derived task config is frozen with the run; editing the planning copy changes nothing.
    pdir = Path(rd.read_json(run / pl.RUN_PLANNING_REF)["planning_dir"])
    assert (pdir / pl.TASK_CONFIG_FILE).read_bytes() == (run / rd.CONFIG_FILE).read_bytes()
    assert accept_session(run, ask=answers("reject"), out=Out()) == "reject"
    assert rd.derive_stage(run) == "rejected" and not (env.repo / "tests" / "test_sub.py").exists()


def test_manual_workflow_on_a_planning_profile_and_v2_configs_unchanged(env, tmp_path):
    profile = env.write_profile()
    env.scenario(implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    run = start_session_text(profile, REQ_A.encode())  # --no-plan: the whole profile is the scope
    plan_doc = rd.read_json(run / rd.PLAN_FILE)
    assert "planning" not in plan_doc and "calc/fmt.py" in plan_doc["authority"]["editable_paths"]
    result, _ = execute(run)
    assert result["status"] == "verified" and "scope_expansions" not in result
    # A v2 config is still a v2 config: no planner, nothing planned.
    v2 = env.profile_dict(schema="aido-agent-session-config.v2", planner=None, planning=None)
    v2["commands"]["test_one"]["parameters"].pop("min_args")
    p = tmp_path / "v2.yaml"
    p.write_text(yaml.safe_dump(v2), encoding="utf-8")
    with pytest.raises(pl.PlanningRefused) as exc:
        pl.start_planning(p, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    assert exc.value.category == "planning_not_configured"


def test_cli_planning_consent_show_and_revoke(env, monkeypatch):
    from ai_dev_orchestrator.cli import app

    env.write_profile()
    runner = CliRunner()
    r = runner.invoke(app, ["agent-planning-consent", "--project", "calc", "--show"])
    assert r.exit_code == 0 and "no project planning consent" in r.output
    r = runner.invoke(app, ["agent-plan", "--project", "calc", "--task", "x"])
    assert r.exit_code == 1 and "consent_flags_missing" in r.output
    grant(pj.project_path("calc"))
    r = runner.invoke(app, ["agent-planning-consent", "--project", "calc", "--show"])
    assert "valid" in r.output
    r = runner.invoke(app, ["agent-planning-consent", "--project", "calc", "--revoke"])
    assert r.exit_code == 0 and "Revoked" in r.output
    monkeypatch.setenv("COLUMNS", "200")
    r = runner.invoke(app, ["agent-init", "--help"])
    assert r.exit_code == 0 and "--planning" in r.output


# -- final targeted closure (2026-12-16) -------------------------------------------------------
#
# 1. planning authority freshness


def _after_rejection(action):
    """An ``out`` that acts between a rejected reply and its automatic continuation."""
    out = Out()

    class Hook(Out):
        def __call__(self, line):
            out.append(line)
            if line.startswith("[planning] the plan was rejected"):
                action()

    return Hook(), out


def _edit(profile: Path) -> None:
    # Still a valid profile, with a wider ceiling.
    profile.write_text(profile.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")


@pytest.mark.parametrize("authority", ["consent", "per_task"])
@pytest.mark.parametrize("change", ["edited", "missing"])
def test_changed_or_missing_profile_stops_a_replan_before_transmission(env, authority, change):
    profile = env.write_profile()
    if authority == "consent":
        grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=answers("plan", "transmit"), environ=ENV)
    assert pl.run_planner(ps, out=Out(), environ=ENV)["status"] == "valid"
    _edit(profile) if change == "edited" else profile.unlink()
    with pytest.raises(pl.PlanningRefused) as exc:
        pl.run_planner(ps, out=Out(), environ=ENV, feedback="again")
    assert exc.value.category == "profile_changed_since_planning"
    assert len(env.observations()) == 1


def test_profile_changed_during_the_approval_prompt_sends_nothing(env):
    profile = env.write_profile()
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])

    calls = []

    def ask(prompt):  # 'plan', then 'transmit' typed while the profile is edited
        calls.append(prompt)
        if len(calls) == 1:
            return "plan"
        if len(calls) == 2:
            _edit(profile)
            return "transmit"
        return "cancel"

    with pytest.raises(pl.PlanningRefused) as exc:
        pl.plan_task(profile, REQ_A.encode(), ask=ask, out=Out(), environ=ENV)
    assert exc.value.category == "profile_changed_since_planning" and env.observations() == []


@pytest.mark.parametrize("case,category", [
    ("profile_edited", "profile_changed_since_planning"), ("profile_missing", "profile_changed_since_planning"),
    ("consent_revoked", "planning_authority_missing"), ("consent_expired", "planning_authority_missing"),
    ("approval_expired", "planning_authority_expired"),
])
def test_automatic_continuation_revalidates_authority(env, monkeypatch, case, category):
    profile = env.write_profile()
    if case != "approval_expired":
        grant(profile)
    env.scenario(planner=[{"final_text": "no plan"}, {"final_text": plan_reply(modify=["calc/ops.py"])}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=answers("plan", "transmit"), environ=ENV)

    def later(**delta):
        now = rd.utc_now() + pl.timedelta(**delta)
        monkeypatch.setattr(rd, "utc_now", lambda: now)

    hook, lines = _after_rejection({
        "profile_edited": lambda: _edit(profile),
        "profile_missing": profile.unlink,
        "consent_revoked": lambda: pl.revoke_consent(profile, out=Out()),
        "consent_expired": lambda: later(days=91),
        "approval_expired": lambda: later(minutes=61),
    }[case])
    with pytest.raises(pl.PlanningRefused) as exc:
        pl.run_planner(ps, out=hook, environ=ENV)
    assert exc.value.category == category, lines.text
    assert len(env.observations()) == 1  # the continuation was never sent
    record = rd.read_json(ps.dir / "rounds" / "p1.json")  # what WAS sent stays on record
    assert record["status"] == "invalid" and record["plan"] is None and len(record["attempts"]) == 1
    assert record["continuation_refused"] == category


# 2. protected paths


def _direct(profile: Path, env, implementer):
    env.scenario(implementer=implementer, reviewer=[{"final_text": APPROVE}])
    return start_session_text(profile, REQ_A.encode())


def _policy(run: Path) -> dict:
    return json.loads((run / "rounds" / "r1-implementer" / "guard-policy.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("entry", ["calc/vendor/", "Calc/Vendor/", "calc/vendor/lib.py", "CALC/vendor/LIB.py", "calc/vendor"])
def test_direct_session_never_makes_a_protected_file_editable(env, entry):
    profile = env.write_profile(**{"planning.protected_paths": [entry]})
    run = _direct(profile, env, [{"writes": {"calc/ops.py": OPS_SUB, "calc/vendor/lib.py": "V = 2\n"}}])
    doc = rd.read_json(run / rd.PLAN_FILE)
    assert "calc/vendor/lib.py" not in doc["authority"]["editable_paths"] and "calc/ops.py" in doc["authority"]["editable_paths"]
    assert doc["authority"]["protected_paths"] == [entry]
    assert "PROTECTED" in render_plan(doc, REQ_A) and entry in render_plan(doc, REQ_A)
    result, _ = execute(run)
    assert "calc/vendor/lib.py" not in _policy(run)["editable_paths"]
    # Written anyway (here: by a fake agent no guard stops): the session fails closed.
    assert result["status"] == "scope_violation" and not result["acceptable"]


@pytest.mark.parametrize("entry,path", [
    ("calc/secret/", "calc/secret/new.py"), ("calc/Secret/", "calc/secret/deep/new.py"),
    ("calc/secret.py", "calc/secret.py"), ("calc/SECRET.py", "calc/secret.py"),
])
def test_direct_session_directory_create_scope_excludes_protected_paths(env, entry, path):
    profile = env.write_profile(**{"planning.protected_paths": [entry]})
    run = _direct(profile, env, [{"writes": {"calc/ops.py": OPS_SUB, path: "S = 1\n"}}])
    result, _ = execute(run)
    policy = _policy(run)
    assert "calc/" in policy["create_paths"]
    if not entry.endswith("/"):  # an exact entry is also refused up front by the unchanged guard
        assert entry in policy["create_protected_paths"]
    assert result["status"] == "scope_violation"
    assert {"path": path, "kind": "created_in_protected_path"} in result["changes"]["scope_violations"]
    prompt = next(o for o in env.observations() if o["role"] == "implementer")["stdin"]
    assert "Protected paths" in prompt and entry in prompt


def test_direct_session_drops_protected_create_entries_and_refuses_an_empty_scope(env):
    profile = env.write_profile(**{"create.paths": ["calc/vendor/new/", "calc/vendor/x.py", "tests/"]})
    run = _direct(profile, env, [{"writes": {"calc/ops.py": OPS_SUB}}])
    assert rd.read_json(run / rd.PLAN_FILE)["authority"]["create_paths"] == ["tests/"]
    result, _ = execute(run)
    assert result["status"] == "verified" and _policy(run)["create_paths"] == ["tests/"]
    profile = env.write_profile(**{"create": None, "editable_paths": ["calc/vendor/"]})
    with pytest.raises(AgentSessionRefused) as exc:
        start_session_text(profile, REQ_A.encode())
    assert exc.value.category == "scope_all_protected"


def test_planned_scope_matches_protected_paths_as_windows_does(env):
    profile = env.write_profile(**{"planning.protected_paths": ["Calc/Vendor/", "TESTS/Locked.py"]})
    grant(profile)
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    for path in ("calc/VENDOR/new.py", "calc/vendor./new.py", "calc/vendor /new.py", "calc/vendor", "tests/locked.py",
                 "tests/locked.py.", "calc/vendor/", "calc/"):
        assert pl.check_create(path, ps.facts, ps.profile) == ("invalid", "protected by the project profile"), path
    assert pl.check_modify("calc/vendor/lib.py", ps.facts, ps.profile) == ("invalid", "protected by the project profile")
    # Not over-matched: a sibling that only shares the prefix text.
    assert pl.check_create("calc/vendored.py", ps.facts, ps.profile)[0] == "ok"


def test_runtime_expansion_never_grants_a_protected_path_in_any_spelling(env):
    profile = env.write_profile(**{"planning.protected_paths": ["Calc/Vendor/", "calc/LOCKED.py"]})
    grant(profile)
    run = _planned_run(env, profile, [{"writes": {"calc/ops.py": OPS_SUB},
                                       "blocked_writes": ["calc/vendor/lib.py", "calc/vendor/new.py", "calc/locked.py"]}])
    result, out = execute(run, scope_answers=("allow",))
    assert "no file can be allowed" in out.text and not (run / "scope-expansions").exists()
    assert len(result["implementer_rounds"]) == 1
    assert all(u["why"] == "protected by the project profile" for u in result["unanswered_scope_requests"])


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_unchanged_real_guard_enforces_the_session_policy_for_protected_files(env, tmp_path):
    profile = env.write_profile(**{"planning.protected_paths": ["calc/vendor/", "calc/SECRET.py"]})
    run = _direct(profile, env, [{"writes": {"calc/ops.py": OPS_SUB}}])
    execute(run)
    driver = tmp_path / "d.mjs"
    driver.write_text(
        "import { pathToFileURL } from 'node:url';\nimport { readFileSync } from 'node:fs';\n"
        "const [g, p, a, c] = process.argv.slice(2);\nconst { Guard } = await import(pathToFileURL(g).href);\n"
        "const guard = new Guard({ ...JSON.parse(readFileSync(p, 'utf8')), audit_log_path: a });\n"
        "console.log(JSON.stringify(JSON.parse(c).map((x) => guard.decide('write', { path: x }, 'id') === undefined)));\n",
        encoding="utf-8")
    paths = ["calc/ops.py", "calc/new.py", "calc/secret.py", "calc/Secret.py", "calc/vendor/lib.py", "CALC/VENDOR/LIB.py"]
    proc = subprocess.run([NODE, str(driver), str(GUARD), str(run / "rounds" / "r1-implementer" / "guard-policy.json"),
                           str(tmp_path / "a.jsonl"), json.dumps(paths)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [True, True, False, False, False, False]


def test_acceptance_rechecks_protected_paths(env, monkeypatch):
    from ai_dev_orchestrator.agent import workspace as ws

    profile = env.write_profile(**{"planning.protected_paths": ["calc/secret/"]})
    run = _direct(profile, env, [{"writes": {"calc/ops.py": OPS_SUB, "calc/secret/new.py": "S = 1\n"}}])
    with monkeypatch.context() as m:  # a run whose own scope check missed it
        m.setattr(ws, "is_protected", lambda rel, protected: False)
        assert execute(run)[0]["status"] == "verified"
    with pytest.raises(CandidateIntegrityError) as exc:
        load_candidate(run)
    assert exc.value.category == "candidate_out_of_scope"
    with pytest.raises(AgentSessionRefused):
        accept_session(run, ask=answers("accept"), out=Out())
    assert not (env.repo / "calc" / "secret").exists()


def test_v2_session_has_no_protected_path_records(env, tmp_path):
    v2 = env.profile_dict(schema="aido-agent-session-config.v2", planner=None, planning=None)
    p = tmp_path / "v2.yaml"
    p.write_text(yaml.safe_dump(v2), encoding="utf-8")
    run = _direct(p, env, [{"writes": {"calc/ops.py": OPS_SUB, "calc/vendor/new.py": "N = 1\n"}}])
    doc = rd.read_json(run / rd.PLAN_FILE)
    assert "protected_paths" not in doc["authority"] and "calc/vendor/lib.py" in doc["authority"]["editable_paths"]
    assert "PROTECTED" not in render_plan(doc, REQ_A)
    assert execute(run)[0]["status"] == "verified"
    assert "Protected paths" not in env.observations()[0]["stdin"]


# 3. expansion-only plans


def test_expansion_only_plan_is_shown_for_the_human_decision(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["setup.py"])}],
                 implementer=[{"writes": {"setup.py": "# setup v2\n"}}], reviewer=[{"final_text": APPROVE}])
    run, out = plan(profile, REQ_A, "ok", "expand m1", "ok")
    assert len(env.observations()) == 1 and "the plan was rejected" not in out.text  # not a rejected plan
    assert "NEEDS YOUR DECISION" in out.text and "Not yet" in out.text
    assert load_agent_config(run / rd.CONFIG_FILE)[0].editable_paths == ["setup.py"]
    assert execute(run)[0]["status"] == "verified"


def test_expansion_only_plan_grants_nothing_without_approval(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["setup.py"], create=["docs/notes.md"])}])
    run, out = plan(profile, REQ_A, "ok", "remove m1", "remove c1", "ok", "cancel")
    assert run is None and "the scope names no file to modify or create" in out.text
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    scope = pl._scope_from_record(pl.run_planner(ps, out=Out(), environ=ENV))
    for drop in (None, "m1", "c1"):  # both pending, one pending, none left
        if drop:
            pl.apply_edit(ps, scope, f"remove {drop}")
        with pytest.raises(pl.PlanningRefused) as exc:
            pl.finalize(ps, scope, out=Out())
        assert exc.value.category == "scope_not_ready"
    assert not (ps.dir / pl.SCOPE_FILE).exists()


def test_a_target_in_a_pending_new_file_survives_other_edits(env):
    profile = env.write_profile(**{"create.paths": ["calc/"]})
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["setup.py"], create=["tests/test_sub.py"], targets=["tests.test_sub"])}])
    run, out = plan(profile, REQ_A, "remove m1", "expand c1", "ok")
    config = load_agent_config(run / rd.CONFIG_FILE)[0]
    assert config.editable_paths == [] and config.create_paths == ["tests/test_sub.py"]
    assert config.commands["task_verify"].args[-2:] == ["tests.test_ops", "tests.test_sub"]


# 4. planner retry boundary


@pytest.mark.parametrize("step,classification", [
    ({"stop": "length"}, "provider_output_exhausted"), ({"stop": "error"}, "provider_error"),
    ({"stop": "aborted"}, "aborted"), ({"terminate": True}, "tool_budget_exhausted"),
    ({"exit_code": 3}, "harness_failed"), ({"no_guard": True}, "harness_failed"),
])
def test_terminal_planner_failures_never_continue_automatically(env, step, classification):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": "cut", **step}, {"final_text": plan_reply(modify=["calc/ops.py"])}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    record = pl.run_planner(ps, out=Out(), environ=ENV)
    assert record["status"] == "planner_failed" and record["plan"] is None
    assert [a["classification"] for a in record["attempts"]] == [classification]
    assert len(env.observations()) == 1


def test_a_rejected_reply_that_also_changed_the_copy_is_terminal(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": "no plan", "generate": {"calc/ops.py": "x = 1\n"}},
                          {"final_text": plan_reply(modify=["calc/ops.py"])}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    assert pl.run_planner(ps, out=Out(), environ=ENV)["status"] == "planner_failed"
    assert len(env.observations()) == 1


# 5. planner credential scrubbing


def _leaks(root: Path) -> list[str]:
    needles = (KEY.encode(), BASE_URL.encode())
    return [str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and any(n in p.read_bytes() for n in needles)]


@pytest.mark.parametrize("step", [
    {"final_text": plan_reply(modify=["calc/ops.py"])}, {"final_text": "no plan"}, {"stop": "error"}, {"stop": "length"},
    {"exit_code": 3}, {"sleep": 20},
], ids=["valid", "rejected", "provider_error", "output_exhausted", "pi_crash", "stalled"])
@pytest.mark.parametrize("leak", [True, "truncated"])
def test_planner_session_and_stderr_are_scrubbed(env, step, leak):
    over = {"planner.budgets": {**env.profile_dict()["planner"]["budgets"], "idle_timeout_seconds": 2}} if "sleep" in step else {}
    profile = env.write_profile(**over)
    grant(profile)
    env.scenario(planner=[{"leak": leak, **step}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    record = pl.run_planner(ps, out=Out(), environ=ENV)
    if "sleep" in step:
        assert record["attempts"][0]["classification"] == "stalled"
    assert _leaks(ps.dir) == []
    assert record["secret_scrubbed_files"] == 2 * len(record["attempts"])
    session = next((ps.dir / "pi-sessions").rglob("leak-0.jsonl")).read_bytes()
    assert b"<redacted>" in session and session.endswith(b"\xe2\x82") == (leak == "truncated")


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_planner_files_are_scrubbed_when_the_round_is_interrupted(env, monkeypatch, error):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"leak": True, "final_text": "x"}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    real = pl.ph.run_pi_session

    def interrupted(**kwargs):
        real(**kwargs)
        raise error("interrupted")

    monkeypatch.setattr(pl.ph, "run_pi_session", interrupted)
    with pytest.raises(error):
        pl.run_planner(ps, out=Out(), environ=ENV)
    assert list((ps.dir / "pi-sessions").rglob("leak-0.jsonl")) and _leaks(ps.dir) == []


def test_planner_files_are_scrubbed_when_the_continuation_is_refused(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"leak": True, "final_text": "no plan"}])
    ps = pl.start_planning(profile, REQ_A.encode(), out=Out(), ask=None, environ=ENV)
    hook, _ = _after_rejection(lambda: pl.revoke_consent(profile, out=Out()))
    with pytest.raises(pl.PlanningRefused):
        pl.run_planner(ps, out=hook, environ=ENV)
    assert _leaks(ps.dir) == []
