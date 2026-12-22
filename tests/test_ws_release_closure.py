"""Daily Beta release closure (R-BETA-1, R-BETA-2, R-BETA-3) -- offline.

Lifecycle regressions for the three findings of the independent review. Each
one goes through the real planning, launch, verification, review, acceptance,
review-only and resume paths with the scripted fake Pi, on a dirty synthetic
Git workspace under tmp_path. No model, no socket, no real project.

- R-BETA-1: an incomplete team review is never a completed review; only the
  missing reviewers run again; accepting anyway is a separate, recorded override.
- R-BETA-2: the destination a review-only session shows, asks consent for,
  freezes and uses is one and the same (endpoint, model).
- R-BETA-3: a Tester's test keeps its original bytes for the whole task.
"""

from __future__ import annotations

import json
import subprocess

import pytest
import yaml
from typer.testing import CliRunner

from ai_dev_orchestrator.agent import commands as cm
from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent import session as ss
from ai_dev_orchestrator.agent.config import load_agent_config
from ai_dev_orchestrator.agent.review_session import approve_review, render_review_plan, run_review_session, start_review
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused, accept_session, approve_session, approve_session_by_authorization, run_session, status_text,
)
from ai_dev_orchestrator.cli import app

from test_ws1_workspace_mode import (  # noqa: F401 - fixtures and helpers
    APPROVE, ENV, GUARD, NODE, OPS, OPS_SUB, REQ, Out, _roots, answers, env, plan_reply, session_auth,
)
from test_ws_team import (  # noqa: F401
    CHANGES, ENV_TEAM, EP_A, GOOD, KEY_A, PLAN, run_team, team_auth, team_profile,
)
from test_ws_steps import STEP1, STEP2, steps_plan
from test_ws_tester import pytest_profile

UNUSABLE = [{"final_text": "not json"}, {"final_text": "still not json"}]  # both attempts of one review


def launches(env, role):
    out = []
    for o in env.observations():
        if o["role"] == role:
            provider = next(iter(json.loads(o["models_json"])["providers"].values()))
            out.append((provider["baseUrl"], provider["models"][0]["id"], o["key_value"]))
    return out


def files_of(run):
    return {p.relative_to(run).as_posix(): p.read_bytes() for p in run.rglob("*")
            if p.is_file() and "reviews" not in p.relative_to(run).parts}


ALPHA = ("https://alpha.example.invalid:443/v1", "minimax-m3", KEY_A)
BETA = ("http://10.9.8.7:4000", "shared-model", "no_api_key")


# == R-BETA-1: an incomplete team review ======================================================


def incomplete_run(env, *, r1=({"final_text": APPROVE},), r2=tuple(UNUSABLE), **kw):
    """A verified candidate whose team review is incomplete, with nobody at the
    terminal to retry it during the run (agent-run)."""
    profile, _ = team_profile(env, **kw)
    auth = team_auth(profile)
    run, result = run_team(env, profile, auth, planner=[PLAN], implementer=[{"writes": GOOD}], reviewer=[*r1, *r2])
    assert result["status"] == "verified" and result["review"]["status"] == "incomplete", result["review"]
    return profile, run


def test_r1_plain_accept_is_not_offered_for_an_incomplete_team_review(env):
    _, run = incomplete_run(env)
    out = Out()
    assert accept_session(run, ask=answers("accept", "cancel"), out=out) == "cancelled"
    assert not (run / rd.DECISION_FILE).exists()
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS  # nothing applied
    assert "INCOMPLETE" in out.text and "R2 shared-model @ beta" in out.text
    assert "1 of 2 required" in out.text


def test_r1_override_is_labelled_separately_confirmed_and_recorded(env):
    _, run = incomplete_run(env)
    out = Out()
    # A bare choice is not enough: declining the confirmation goes back, nothing recorded.
    assert accept_session(run, ask=answers("accept-incomplete-review", "n", "cancel"), out=out) == "cancelled"
    assert not (run / rd.DECISION_FILE).exists()
    assert "REQUIRED REVIEW MISSING" in out.text
    assert accept_session(run, ask=answers("accept-incomplete-review", "y"), out=out) == "accept"
    d = rd.read_json(run / rd.DECISION_FILE)
    assert d["valid_reviews"] == 0 and d["typed"] == "accept-incomplete-review"
    rc = d["review_completeness"]
    assert rc["complete"] is False and rc["gate"] == "incomplete"
    assert [(r["label"], r["status"], r["verdict"]) for r in rc["required"]] == [
        ("R1 minimax-m3 @ alpha", "valid", "approve"), ("R2 shared-model @ beta", "unavailable", None)]
    assert rc["missing"] == ["R2 shared-model @ beta"]
    assert d["incomplete_review_override"]["confirmed"] == "yes_no"
    assert d["incomplete_review_override"]["missing"] == rc["missing"]
    assert rd.derive_stage(run) == "accepted_applied_verified"
    # The merged evidence is kept, marked incomplete, in the decided subject.
    assert d["subject"]["reviews"][0]["status"] == "incomplete"


def cli(monkeypatch, run, typed, environ=ENV_TEAM):
    monkeypatch.setattr(cm, "_require_terminal", lambda: None)
    for k in ("AIDO_LITELLM_BASE_URL", "AIDO_LITELLM_API_KEY", "AIDO_EP_ALPHA_KEY"):
        monkeypatch.delenv(k, raising=False)
    for k, v in environ.items():
        monkeypatch.setenv(k, v)
    res = CliRunner().invoke(app, ["agent-do", "--run-dir", str(run), "--transmit-approved-source", "--real-agent"],
                             input="".join(a + "\n" for a in typed))
    if res.exception is not None and not isinstance(res.exception, SystemExit):
        raise res.exception
    return res


def test_r1_agent_do_recovers_only_the_missing_reviewer_then_accepts_normally(env, monkeypatch):
    _, run = incomplete_run(env)
    before = files_of(run)
    env.scenario(reviewer=[{"final_text": APPROVE}])
    # review -> its own approval (transmit; beta is plaintext http) -> the final decision again.
    res = cli(monkeypatch, run, ["review", "approve", "transmit", "plaintext", "accept"])
    assert res.exit_code == 0, res.output
    assert launches(env, "implementer") == [] and launches(env, "planner") == []
    assert launches(env, "reviewer") == [BETA]  # R1's valid review was kept, only R2 ran
    d = rd.read_json(run / rd.DECISION_FILE)
    rc = d["review_completeness"]
    assert rc["complete"] is True and rc["gate"] == "all_required_approved" and rc["missing"] == []
    assert [r["source"] for r in rc["required"]][0] == "session" and rc["required"][1]["source"].startswith("review-only ")
    assert "incomplete_review_override" not in d and d["typed"] == "accept"
    after = files_of(run)
    assert {k: after[k] for k in before} == before  # the run's own records were never modified
    # Both reviews are of one candidate.
    review = next((run / rd.REVIEWS_DIR).iterdir())
    assert rd.read_json(review / rd.REVIEW_PLAN_FILE)["subject"]["candidate"] == d["subject"]["candidate"]


def test_r1_a_recovered_dissent_is_complete_but_never_reported_as_approval(env, monkeypatch):
    _, run = incomplete_run(env)
    env.scenario(reviewer=[{"final_text": CHANGES}])
    res = cli(monkeypatch, run, ["review", "approve", "transmit", "plaintext", "reject"])
    assert "changes_requested" in res.output
    rc = rd.read_json(run / rd.DECISION_FILE)["review_completeness"]
    assert rc["complete"] is True and rc["gate"] == "changes_requested"


def test_r1_two_missing_reviewers_are_recovered_one_by_one(env, monkeypatch):
    _, run = incomplete_run(env, r1=UNUSABLE)
    env.scenario(reviewer=[{"final_text": APPROVE}])
    res = cli(monkeypatch, run, ["review", "approve", "transmit", "approve", "transmit", "plaintext", "accept"])
    assert res.exit_code == 0, res.output
    assert launches(env, "reviewer") == [ALPHA, BETA]
    assert rd.read_json(run / rd.DECISION_FILE)["review_completeness"]["complete"] is True


def test_r1_a_valid_advisory_review_never_stands_in_for_the_missing_required_one(env):
    _, run = incomplete_run(env, r1=UNUSABLE, r2=({"final_text": APPROVE},), advisory=True)
    out = Out()
    assert accept_session(run, ask=answers("accept", "cancel"), out=out) == "cancelled"
    assert "0 of 1 required" in out.text


def test_r1_a_changed_candidate_never_inherits_the_reviews(env):
    _, run = incomplete_run(env)
    review = start_review(run, run_reviewer=1)
    plan = rd.read_json(review / rd.REVIEW_PLAN_FILE)
    (run / "candidate" / "calc" / "ops.py").write_text(OPS, encoding="utf-8", newline="")
    with pytest.raises(AgentSessionRefused) as err:
        approve_review(review, ask=answers(), out=Out(), environ=ENV_TEAM)
    assert err.value.category == "candidate_changed" and plan["subject"]["candidate"]
    with pytest.raises(AgentSessionRefused):
        accept_session(run, ask=answers(), out=Out())


def test_r1_single_reviewer_workspace_recovers_its_own_reviewer_without_a_project(env, monkeypatch):
    profile = env.write_profile()
    auth = session_auth(profile)
    env.scenario(planner=[PLAN], implementer=[{"writes": GOOD}], reviewer=UNUSABLE)
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV, workspace_authorization=auth)
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    assert run_session(run, out=Out(), environ=ENV)["review"]["status"] == "unavailable"
    env.scenario(reviewer=[{"final_text": APPROVE}])
    res = cli(monkeypatch, run, ["review", "approve", "transmit", "accept"], environ=ENV)
    assert res.exit_code == 0, res.output
    assert rd.read_json(run / rd.DECISION_FILE)["review_completeness"]["complete"] is True


def test_r1_status_and_hint_name_the_missing_reviewer_and_need_no_project(env):
    _, run = incomplete_run(env)
    text = status_text(run)
    assert "INCOMPLETE" in text and "R2 shared-model @ beta" in text and "--project" not in text
    assert "--project" not in cm._review_recovery_hint(run)


def test_r1_multi_step_gate_is_intact_and_a_resume_at_integration_stays_complete(env, monkeypatch):
    """Two required reviewers, two steps: an incomplete step pauses the run (no
    result, nothing to accept); once every step is approved, a resume that only
    has the integration check left is still a completely reviewed task."""
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    ok = {"final_text": APPROVE}
    env.scenario(planner=[steps_plan()], implementer=[{"writes": STEP1}, {"writes": STEP2}], reviewer=[ok, *UNUSABLE])
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV_TEAM, workspace_authorization=auth)
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV_TEAM)
    run_session(run, out=Out(), environ=ENV_TEAM)
    assert rd.derive_stage(run) == "run_incomplete" and not (run / rd.RESULT_FILE).exists()
    with pytest.raises(AgentSessionRefused):
        accept_session(run, ask=answers("accept"), out=Out())
    env.scenario(implementer=[{"writes": STEP2}], reviewer=[ok])
    real = ss.verify_candidate

    def interrupted(*a, **kw):
        if str(kw.get("label", "")).startswith("integration") or any(str(x).startswith("integration") for x in a):
            raise KeyboardInterrupt
        return real(*a, **kw)

    monkeypatch.setattr(ss, "verify_candidate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV_TEAM)
    monkeypatch.setattr(ss, "verify_candidate", real)
    assert rd.derive_stage(run) == "run_incomplete"
    result = run_session(run, out=Out(), environ=ENV_TEAM)
    assert result["status"] == "verified", result.get("stop_reason")
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    d = rd.read_json(run / rd.DECISION_FILE)
    assert d["review_completeness"]["complete"] is True and d["review_completeness"]["gate"] == "all_required_approved"
    assert d["valid_reviews"] == 1


# == R-BETA-2: the destination of a review-only session ========================================


def three_endpoints(env, reviewers, *, default=None):
    """Default provider https llm.example.invalid; alpha https; beta plaintext."""
    path, base = team_profile(env)
    if default is not None:
        base["provider"] = {"kind": "litellm", "endpoint": default, "allow_insecure_http": True}
    base["reviewer"], base["additional_reviewers"] = reviewers(base["reviewer"])
    path.write_text(yaml.safe_dump(base), encoding="utf-8")
    return path, base


def finished(env, path, reviewer_steps):
    auth = team_auth(path)
    run, result = run_team(env, path, auth, planner=[PLAN], implementer=[{"writes": GOOD}], reviewer=reviewer_steps)
    assert result["status"] == "verified"
    return run


def test_r2_shown_frozen_consented_and_used_destination_are_the_reviewers_own(env):
    """The default endpoint is PLAINTEXT and unused; the reviewer is on https alpha."""
    path, _ = three_endpoints(env, lambda r: (dict(r, endpoint="alpha"), []),
                              default={"scheme": "http", "host": "default.example.invalid", "port": 80, "base_path": ""})
    run = finished(env, path, UNUSABLE)
    env.scenario(reviewer=[{"final_text": APPROVE}])
    review = start_review(run, project_path=path)
    plan = rd.read_json(review / rd.REVIEW_PLAN_FILE)
    assert plan["provider"]["endpoint"] == {**EP_A, "transport_tls": True}
    assert plan["reviewer"]["endpoint_id"] == "alpha"
    out = Out()
    only_reviewer_env = {"AIDO_EP_ALPHA_KEY": KEY_A}  # nothing else is needed, or read
    # https: no plaintext question is asked.
    assert approve_review(review, ask=answers("approve", "transmit"), out=out, environ=only_reviewer_env) == "approve"
    assert "ENDPOINT  https://alpha.example.invalid:443/v1" in out.text and "minimax-m3 at alpha.example.invalid" in out.text
    assert "default.example.invalid" not in out.text and "AIDO_LITELLM_BASE_URL" not in out.text
    approval = rd.read_json(review / rd.REVIEW_APPROVAL_FILE)
    assert approval["destination"] == {"endpoint_id": "alpha", "endpoint": {**EP_A, "transport_tls": True}, "model": "minimax-m3"}
    res = run_review_session(review, out=Out(), environ=only_reviewer_env)
    assert res["status"] == "reviewed" and launches(env, "reviewer") == [ALPHA]


def test_r2_a_plaintext_reviewer_behind_an_https_default_needs_its_own_acknowledgement(env):
    path, _ = three_endpoints(env, lambda r: (dict(r, endpoint="beta", model="shared-model"), []))
    run = finished(env, path, UNUSABLE)
    env.scenario(reviewer=[{"final_text": APPROVE}])
    review = start_review(run, project_path=path)
    out = Out()
    assert approve_review(review, ask=answers("approve", "transmit", "n"), out=out, environ={}) == "cancelled"
    assert "http://10.9.8.7:4000   NOT TLS-ENCRYPTED" in out.text and "10.9.8.7 is http, NOT TLS-ENCRYPTED" in out.text
    assert not (review / rd.REVIEW_APPROVAL_FILE).exists()
    assert approve_review(review, ask=answers("approve", "transmit", "plaintext"), out=out, environ={}) == "approve"
    assert rd.read_json(review / rd.REVIEW_APPROVAL_FILE)["plaintext_acknowledged"] is True
    run_review_session(review, out=Out(), environ={})
    assert launches(env, "reviewer") == [BETA]


def same_model_twice(r):
    return dict(r, endpoint="alpha"), [dict(r, endpoint="beta")]  # minimax-m3 at both


def test_r2_the_same_model_on_two_endpoints_is_two_reviewers(env, monkeypatch):
    path, _ = three_endpoints(env, same_model_twice)
    run = finished(env, path, [{"final_text": APPROVE}, *UNUSABLE])
    env.scenario(reviewer=[{"final_text": APPROVE}])
    # Another review by minimax-m3 @ alpha does not complete minimax-m3 @ beta.
    review = start_review(run, project_path=path)
    approve_review(review, ask=answers("approve", "transmit"), out=Out(), environ=ENV_TEAM)
    run_review_session(review, out=Out(), environ=ENV_TEAM)
    out = Out()
    assert accept_session(run, ask=answers("accept", "cancel"), out=out) == "cancelled"
    assert "R2 minimax-m3 @ beta" in out.text
    # The recovery goes to beta, and only then is the review complete.
    res = cli(monkeypatch, run, ["review", "approve", "transmit", "plaintext", "accept"])
    assert res.exit_code == 0, res.output
    assert launches(env, "reviewer") == [ALPHA, ("http://10.9.8.7:4000", "minimax-m3", "no_api_key")]


def test_r2_a_project_whose_endpoint_changed_is_refused_not_silently_rerouted(env):
    path, base = three_endpoints(env, lambda r: (dict(r, endpoint="alpha"), []))
    run = finished(env, path, UNUSABLE)
    base["endpoints"]["alpha"]["endpoint"] = dict(EP_A, host="moved.example.invalid")
    path.write_text(yaml.safe_dump(base), encoding="utf-8")
    with pytest.raises(AgentSessionRefused) as err:
        start_review(run, project_path=path)
    assert err.value.category == "reviewer_endpoint_differs_from_run"


def test_r2_a_provider_the_reviewer_does_not_use_is_refused(env, tmp_path):
    path, base = three_endpoints(env, lambda r: (dict(r, endpoint="alpha"), []))
    run = finished(env, path, UNUSABLE)
    cfg = tmp_path / "review.yaml"
    cfg.write_text(yaml.safe_dump({"schema": "aido-agent-review-config.v1", "reviewer": base["reviewer"],
                                   "provider": base["provider"]}), encoding="utf-8")
    with pytest.raises(AgentSessionRefused) as err:
        start_review(run, cfg)
    assert err.value.category == "review_config_invalid" and "provider" in str(err.value)


def test_r2_a_plan_showing_another_destination_is_refused_before_approval_and_before_sending(env):
    """A plan written by the held candidate showed the default endpoint while
    the request went to the reviewer's: such a plan can no longer be approved or run."""
    path, _ = three_endpoints(env, lambda r: (dict(r, endpoint="alpha"), []))
    run = finished(env, path, UNUSABLE)
    review = start_review(run, project_path=path)
    plan_file = review / rd.REVIEW_PLAN_FILE
    good = plan_file.read_bytes()
    plan = json.loads(good)
    plan["provider"]["endpoint"] = {"scheme": "https", "host": "llm.example.invalid", "port": 8443, "base_path": "/v1",
                                    "transport_tls": True}
    plan["reviewer"].pop("endpoint_id", None)
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    env.scenario(reviewer=[{"final_text": APPROVE}])
    with pytest.raises(AgentSessionRefused) as err:
        approve_review(review, ask=answers("approve", "transmit"), out=Out(), environ=ENV_TEAM)
    assert err.value.category == "review_destination_mismatch"
    rd.write_json_once(review / rd.REVIEW_APPROVAL_FILE, {
        "review_plan_sha256": rd.review_plan_sha256(review), "decision": "approve", "approved_at": rd.iso(rd.utc_now())})
    with pytest.raises(AgentSessionRefused) as err:
        run_review_session(review, out=Out(), environ=ENV_TEAM)
    assert err.value.category == "review_destination_mismatch" and launches(env, "reviewer") == []


def test_r2_interactive_session_approval_names_every_team_destination(env):
    """agent-approve on a team run: the same defect in the session's own consent."""
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    env.scenario(planner=[PLAN])
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV_TEAM,
                       workspace_authorization=auth)
    out = Out()
    # beta (the implementer's endpoint) is plaintext although the default endpoint is https.
    assert approve_session(run, ask=answers("approve", "transmit", "n"), out=out, environ=ENV_TEAM) == "cancelled"
    consent = out.text.split("SOURCE TRANSMISSION: repository source will be sent to")[1]
    for part in ("qwen3.8-27b at 10.9.8.7", "minimax-m3 at alpha.example.invalid", "shared-model at 10.9.8.7"):
        assert part in consent
    assert "llm.example.invalid" not in consent


# == R-BETA-3: Tester tests across steps =======================================================

T1 = "tests/test_tester_sub.py"
T2 = "tests/test_tester_mul.py"
T1_TEXT = "from calc import ops\n\n\ndef test_sub_from_the_tester():\n    assert ops.sub(7, 2) == 5\n"
T2_TEXT = "from calc import ops\n\n\ndef test_mul_from_the_tester():\n    assert ops.mul(7, 2) == 14\n"
WEAK = "def test_sub_from_the_tester():\n    assert True\n"
OPS_SUB_MUL = OPS_SUB + "\n\ndef mul(a, b):\n    return a * b\n"
OPS_MUL_ONLY = OPS + "\n\ndef mul(a, b):\n    return a * b\n"
P_SUB = "from calc import ops\n\n\ndef test_sub():\n    assert ops.sub(5, 3) == 2\n"
P_MUL = "from calc import ops\n\n\ndef test_mul():\n    assert ops.mul(4, 3) == 12\n"
S1 = {"writes": {"calc/ops.py": OPS_SUB, "tests/test_sub.py": P_SUB}}
S2 = {"writes": {"calc/ops.py": OPS_SUB_MUL, "tests/test_mul.py": P_MUL}}
TESTER = [{"writes": {T1: T1_TEXT}}, {"writes": {T2: T2_TEXT}}]


def two_step_plan():
    text = plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py", "tests/test_mul.py"],
                      targets=["tests/test_sub.py", "tests/test_mul.py"])
    body = json.loads(text.split(pl.pr.PLAN_BEGIN)[1].split(pl.pr.PLAN_END)[0])
    body["steps"] = [
        {"title": "Add sub()", "goal": "sub(a, b).", "files": ["calc/ops.py", "tests/test_sub.py"],
         "verification_targets": ["tests/test_sub.py"]},
        {"title": "Add mul()", "goal": "mul(a, b).", "files": ["calc/ops.py", "tests/test_mul.py"],
         "verification_targets": ["tests/test_mul.py"]},
    ]
    return {"final_text": f"Planned.\n{pl.pr.PLAN_BEGIN}\n{json.dumps(body)}\n{pl.pr.PLAN_END}\n"}


def start_two_steps(env, *, implementer, reviewer=None, tester=TESTER, correction=None):
    profile = pytest_profile(env, correction=correction or {"max_rounds": 1, "on_review": "auto"})
    auth = session_auth(profile)
    env.scenario(planner=[two_step_plan()], tester=tester, implementer=implementer,
                 reviewer=reviewer or [{"final_text": APPROVE}])
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV, workspace_authorization=auth)
    assert run is not None
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    return run


def test_r3_every_testers_tests_keep_their_bytes_and_join_every_later_check(env):
    run = start_two_steps(env, implementer=[S1, S2])
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified", result.get("stop_reason")
    assert sorted(result["tester_files"]) == [T2, T1]
    by_label = {v["label"]: v["argv"] for v in result["verifications"]}
    assert T1 in by_label["s1-a1-r1"] and T2 not in by_label["s1-a1-r1"]
    assert T1 in by_label["s2-a1-r1"] and T2 in by_label["s2-a1-r1"]  # step 1's test also runs in step 2
    assert T1 in by_label["integration-1"] and T2 in by_label["integration-1"]
    # Step 2's implementer is told about both, and its guard policy refuses to write either.
    imp2 = [o for o in env.observations() if o["role"] == "implementer"][1]["stdin"]
    assert T1 in imp2 and T2 in imp2
    policy = rd.read_json(run / "steps/s2/a1/rounds/r1-implementer/guard-policy.json")
    assert {T1, T2} <= set(policy["create_protected_paths"])
    assert accept_session(run, ask=answers("accept"), out=Out()) == "accept"
    assert (env.repo / T1).read_text(encoding="utf-8") == T1_TEXT and (env.repo / T2).read_text(encoding="utf-8") == T2_TEXT


@pytest.mark.parametrize("tamper", [
    {"writes": {**S2["writes"], T1: WEAK}},                       # weakened with the file tool
    {"writes": S2["writes"], "generate": {T1: WEAK}},             # replaced by a command
    {"writes": S2["writes"], "deletes": [T1]},                    # removed by a command
    {"writes": {**S2["writes"], "calc/ops.py": OPS_MUL_ONLY, T1: WEAK}},  # weakened to hide a regression
], ids=["weakened", "replaced", "removed", "weakened-to-hide-a-regression"])
def test_r3_a_later_implementer_cannot_weaken_replace_or_remove_an_earlier_testers_test(env, tamper):
    run = start_two_steps(env, implementer=[S1, tamper])
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "step_not_approved" and not result["acceptable"]
    assert result["stopped_at_step"] == 2 and result["stop_reason"] == "tester_tests_modified"
    assert rd.derive_stage(run) == "failed"  # nothing is offered for acceptance


def test_r3_a_review_correction_in_a_later_step_cannot_weaken_it_either(env):
    run = start_two_steps(env, implementer=[S1, S2, {"writes": {T1: WEAK}, "final_text": "Relaxed a test."}],
                     reviewer=[{"final_text": APPROVE}, {"final_text": CHANGES}])
    result = run_session(run, out=Out(), environ=ENV)
    assert not result["acceptable"] and result["stopped_at_step"] == 2
    assert len([o for o in env.observations() if o["role"] == "reviewer"]) == 2  # the weakened candidate was never reviewed


def test_r3_a_single_step_correction_that_weakens_a_testers_test_fails_the_run(env):
    """Fails closed: the run does not fall back to the reviewed candidate."""
    profile = pytest_profile(env, correction={"max_rounds": 1, "on_review": "auto"})
    auth = session_auth(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests/test_ops.py"])}],
                 tester=TESTER, implementer=[S1, {"writes": {T1: WEAK}}], reviewer=[{"final_text": CHANGES}])
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV, workspace_authorization=auth)
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "tester_tests_modified" and not result["acceptable"] and result["candidate"] is None


def test_r3_a_later_tester_cannot_rewrite_an_earlier_testers_test(env):
    run = start_two_steps(env, implementer=[S1, S2], tester=[TESTER[0], {"writes": {T1: WEAK, T2: T2_TEXT}}])
    result = run_session(run, out=Out(), environ=ENV)
    assert not result["acceptable"] and result["stop_reason"] == "tester_scope_violation"


def crash_when(monkeypatch, role, nth):
    real, seen = ss.run_harness, {"n": 0}

    def wrapped(ctx, **kw):
        if kw["role"] == role:
            seen["n"] += 1
            if seen["n"] == nth:
                raise KeyboardInterrupt
        return real(ctx, **kw)

    monkeypatch.setattr(ss, "run_harness", wrapped)
    return lambda: monkeypatch.setattr(ss, "run_harness", real)


def test_r3_protection_survives_a_resume_into_the_later_step(env, monkeypatch):
    run = start_two_steps(env, implementer=[S1, {"writes": {**S2["writes"], T1: WEAK}}])
    restore = crash_when(monkeypatch, "tester", 2)  # interrupted right after step 1 was approved
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV)
    restore()
    result = run_session(run, out=Out(), environ=ENV)
    assert result["stop_reason"] == "tester_tests_modified" and not result["acceptable"]


def test_r3_protection_survives_a_checkpoint_resume_and_its_correction(env, monkeypatch):
    run = start_two_steps(env, implementer=[S1, S2, {"writes": {T1: WEAK, T2: T2_TEXT}}],
                     reviewer=[{"final_text": APPROVE}, {"final_text": CHANGES}])
    restore = crash_when(monkeypatch, "reviewer", 2)  # step 2's candidate is checkpointed, its review interrupted
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV)
    restore()
    result = run_session(run, out=Out(), environ=ENV)
    assert not result["acceptable"] and result["stopped_at_step"] == 2
    resumed = [v for v in result["verifications"] if v["label"].startswith("s2-a2-")]
    assert len(resumed) == 1 and T1 in resumed[0]["argv"] and T2 in resumed[0]["argv"]


def test_r3_an_interrupted_implementation_keeps_the_testers_original_test(env, monkeypatch):
    other = {"writes": {T2: "def test_mul_from_the_tester():\n    assert True\n"}}
    run = start_two_steps(env, implementer=[S1, S2], tester=[*TESTER, other])
    restore = crash_when(monkeypatch, "implementer", 2)  # after step 2's Tester, before any candidate
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV)
    restore()
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified", result.get("stop_reason")
    assert len([o for o in env.observations() if o["role"] == "tester"]) == 2  # not written a second time
    assert (run / "candidate" / T2).read_text(encoding="utf-8") == T2_TEXT


def test_r3_a_recorded_test_that_no_longer_matches_refuses_resume_and_acceptance(env, monkeypatch):
    run = start_two_steps(env, implementer=[S1, S2])
    restore = crash_when(monkeypatch, "tester", 2)
    with pytest.raises(KeyboardInterrupt):
        run_session(run, out=Out(), environ=ENV)
    restore()
    step = run / "steps" / "s1" / "step-result.json"
    record = json.loads(step.read_text(encoding="utf-8"))
    weak = WEAK.encode("utf-8")
    record["posts"][T1] = rd.sha256_hex(weak)  # the approved candidate now carries other bytes than the Tester's
    (run / "steps" / "s1" / "candidate" / T1).write_bytes(weak)
    step.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(AgentSessionRefused) as err:
        run_session(run, out=Out(), environ=ENV)
    assert err.value.category == "tester_tests_changed"


def test_r3_acceptance_and_review_only_recheck_and_rerun_the_testers_tests(env):
    run = start_two_steps(env, implementer=[S1, S2])
    run_session(run, out=Out(), environ=ENV)
    profile = ss.load_agent_config(run / rd.CONFIG_FILE)[0]
    assert profile.tester is not None
    review = start_review(run, run_reviewer=0)
    plan = rd.read_json(review / rd.REVIEW_PLAN_FILE)
    assert T1 in render_review_plan(plan)
    env.scenario(reviewer=[{"final_text": APPROVE}])
    approve_review(review, ask=answers("approve", "transmit"), out=Out(), environ=ENV)
    argv = run_review_session(review, out=Out(), environ=ENV)["verification"]["argv"]
    assert T1 in argv and T2 in argv
    # A result whose candidate does not hold the Tester's original bytes is never offered.
    result = rd.read_json(run / rd.RESULT_FILE)
    result["tester_files"][T1] = "0" * 64
    (run / rd.RESULT_FILE).write_text(json.dumps(result), encoding="utf-8")
    with pytest.raises(AgentSessionRefused) as err:
        accept_session(run, ask=answers("accept"), out=Out())
    assert err.value.category == "tester_tests_changed"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_r3_the_real_guard_blocks_a_later_implementer_from_a_testers_test(env, tmp_path):
    run = start_two_steps(env, implementer=[S1, S2])
    run_session(run, out=Out(), environ=ENV)
    policy = rd.read_json(run / "steps/s2/a1/rounds/r1-implementer/guard-policy.json")
    root = tmp_path / "copy"
    (root / "tests").mkdir(parents=True)
    (root / T1).write_text(T1_TEXT, encoding="utf-8")
    policy.update(workspace_root=str(root), audit_log_path=str(tmp_path / "a.jsonl"))
    driver = tmp_path / "d.mjs"
    driver.write_text(
        "import { pathToFileURL } from 'node:url';\n"
        "const [g, p, c] = process.argv.slice(2);\n"
        "const { Guard } = await import(pathToFileURL(g).href);\n"
        "const guard = new Guard(JSON.parse(p));\n"
        "console.log(JSON.stringify(JSON.parse(c).map((x) => { const d = guard.decide(x.tool, x.input, 'id'); "
        "return d === undefined ? 'allow' : 'block:' + d.reason; })));\n", encoding="utf-8")
    cases = [{"tool": "write", "input": {"path": T1}}, {"tool": "edit", "input": {"path": T1}},
             {"tool": "write", "input": {"path": T1.replace("test_t", "TEST_T")}},
             {"tool": "write", "input": {"path": "tests/test_mul.py"}}]
    proc = subprocess.run([NODE, str(driver), str(GUARD), json.dumps(policy), json.dumps(cases)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    d = json.loads(proc.stdout.strip().splitlines()[-1])
    assert all(x.startswith("block:") for x in d[:3]) and d[3] == "allow", d
