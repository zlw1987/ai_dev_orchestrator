"""WS-A14/A15 and the WS-A13 skip rule: multi-step execution, review recovery
and resume -- offline.

Reuses the WS-1 fixture (a dirty synthetic Git workspace under tmp_path) and
the scripted fake Pi through the real launch, guard policy, AIDO verification,
review, acceptance and apply path. No model, no socket, no real project.
"""

from __future__ import annotations

import json

import pytest

from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import review_team as rt
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent import session as ss
from ai_dev_orchestrator.agent import workspace_mode as wm
from ai_dev_orchestrator.agent.candidate import load_candidate
from ai_dev_orchestrator.agent.config import AgentSessionConfig, load_agent_config
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session_by_authorization,
    run_session,
    status_text,
)

from test_ws1_workspace_mode import (  # noqa: F401 - fixtures and helpers
    APPROVE, ENV, OPS, OPS_SUB, REQ, Out, _roots, answers, env, plan_reply,
)
from test_ws_team import (  # noqa: F401
    CHANGES, ENV_TEAM, TEST_SUB_ONLY, team_auth, team_profile,
)

OPS_SUB_MUL = OPS_SUB + "\n\ndef mul(a, b):\n    return a * b\n"
TEST_MUL = ("import unittest\n\nfrom calc import ops\n\n\nclass T(unittest.TestCase):\n"
            "    def test_mul(self):\n        self.assertEqual(ops.mul(4, 3), 12)\n")
STEP1 = {"calc/ops.py": OPS_SUB, "tests/test_sub.py": TEST_SUB_ONLY}
STEP2 = {"calc/ops.py": OPS_SUB_MUL, "tests/test_mul.py": TEST_MUL}
REQ2 = "Add sub(a, b) and then mul(a, b) to calc/ops.py, each with a unit test.\n"


def steps_plan(steps=True, questions=()):
    text = plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py", "tests/test_mul.py"],
                      targets=["tests.test_sub", "tests.test_mul"])
    body = json.loads(text.split(pl.pr.PLAN_BEGIN)[1].split(pl.pr.PLAN_END)[0])
    body["questions"] = list(questions)
    if steps:
        body["steps"] = [
            {"title": "Add sub()", "goal": "sub(a, b) returns a - b, with its test.",
             "files": ["calc/ops.py", "tests/test_sub.py"], "verification_targets": ["tests.test_sub"]},
            {"title": "Add mul()", "goal": "mul(a, b) returns a * b, with its test.",
             "files": ["calc/ops.py", "tests/test_mul.py"], "verification_targets": ["tests.test_mul"]},
        ]
    return {"final_text": f"Planned.\n{pl.pr.PLAN_BEGIN}\n{json.dumps(body)}\n{pl.pr.PLAN_END}\n"}


def single_auth(env, **overrides):
    profile = env.write_profile(**overrides)
    config, _ = load_agent_config(profile)
    auth = wm.prompt_authorization(config, ask=answers("session"), out=Out(), profile_path=profile)
    return profile, auth


def plan_and_approve(env, profile, auth, environ, ask=("ok",)):
    run = pl.plan_task(profile, REQ2.encode("utf-8"), ask=answers(*ask), out=Out(), environ=environ,
                       workspace_authorization=auth)
    assert run is not None
    assert approve_session_by_authorization(run, auth, out=Out(), environ=environ) == "approve"
    return run


def roles(env, role):
    return [o for o in env.observations() if o["role"] == role]


# -- planning ----------------------------------------------------------------------------------


def test_the_plan_shows_steps_and_the_task_config_freezes_them_with_per_step_verification(env):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan()])
    out = Out()
    run = plan_and_approve(env, profile, auth, ENV)
    config, _ = load_agent_config(run / rd.CONFIG_FILE)
    assert [s.title for s in config.task_steps] == ["Add sub()", "Add mul()"]
    v1, v2 = (config.commands[s.verification] for s in config.task_steps)
    assert v1.args[-1] == "tests.test_sub" and v2.args[-1] == "tests.test_mul"
    # The whole task's verification (the integration check) covers both.
    assert config.commands[config.verification.command].args[-2:] == ["tests.test_sub", "tests.test_mul"]
    task = (run / rd.TASK_FILE).read_text(encoding="utf-8")
    assert "Steps (2;" in task and "1. Add sub()" in task and "2. Add mul()" in task
    env.scenario(planner=[steps_plan()])
    pl.plan_task(profile, REQ2.encode("utf-8"), ask=answers("ok"), out=out, environ=ENV, workspace_authorization=auth)
    assert "STEPS (2;" in out.text and "verified with: tests.test_sub" in out.text


def test_steps_off_runs_the_task_as_one_step(env):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan()])
    run = plan_and_approve(env, profile, auth, ENV, ask=("steps off", "ok"))
    config, _ = load_agent_config(run / rd.CONFIG_FILE)
    assert config.task_steps is None


def test_task_steps_exist_only_in_a_derived_workspace_config(env):
    base = env.profile_dict()
    base["task_steps"] = [{"title": "a", "goal": "b", "verification": "tests"},
                          {"title": "c", "goal": "d", "verification": "tests"}]
    with pytest.raises(ValueError, match="task_steps exist only"):
        AgentSessionConfig.model_validate(base)


# -- execution ---------------------------------------------------------------------------------


def test_two_steps_each_reviewed_then_integration_verified_and_accepted(env):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": STEP2}],
                 reviewer=[{"final_text": APPROVE}, {"final_text": APPROVE}])
    run = plan_and_approve(env, profile, auth, ENV)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified" and result["acceptable"], result
    assert [s["status"] for s in result["steps"]] == ["approved", "approved"]
    labels = [v["label"] for v in result["verifications"]]
    assert labels == ["s1-a1-r1", "s2-a1-r1", "integration-1"]
    argvs = [v["argv"][-2:] for v in result["verifications"]]
    assert argvs[0][-1] == "tests.test_sub" and argvs[1][-1] == "tests.test_mul"
    assert argvs[2] == ["tests.test_sub", "tests.test_mul"]
    assert result["candidate"]["verified_by"] == "integration-1"
    # Step 2's implementer was told which step it is. Step 1's reviewer got
    # that step's own change; step 2 is the LAST step, so its reviewer got the
    # COMPLETE task diff (both steps against the original workspace): the
    # final approval covers the cumulative change.
    imp2 = roles(env, "implementer")[1]["stdin"]
    rev1, rev2 = roles(env, "reviewer")[0]["stdin"], roles(env, "reviewer")[1]["stdin"]
    assert "this is step 2 of 2" in imp2 and "[DONE (approved, already in the workspace)] Add sub()" in imp2
    assert "b/tests/test_sub.py" in rev1 and "b/tests/test_mul.py" not in rev1 and "MULTI-STEP REVIEW" in rev1
    assert "b/tests/test_mul.py" in rev2 and "b/tests/test_sub.py" in rev2 and "FINAL STEP REVIEW" in rev2
    assert "MULTI-STEP REVIEW" not in rev2
    assert result["final_review_scope"] == "cumulative_task_diff"
    # The human accepts the combined change; the workspace keeps the human's WIP.
    c = load_candidate(run)
    assert sorted(ch.path for ch in c.changes) == ["calc/ops.py", "tests/test_mul.py", "tests/test_sub.py"]
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    assert rd.derive_stage(run) == "accepted_applied_verified"
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_SUB_MUL
    assert "WORK IN PROGRESS" in (env.repo / "README.md").read_text(encoding="utf-8")
    assert "1. Add sub(): approved" in status_text(run)


def test_a_step_advances_only_after_every_required_reviewer_approves_its_new_candidate(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    buggy = dict(STEP1, **{"calc/ops.py": OPS + "\n\ndef sub(a, b):\n    return a + b\n",
                           "tests/test_sub.py": TEST_SUB_ONLY.replace("ops.sub(5, 3), 2", "ops.sub(2, 0), 2")})
    env.scenario(planner=[steps_plan()],
                 implementer=[{"writes": buggy}, {"writes": STEP1, "final_text": "Fixed sub."}, {"writes": STEP2}],
                 # step 1 cycle 1: R2 dissents; cycle 2: both approve; step 2: both approve.
                 reviewer=[{"final_text": APPROVE}, {"final_text": CHANGES},
                           {"final_text": APPROVE}, {"final_text": APPROVE},
                           {"final_text": APPROVE}, {"final_text": APPROVE}])
    run = plan_and_approve(env, profile, auth, ENV_TEAM)
    result = run_session(run, out=Out(), environ=ENV_TEAM)
    assert result["status"] == "verified", result
    cycles = result["review_cycles"]
    assert [(c["step"], c["step_cycle"], c["review"]["gate"]) for c in cycles] == [
        (1, 1, rt.GATE_CHANGES), (1, 2, rt.GATE_PASSED), (2, 1, rt.GATE_PASSED)]
    # The corrected candidate got its own verification and fresh reviews from both.
    assert cycles[0]["verified_by"] != cycles[1]["verified_by"] and cycles[0]["diff_sha256"] != cycles[1]["diff_sha256"]
    assert result["candidate"]["review_cycle"] == 3
    assert result["review"]["gate"] == rt.GATE_PASSED


def test_a_step_that_is_not_approved_stops_the_run_before_the_next_step(env):
    profile, auth = single_auth(env, **{"correction.max_rounds": 0})
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": STEP2}],
                 reviewer=[{"final_text": CHANGES}])
    run = plan_and_approve(env, profile, auth, ENV)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "step_not_approved" and not result["acceptable"]
    assert result["stopped_at_step"] == 1 and result["stop_reason"] == "changes_requested"
    assert "step 1 was not approved" in result["review"]["reason"]
    assert len(roles(env, "implementer")) == 1  # step 2 never ran
    assert rd.derive_stage(run) == "failed"


def test_integration_verification_catches_a_later_step_breaking_an_earlier_one(env):
    profile, auth = single_auth(env)
    broken = dict(STEP2, **{"calc/ops.py": OPS + "\n\ndef mul(a, b):\n    return a * b\n"})  # drops sub()
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": broken}],
                 reviewer=[{"final_text": APPROVE}, {"final_text": APPROVE}])
    run = plan_and_approve(env, profile, auth, ENV)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "integration_verification_failed" and not result["acceptable"]
    assert result["verifications"][-1]["label"] == "integration-1" and not result["verifications"][-1]["passed"]
    assert result["candidate"] is None


# -- review recovery and resume (WS-A15) ---------------------------------------------------------


UNUSABLE = [{"final_text": "not json"}, {"final_text": "still not json"}]  # both attempts of one review


def test_a_failed_required_reviewer_is_retried_alone_on_the_same_candidate(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": STEP2}],
                 reviewer=[{"final_text": APPROVE}, *UNUSABLE, {"final_text": APPROVE},  # step 1: R2 fails, retry
                           {"final_text": APPROVE}, {"final_text": APPROVE}])
    run = pl.plan_task(profile, REQ2.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV_TEAM,
                       workspace_authorization=auth)
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV_TEAM)
    out = Out()
    result = run_session(run, out=out, environ=ENV_TEAM, ask=answers("retry"))
    assert result["status"] == "verified", result
    assert "REVIEW INCOMPLETE" in out.text
    # R1 reviewed step 1 once (kept), only R2 ran again; the implementer was not repeated.
    assert len(roles(env, "reviewer")) == 6 and len(roles(env, "implementer")) == 2
    merged = json.loads((run / "steps/s1/a1/review/recovery-1/merged-review.json").read_text(encoding="utf-8"))
    assert merged["gate"] == rt.GATE_PASSED


def test_an_incomplete_review_pauses_and_resume_runs_only_the_missing_review(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": STEP2}],
                 reviewer=[{"final_text": APPROVE}, *UNUSABLE,
                           {"final_text": APPROVE},  # resume: R2 only
                           {"final_text": APPROVE}, {"final_text": APPROVE}])  # step 2
    run = plan_and_approve(env, profile, auth, ENV_TEAM)
    paused = run_session(run, out=Out(), environ=ENV_TEAM)  # no human at the terminal: pause
    assert paused["paused"] and paused["step"] == 1
    assert rd.derive_stage(run) == "run_incomplete" and not (run / rd.RESULT_FILE).exists()
    assert ss.resumable(run) and "PAUSED: review incomplete" in status_text(run)
    out = Out()
    result = run_session(run, out=out, environ=ENV_TEAM)
    assert result["status"] == "verified" and result["acceptable"], result
    assert "1 valid review(s) kept" in out.text
    assert len(roles(env, "implementer")) == 2 and len(roles(env, "reviewer")) == 6
    attempt2 = rd.read_json(run / "steps/s1/a2/attempt.json")
    assert attempt2["resumed_from_checkpoint"] and attempt2["kept_reviews"] == [0]
    # The resumed candidate was verified again (fresh evidence) before its review;
    # the record keeps what the first attempt did (its implementation round too).
    assert [v["label"] for v in result["verifications"]] == ["s1-a1-r1", "s1-a2-r2", "s2-a1-r1", "integration-1"]
    assert [r["step"] for r in result["implementer_rounds"]] == [1, 2]
    assert (run / f"{ss.RESUME_PREFIX}1.json").is_file()


def test_an_interrupted_run_resumes_at_its_incomplete_step_and_keeps_approved_steps(env, monkeypatch):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": STEP2}],
                 reviewer=[{"final_text": APPROVE}, {"final_text": APPROVE}])
    run = plan_and_approve(env, profile, auth, ENV)
    real = ss.run_harness
    calls = {"n": 0}

    def crash_on_second_implementer(ctx, **kw):
        if kw["role"] == "implementer":
            calls["n"] += 1
            if calls["n"] == 2:
                raise KeyboardInterrupt  # the terminal was closed during step 2
        return real(ctx, **kw)

    monkeypatch.setattr(ss, "run_harness", crash_on_second_implementer)
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV)
    monkeypatch.setattr(ss, "run_harness", real)
    assert ss.resumable(run) and "2. Add mul(): incomplete (interrupted)" in status_text(run)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified", result
    # Step 1 was not repeated: one implementer launch for it, one for step 2's new attempt.
    assert len(roles(env, "implementer")) == 2 and len(roles(env, "reviewer")) == 2
    assert (run / "steps/s2/a2/attempt.json").is_file() and (run / "interrupted/workspace-before-resume-1").is_dir()


def test_an_interruption_during_review_resumes_from_the_verified_candidate(env, monkeypatch):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": STEP2}],
                 reviewer=[{"final_text": APPROVE}, {"final_text": APPROVE}])
    run = plan_and_approve(env, profile, auth, ENV)
    real = ss.run_harness

    def crash_on_review(ctx, **kw):
        if kw["role"] == "reviewer":
            raise KeyboardInterrupt
        return real(ctx, **kw)

    monkeypatch.setattr(ss, "run_harness", crash_on_review)
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV)
    monkeypatch.setattr(ss, "run_harness", real)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified", result
    assert len(roles(env, "implementer")) == 2  # step 1's implementation was not repeated
    assert rd.read_json(run / "steps/s1/a2/attempt.json")["resumed_from_checkpoint"]


def test_resume_needs_a_valid_workspace_authorization(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}], reviewer=[{"final_text": APPROVE}, *UNUSABLE])
    run = plan_and_approve(env, profile, auth, ENV_TEAM)
    assert run_session(run, out=Out(), environ=ENV_TEAM)["paused"]
    # The session authorization is embedded in the approval; make it stale by
    # changing the team (another reviewer model).
    config, _ = load_agent_config(run / rd.CONFIG_FILE)
    stale = dict(auth, subject=dict(auth["subject"], models=["something-else"]))
    approval = rd.read_json(run / rd.APPROVAL_FILE)
    approval["workspace_authorization"]["record"] = stale
    (run / rd.APPROVAL_FILE).write_text(json.dumps(approval), encoding="utf-8")
    with pytest.raises(AgentSessionRefused) as exc:
        run_session(run, out=Out(), environ=ENV_TEAM)
    assert exc.value.category == "workspace_authorization_invalid"
    assert not list(run.glob(f"{ss.RESUME_PREFIX}*.json"))  # refused before anything was recorded or sent


# -- unresolved questions (WS-A13) -------------------------------------------------------------


def test_a_skipped_question_stays_unresolved_and_must_be_confirmed_at_ok(env):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan(steps=False, questions=["Should mul() accept floats?"])])
    out = Out()
    # skip -> ok -> "n" (back to the plan) -> ok -> "y" (proceed with it unresolved)
    run = pl.plan_task(profile, REQ2.encode("utf-8"), ask=answers("skip", "ok", "n", "ok", "y"), out=out,
                       environ=ENV, workspace_authorization=auth)
    assert run is not None
    assert "UNRESOLVED QUESTIONS" in out.text and out.text.count("question(s) are still UNRESOLVED") == 2
    task = (run / rd.TASK_FILE).read_text(encoding="utf-8")
    assert "UNRESOLVED questions" in task and "Should mul() accept floats?" in task
    planning = rd.read_json(run / pl.RUN_PLANNING_REF)
    scope = json.loads((type(run)(planning["planning_dir"]) / pl.SCOPE_FILE).read_text(encoding="utf-8"))
    assert scope["effective"]["unresolved_questions"] == ["Should mul() accept floats?"]


def test_answering_an_unresolved_question_later_resolves_it(env):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan(steps=False, questions=["Floats too?"]), steps_plan(steps=False)])
    run = pl.plan_task(profile, REQ2.encode("utf-8"), ask=answers("skip", "answer Ints only.", "ok"), out=Out(),
                       environ=ENV, workspace_authorization=auth)
    task = (run / rd.TASK_FILE).read_text(encoding="utf-8")
    assert "UNRESOLVED" not in task and "Ints only." in task
    assert "Ints only." in roles(env, "planner")[1]["stdin"]


def test_an_interrupted_single_step_workspace_run_resumes_from_its_verified_candidate(env, monkeypatch):
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan(steps=False)], implementer=[{"writes": dict(STEP1, **STEP2)}],
                 reviewer=[{"final_text": APPROVE}])
    run = plan_and_approve(env, profile, auth, ENV)
    real = ss.run_harness

    def crash_on_review(ctx, **kw):
        if kw["role"] == "reviewer":
            raise KeyboardInterrupt
        return real(ctx, **kw)

    monkeypatch.setattr(ss, "run_harness", crash_on_review)
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV)
    monkeypatch.setattr(ss, "run_harness", real)
    assert ss.resumable(run) and "resume:" in status_text(run)
    out = Out()
    result = run_session(run, out=out, environ=ENV)
    assert result["status"] == "verified" and result["acceptable"], result
    assert "Resuming from the recorded verified candidate" in out.text
    assert len(roles(env, "implementer")) == 1  # the implementation was not repeated
    assert [v["label"] for v in result["verifications"]] == ["r1", "x1-r2"]
    assert result["review"]["review_file"].startswith("resumed-1/")
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_SUB_MUL


def test_a_run_without_resume_records_is_not_resumable(env):
    # A resume needs the run context a Workspace Mode run records when it starts (released runs have none).
    from ai_dev_orchestrator.agent.session import resumable
    profile, auth = single_auth(env)
    env.scenario(planner=[steps_plan(steps=False)], implementer=[{"writes": dict(STEP1, **STEP2)}],
                 reviewer=[{"final_text": APPROVE}])
    run = plan_and_approve(env, profile, auth, ENV)
    (run / rd.RUN_STARTED_FILE).write_text("{}", encoding="utf-8")  # started, never finished, no run context
    assert not resumable(run)
    with pytest.raises(AgentSessionRefused) as exc:
        run_session(run, out=Out(), environ=ENV)
    assert exc.value.category == "not_resumable"
