"""P1-DAILY-RELIABILITY: findings of the first real aido-self session -- offline.

- role budgets (turn budgets that ended productive read-only work);
- tool progress reporting (file content quoting a guard refusal was reported
  as BLOCKED; a genuine tool error had no reason);
- the min_args-aware command descriptions;
- implementer guidance against re-running unchanged tests;
- the shared interactive prompt helper and its use at the final decision;
- reviewer-only recovery of a verified candidate from a project profile.

Synthetic Git repositories under tmp_path and the scripted fake Pi, via the
P1-DAILY-1 fixtures. No model, no socket, no real project.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from ai_dev_orchestrator.agent import interaction as ix
from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import projects as pj
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.candidate import candidate_subject, load_candidate
from ai_dev_orchestrator.agent.config import load_agent_config
from ai_dev_orchestrator.agent.review_session import approve_review, render_review_plan, run_review_session, start_review
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session,
    command_descriptions,
    render_plan,
    run_session,
    start_session_text,
)
from test_p1_daily import (  # noqa: F401 - fixtures
    APPROVE,
    CREATE_STEP,
    ENV,
    _answers,
    _init,
    _lock_root,
    _run,
    env,
)

GUARD_LINE = "      return { block: true, reason: `AIDO policy: ${reason}`, terminate };"


class Out(list):
    def __call__(self, line):
        self.append(line)

    @property
    def text(self):
        return "\n".join(self)


# -- 1. role budgets --------------------------------------------------------------------


def test_new_profiles_get_role_budgets_that_fit_productive_sessions(env):
    config, _ = load_agent_config(_init(env))
    assert config.implementer.budgets.max_turns == 100 and config.reviewer.budgets.max_turns == 80
    cfg = pj.build_project_config(
        workspace=str(env.repo), python="C:/py.exe", test_runner="pytest", tests_dir="tests", editable=["calc/"],
        create=["tests/"], implementer="qwen3.8-27b", reviewer="minimax-m3", planner="minimax-m3",
        endpoint="https://llm.example.invalid:8443/v1", allow_insecure_http=False, node="C:/node.exe",
        pi_cli_js="C:/cli.js", tools_bin_dir=None, runs_root=str(env.tmp / "runs"), max_rounds=2, on_review="auto",
    )
    budgets = {role: cfg[role]["budgets"] for role in ("planner", "implementer", "reviewer")}
    assert {r: b["max_turns"] for r, b in budgets.items()} == {"planner": 80, "implementer": 100, "reviewer": 80}
    for b in budgets.values():
        # One tool call per turn (as observed) must not hit the tool budget first.
        assert b["max_tool_calls"] >= 2 * b["max_turns"]
        assert b["wall_clock_seconds"] > 0 and b["idle_timeout_seconds"] > 0
    assert budgets["planner"]["max_command_runs"] == 0 and budgets["reviewer"]["max_command_runs"] == 0


# -- 2. tool progress reporting ---------------------------------------------------------


def _end(tool, text, *, is_error=False, details=None):
    result = {"content": [{"type": "text", "text": text}]}
    if details is not None:
        result["details"] = details
    return {"type": "tool_execution_end", "toolName": tool, "isError": is_error, "result": result}


def test_reading_source_that_quotes_a_policy_refusal_is_not_blocked():
    state = {"turns": 1}
    # Both false positives of the first aido-self planner session.
    guard_read = _end("read", "// AIDO guard\n" + GUARD_LINE + "\n")
    test_read = _end("read", 'blocked = {"text": "AIDO policy: \'README.md\' is not one of the authorized editable files"}]}}')
    for event in (guard_read, test_read):
        assert ph.describe_event(event, state) is None
        assert ph.is_policy_refusal(event) is False
    # A command whose OUTPUT quotes a refusal reports its exit code, not a block.
    run = _end("aido_run_command", "command 'tests': exit code 0\nAIDO policy: x", details={"exitCode": 0})
    assert ph.describe_event(run, state) == "command result: exit 0 (observed)"


def test_genuine_refusals_and_failures_are_reported_distinctly():
    state = {"turns": 1}
    blocked = _end("write", "AIDO policy: 'README.md' is not one of the authorized editable files", is_error=True)
    assert ph.describe_event(blocked, state) == "tool write BLOCKED: AIDO policy: 'README.md' is not one of the authorized editable files"
    refused = _end("aido_run_command", "AIDO policy: command 'test_one': needs at least 1 target argument(s)",
                   details={"refused": True})
    assert ph.describe_event(refused, state).startswith("tool aido_run_command BLOCKED: AIDO policy: command 'test_one'")
    # The genuine grep failure of the same session, now with its reason.
    grep = _end("grep", "rg: regex parse error:\n    (?:- {cid}: {desc})\n          ^\nerror: repetition quantifier expects a valid decimal",
                is_error=True)
    line = ph.describe_event(grep, state)
    assert line.startswith("tool grep FAILED: rg: regex parse error:") and "repetition quantifier expects a valid decimal" in line
    assert ph.describe_event({"type": "tool_execution_end", "toolName": "read", "isError": True, "result": {}}, state) == (
        "tool read FAILED (the tool reported no reason)"
    )


def test_counters_separate_refusals_failures_and_repeats():
    state = {"events": 0, "turns": 0, "assistant": 0, "tools": {}, "tool_errors": 0, "refusals": 0, "blocked": 0,
             "calls_seen": {}, "repeats": 0, "last_tool": 0}
    start = {"type": "tool_execution_start", "toolName": "read", "args": {"path": "a.py"}}
    events = [
        start, _end("read", GUARD_LINE),
        start, _end("read", GUARD_LINE),
        {"type": "tool_execution_start", "toolName": "write", "args": {"path": "README.md"}},
        _end("write", "AIDO policy: not authorized", is_error=True),
        {"type": "tool_execution_start", "toolName": "grep", "args": {"pattern": "{x}"}},
        _end("grep", "rg: regex parse error", is_error=True),
    ]
    lines = []
    for e in events:
        ph._absorb(e, state)
        lines.append(ph.describe_event(e, state))
    assert state["tool_errors"] == 2 and state["refusals"] == 1 and state["repeats"] == 1
    assert lines[0] == "tool read a.py" and lines[2] == "tool read a.py  (identical to an earlier call; #2)"
    assert lines[1] is None and lines[3] is None


def test_session_summary_reports_blocked_failed_and_repeated_counts(env):
    step = {**CREATE_STEP, "blocked_writes": ["README.md"]}
    run, result, lines = _run(env, implementer=[step], reviewer=[{"final_text": APPROVE}])
    r = result["implementer_rounds"][0]
    assert r["blocked_tool_calls"] == 1 and r["failed_tool_calls"] == 0 and r["repeated_tool_calls"] == 0
    text = "\n".join(lines)
    assert "tool write BLOCKED: AIDO policy: not authorized" in text
    assert "(blocked 1, failed 0)" in text


# -- 4. duplicate verification guidance ------------------------------------------------


def test_implementer_is_told_not_to_rerun_unchanged_tests():
    assert "Never run" in pr.IMPLEMENTER_SYSTEM_APPEND and "no file changed" in pr.IMPLEMENTER_SYSTEM_APPEND
    task = pr.implementer_task_prompt(task_text="t", editable=["a.py"], command_ids={"tests": "x"}, verification_id="tests")
    assert "AIDO will independently run `tests`" in task and "Do not run `tests` just to" in task


# -- 6. command descriptions -----------------------------------------------------------


def test_min_args_is_stated_wherever_arguments_are_described(env):
    path = _init(env)
    config, _ = load_agent_config(path)
    zero = command_descriptions(config)["test_one"]
    p = config.commands["test_one"]
    # min_args == 0 (released v2 profiles): the released wording, byte for byte.
    assert zero == p.description + " (optional up to 10 args: dotted module/test ids under tests.; no args = the full command)" or (
        zero.startswith(p.description + " (optional up to ") and zero.endswith("; no args = the full command)")
    )
    v3 = _init(env, name="planned", planner="minimax-m3")  # a planning profile: test_one min_args = 1
    config3, _ = load_agent_config(v3)
    assert config3.commands["test_one"].parameters.min_args == 1
    one = command_descriptions(config3)["test_one"]
    assert "no args = the full command" not in one
    assert "(requires at least 1 and up to " in one and "at least 1 must be a target, not a flag; running it without one is refused" in one
    ok, lines = pj.check_project(v3, ENV)
    line = next(l for l in lines if "command test_one" in l)
    assert "agent must append at least 1 and up to" in line and "running it without one is refused" in line
    ok, lines = pj.check_project(path, ENV)
    assert "(agent may append up to " in next(l for l in lines if "command test_one" in l)
    run = start_session_text(v3, b"Add mean.\n")
    plan = rd.read_json(run / rd.PLAN_FILE)
    assert "the agent must append at least 1 and up to" in render_plan(plan, (run / rd.TASK_FILE).read_text(encoding="utf-8"))


# -- interactive helper ----------------------------------------------------------------


CHOICES = [
    ix.Choice("accept-without-review", "apply"),
    ix.Choice("review", "review first"),
    ix.Choice("reject", "discard"),
    ix.Choice("cancel", "later"),
]


def _ask(*values):
    return _answers(*values)


def test_helper_normalizes_case_whitespace_and_stray_quotes():
    out = Out()
    # The exact input that lost a real session: a stray trailing quote.
    assert ix.choose(_ask("accept-without-review'"), out, question="Q", choices=CHOICES).key == "accept-without-review"
    assert ix.choose(_ask("  'Accept-Without-Review'  "), out, question="Q", choices=CHOICES).key == "accept-without-review"
    assert ix.choose(_ask(" REJECT "), out, question="Q", choices=CHOICES).key == "reject"
    assert ix.choose(_ask(" 3 "), out, question="Q", choices=CHOICES).key == "reject"
    assert ix.normalize('  "Transmit"\t') == "transmit"


def test_helper_reprompts_on_invalid_and_empty_input_without_deciding():
    out = Out()
    answer = ix.choose(_ask("acept", "", "   ", "9", "acc", "reject"), out, question="Q", choices=CHOICES)
    assert answer.key == "reject" and answer.typed == "reject" and answer.via == "word"
    assert "'acept' is not one of the choices. Type a number from 1 to 4." in out.text
    assert out.text.count("Nothing entered; nothing was decided.") == 2
    # No prefix or typo matching: a partial word is not a choice.
    assert "'9' is not one of the choices." in out.text and "'acc' is not one of the choices." in out.text
    assert "1) accept-without-review" in out.text


def test_helper_numbers_select_any_choice_and_legacy_words_stay_aliases():
    for typed, key, via in (("1", "accept-without-review", "number"), ("2", "review", "number"),
                            ("accept-without-review", "accept-without-review", "word"), ("Cancel", "cancel", "word")):
        answer = ix.choose(_ask(typed), Out(), question="Q", choices=CHOICES)
        assert (answer.key, answer.via) == (key, via)
    # y/n only answer a menu that has a yes and a no choice.
    assert ix.choose(_ask("y", "4"), Out(), question="Q", choices=CHOICES).key == "cancel"


def test_helper_yes_no():
    for typed, key, via in (("y", "transmit", "yes_no"), (" YES ", "transmit", "yes_no"), ("transmit", "transmit", "word"),
                            ("N", "cancel", "yes_no"), ("no", "cancel", "yes_no"), ("cancel", "cancel", "word")):
        answer = ix.yes_no(_ask(typed), Out(), question="Q", yes_word="transmit", yes_label="send")
        assert (answer.key, answer.via) == (key, via), typed
    out = Out()
    # Empty input is never a yes (no default); "yep" is not y.
    answer = ix.yes_no(_ask("", "yep", "1", "y"), out, question="Q", yes_word="transmit", yes_label="send")
    assert answer.key == "transmit" and out.text.count("Type y or n.") == 3
    assert "y = send" in out.text and "n = cancel; nothing is recorded" in out.text


def test_helper_distinguishes_interruption_and_too_many_invalid_answers():
    def interrupt(_p):
        raise KeyboardInterrupt

    assert ix.choose(interrupt, Out(), question="Q", choices=CHOICES).key == ix.INTERRUPTED
    assert ix.choose(_ask(), Out(), question="Q", choices=CHOICES).key == ix.INTERRUPTED  # end of input
    assert ix.yes_no(interrupt, Out(), question="Q", yes_word="transmit", yes_label="send").key == ix.INTERRUPTED
    out = Out()
    answer = ix.choose(lambda _p: "nope", out, question="Q", choices=CHOICES)
    assert answer.key == ix.TOO_MANY_INVALID and not answer.decided and "Nothing was decided" in out.text
    # Without a limit (the scope prompt) only a choice or an interrupt ends it.
    answers = iter(["x"] * 25 + ["2"])
    assert ix.choose(lambda _p: next(answers), Out(), question="Q", choices=CHOICES, invalid_limit=None).key == "review"


# -- the final decision ----------------------------------------------------------------


def _unreviewed_run(env):
    run, result, _ = _run(env, implementer=[CREATE_STEP], reviewer=[{"stop": "error"}])
    assert result["status"] == "verified" and result["review"]["status"] != "valid"
    assert rd.derive_stage(run) == "awaiting_acceptance"
    return run


def test_incident_input_with_a_stray_quote_now_accepts_without_review(env):
    run = _unreviewed_run(env)
    out = Out()
    assert accept_session(run, ask=_answers("accept", "accept-without-review'", "y"), out=out) == "accept"
    assert "'accept' is not one of the choices." in out.text  # 'accept' alone is not enough without a review
    assert "NO INDEPENDENT REVIEW: no reviewer has checked this change. Apply it anyway?" in out.text
    decision = rd.read_json(run / rd.DECISION_FILE)
    assert decision["decision"] == "accept" and decision["typed"] == "accept-without-review" and decision["answer"] == "word"
    assert decision["without_review_confirmed"] == "yes_no"
    assert rd.derive_stage(run) == "accepted_applied_verified"


def test_acceptance_without_review_needs_a_separate_deliberate_confirmation(env):
    run = _unreviewed_run(env)
    out = Out()
    # 1 = accept-without-review; "n" goes back to the menu with nothing recorded;
    # an empty line and a stray word are asked again; then cancel.
    assert accept_session(run, ask=_answers("1", "n", "1", "", "sure", "n", "5"), out=out) == "cancelled"
    assert out.text.count("Not applied. Nothing was recorded.") == 2
    assert "'sure' is not y or n." in out.text
    assert rd.derive_stage(run) == "awaiting_acceptance" and not (run / rd.DECISION_FILE).exists()
    # Interrupting the confirmation records nothing either.
    assert accept_session(run, ask=_answers("1"), out=Out()) == "cancelled"
    assert not (run / rd.DECISION_FILE).exists()
    assert accept_session(run, ask=_answers("1", "yes"), out=Out()) == "accept"
    decision = rd.read_json(run / rd.DECISION_FILE)
    assert (decision["answer"], decision["without_review_confirmed"]) == ("number", "yes_no")


def test_interrupting_or_cancelling_the_final_decision_preserves_the_run(env):
    run = _unreviewed_run(env)
    before = sorted(p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_file())
    out = Out()
    assert accept_session(run, ask=_answers(), out=out) == "cancelled"  # end of input = interruption
    assert "Interrupted. Nothing was recorded; everything completed so far is kept." in out.text

    def ctrl_c(_p):
        raise KeyboardInterrupt

    assert accept_session(run, ask=ctrl_c, out=Out()) == "cancelled"
    assert accept_session(run, ask=_answers("4", "CANCEL"), out=Out()) == "cancelled"  # 4 = show, then cancel
    assert accept_session(run, ask=_answers("", "?", "5"), out=Out()) == "cancelled"  # invalid: asked again
    assert sorted(p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_file()) == before
    assert rd.derive_stage(run) == "awaiting_acceptance" and not (run / rd.DECISION_FILE).exists()
    assert accept_session(run, ask=_answers("3"), out=Out()) == "reject"  # 3 = reject, no second confirmation
    assert rd.read_json(run / rd.DECISION_FILE)["answer"] == "number"
    assert rd.derive_stage(run) == "rejected"


def test_review_option_is_offered_only_without_a_valid_review_and_records_nothing(env):
    run = _unreviewed_run(env)
    out = Out()
    assert accept_session(run, ask=_answers("2"), out=out) == "review_requested"
    assert "2) review" in out.text and not (run / rd.DECISION_FILE).exists()
    run2, result, _ = _run(env, implementer=[CREATE_STEP], reviewer=[{"final_text": APPROVE}])
    out = Out()
    assert accept_session(run2, ask=_answers("review", "4"), out=out) == "cancelled"
    assert "'review' is not one of the choices." in out.text and ") review" not in out.text
    # Reviewed: accept by number, with no second confirmation.
    assert accept_session(run2, ask=_answers("1"), out=Out()) == "accept"


# -- 5. reviewer-only recovery from the project profile --------------------------------


def _project_run(env, reviewer_steps):
    path = _init(env)
    env.scenario(implementer=[CREATE_STEP], reviewer=reviewer_steps)
    run = start_session_text(path, b"Add calc/stats.py with mean(values) and tests.\n")
    assert approve_session(run, ask=_answers("approve", "transmit"), out=lambda s: None, environ=ENV) == "approve"
    result = run_session(run, out=lambda s: None, environ=ENV)
    return path, run, result


def test_reviewer_only_recovery_uses_the_project_reviewer_and_binds_at_acceptance(env):
    path, run, result = _project_run(env, [{"stop": "error"}])
    assert result["review"]["status"] != "valid"
    impl_calls = [o for o in env.observations() if o["role"] == "implementer"]
    run_files = {p.relative_to(run).as_posix(): p.read_bytes() for p in run.rglob("*") if p.is_file()}
    subject = candidate_subject(load_candidate(run))
    env.scenario(reviewer=[{"final_text": APPROVE}])
    review = start_review(run, project_path=path, require_run_reviewer=True)
    plan = rd.read_json(review / rd.REVIEW_PLAN_FILE)
    assert plan["subject"] == subject  # bound to the exact verified candidate
    assert plan["review_config_source"]["kind"] == "project_profile"
    assert plan["reviewer"]["model"] == plan["run_reviewer_model"] == "qwen3.8-27b"
    assert plan["reviewer"]["budgets_per_attempt"]["max_turns"] == pj.REVIEWER_BUDGETS["max_turns"]
    assert "the reviewer role of project profile" in render_review_plan(plan)
    assert approve_review(review, ask=_answers("approve", "transmit"), out=lambda s: None, environ=ENV) == "approve"
    res = run_review_session(review, out=lambda s: None, environ=ENV)
    assert res["status"] == "reviewed" and res["implementer_invoked"] is False
    assert [o for o in env.observations() if o["role"] == "implementer"] == []  # the implementer never ran again
    assert len(impl_calls) == 1
    after = {p.relative_to(run).as_posix(): p.read_bytes() for p in run.rglob("*")
             if p.is_file() and "reviews" not in p.relative_to(run).parts}
    assert after == run_files  # the run's own records are untouched
    assert candidate_subject(load_candidate(run)) == subject  # the exact candidate, unchanged
    out = Out()
    assert accept_session(run, ask=_answers("accept"), out=out) == "accept"  # now reviewed: plain 'accept'
    assert ") review " not in out.text
    decision = rd.read_json(run / rd.DECISION_FILE)
    assert decision["valid_reviews"] == 1 and "without_review_confirmed" not in decision


def test_recovery_never_substitutes_a_different_reviewer_silently(env):
    path, run, _ = _project_run(env, [{"stop": "error"}])
    other = _init(env, name="other", reviewer="gpt-oss-20b")
    with pytest.raises(AgentSessionRefused) as info:
        start_review(run, project_path=other, require_run_reviewer=True)
    assert info.value.category == "reviewer_differs_from_run"
    assert not (run / rd.REVIEWS_DIR).exists() or not any((run / rd.REVIEWS_DIR).iterdir())
    # Chosen explicitly (agent-review-start --project), it is allowed and shown.
    review = start_review(run, project_path=other)
    plan = rd.read_json(review / rd.REVIEW_PLAN_FILE)
    assert "is NOT the run's configured reviewer (qwen3.8-27b)" in render_review_plan(plan)


def test_cli_review_start_takes_exactly_one_source_and_agent_do_resumes_a_run(env, monkeypatch):
    from typer.testing import CliRunner

    from ai_dev_orchestrator.agent import commands as cm
    from ai_dev_orchestrator.cli import app

    path, run, _ = _project_run(env, [{"stop": "error"}])
    runner = CliRunner()
    res = runner.invoke(app, ["agent-review-start", "--run-dir", str(run)])
    assert res.exit_code == 1 and "exactly one of --review-config or --project" in res.output
    res = runner.invoke(app, ["agent-review-start", "--run-dir", str(run), "--project", "calc"])
    assert res.exit_code == 0, res.output
    assert "review stage: awaiting_review_approval" in res.output
    res = runner.invoke(app, ["agent-do", "--run-dir", str(run), "--task", "x", "--transmit-approved-source", "--real-agent"])
    assert res.exit_code == 1 and "--run-dir continues an existing run" in res.output

    # agent-do --run-dir at the final decision: choose review, approve it, the
    # review runs, then accept -- in one terminal session.
    monkeypatch.setattr(cm, "_require_terminal", lambda: None)
    env.scenario(reviewer=[{"final_text": APPROVE}])
    typed = iter(["2", "approve", "transmit", "accept"])
    monkeypatch.setattr("builtins.input", lambda _p="": next(typed))
    monkeypatch.setenv("AIDO_LITELLM_BASE_URL", ENV["AIDO_LITELLM_BASE_URL"])
    monkeypatch.setenv("AIDO_LITELLM_API_KEY", ENV["AIDO_LITELLM_API_KEY"])
    res = runner.invoke(app, ["agent-do", "--run-dir", str(run), "--project", "calc", "--transmit-approved-source", "--real-agent"])
    assert res.exit_code == 0, res.output
    assert "Reviewer-only session created" in res.output and "stage: accepted_applied_verified" in res.output
    assert all(o["role"] != "implementer" for o in env.observations())


def test_agent_accept_points_to_the_recovery_when_review_is_chosen(env, monkeypatch):
    from typer.testing import CliRunner

    from ai_dev_orchestrator.agent import commands as cm
    from ai_dev_orchestrator.cli import app

    run = _unreviewed_run(env)
    monkeypatch.setattr(cm, "_require_terminal", lambda: None)
    monkeypatch.setattr("builtins.input", lambda _p="": "review")
    res = CliRunner().invoke(app, ["agent-accept", "--run-dir", str(run)])
    assert res.exit_code == 3
    assert f'agent-do --run-dir "{run}" --project <project>' in res.output
    assert rd.derive_stage(run) == "awaiting_acceptance"
