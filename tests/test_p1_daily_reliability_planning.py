"""P1-DAILY-RELIABILITY, planning side -- offline.

Narrative entry limit (2000 characters), conciseness instructions, an
over-long plan corrected by the existing bounded continuation, and the
planning prompts on the shared prompt helper. Fixtures of P1-AUTOPLAN-1:
synthetic Git repository under tmp_path, scripted fake Pi, no model.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.session import approve_session, run_session
from test_p1_autoplan import (  # noqa: F401 - fixtures
    APPROVE,
    ENV,
    FMT,
    OPS_SUB,
    REQ_A,
    Out,
    _planned_run,
    _roots,
    answers,
    env,
    grant,
    plan,
    plan_reply,
)


def _reply(**over) -> str:
    body = {
        "objective": "Add sub.",
        "acceptance_criteria": ["sub exists and is tested."],
        "modify": [{"path": "calc/ops.py", "reason": "needed"}],
        "create": [],
        "verification_targets": [],
        "commands": [],
        "approach": ["Add it."],
        "uncertainties": [],
        "questions": [],
    }
    body.update(over)
    return f"{pr.PLAN_BEGIN}\n{json.dumps(body)}\n{pr.PLAN_END}\n"


def test_narrative_entries_may_be_up_to_2000_characters():
    long = "x" * 2000
    plan_ = pl.parse_plan_reply(_reply(
        modify=[{"path": "calc/ops.py", "reason": long}], approach=[long], uncertainties=[long],
        acceptance_criteria=[long],
    ))
    assert plan_.modify[0].reason == long and plan_.approach == [long]
    with pytest.raises(pl.PlanRejected) as info:
        pl.parse_plan_reply(_reply(approach=["y" * 2001], modify=[{"path": "calc/ops.py", "reason": "z" * 2001}]))
    text = "; ".join(info.value.reasons)
    assert "at most 2000 characters" in text and "modify.0.reason" in text
    # Paths keep their own strict bound.
    with pytest.raises(pl.PlanRejected):
        pl.parse_plan_reply(_reply(modify=[{"path": "a" * 301, "reason": "r"}]))


def test_planner_is_asked_for_a_concise_plan():
    rules = pr.PLANNER_SYSTEM_APPEND
    assert "Keep the plan concise" in rules and "never more than 2000 characters" in rules
    assert "do not prescribe exact" in rules
    assert pl.PLAN_TEXT_MAX == pr.PLAN_ENTRY_MAX_CHARS == 2000


def test_a_plan_too_long_for_the_task_text_is_repaired_by_the_bounded_continuation(env):
    profile = env.write_profile()
    grant(profile)
    long = "w" * 1990
    huge = plan_reply(modify=["calc/ops.py"]).replace(
        '"approach": [\n  "Read the module, change it, add a test."\n ]',
        '"approach": ' + json.dumps([long] * 20),
    )
    assert huge.count(long) == 20
    env.scenario(planner=[{"final_text": huge}, {"final_text": plan_reply(modify=["calc/ops.py"])}])
    run, out = plan(profile, REQ_A, "ok")
    assert run is not None
    obs = env.observations()
    assert len(obs) == 2 and "the plan is too long" in obs[1]["stdin"] and "keep every entry concise" in obs[1]["stdin"]
    rec = rd.read_json(Path(rd.read_json(run / pl.RUN_PLANNING_REF)["planning_dir"]) / "rounds" / "p1.json")
    assert [a["classification"] for a in rec["attempts"]] == ["invalid_plan", "valid_plan"]
    assert "failed_tool_calls" in rec["attempts"][0] and "repeated_tool_calls" in rec["attempts"][0]


def test_planning_prompts_normalize_reprompt_and_keep_records_when_interrupted(env):
    profile = env.write_profile()
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    out = Out()
    # Per-task approval typed with case and quotes; an empty and an unknown plan
    # command are asked again; 'OK' continues.
    run = pl.plan_task(profile, REQ_A.encode(), ask=answers(" 'PLAN' ", "Transmit", "", "frobnicate", "OK"), out=out, environ=ENV)
    assert run is not None
    assert "Nothing entered. Type ok, help, cancel or a plan command" in out.text

    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}])
    out = Out()

    def typed():
        values = iter(["plan", "transmit"])

        def ask(_p):
            try:
                return next(values)
            except StopIteration:
                raise KeyboardInterrupt from None

        return ask

    assert pl.plan_task(profile, REQ_A.encode(), ask=typed(), out=out, environ=ENV) is None
    assert "Interrupted. Nothing was implemented. The planning records stay in" in out.text
    pdir = sorted((env.tmp / "runs" / "planning").iterdir())[-1]
    assert (pdir / "rounds" / "p1.json").is_file() and rd.read_json(pdir / pl.CANCELLED_FILE)["reason"] == "interrupted"


def test_no_usable_plan_prompt_reprompts_and_stops_only_when_asked(env):
    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": "no plan here"}])
    run, out = plan(profile, REQ_A, "maybe", "STOP")
    assert run is None and "'maybe' is not a choice. Type replan <feedback> or stop." in out.text
    assert "Stopped. Nothing was implemented." in out.text


# -- PO-AMEND-UX1 at the scope prompt (UX1-4) ---------------------------------------------


def _scripted(*values):
    """Answers in order; then end of input (an interrupt)."""
    it = iter(values)

    def ask(_prompt):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    return ask


def _scope_run(env, profile, scope_ask):
    run = _planned_run(env, profile, [
        {"writes": {"calc/ops.py": OPS_SUB}, "blocked_writes": ["calc/fmt.py"]},
        {"writes": {"calc/fmt.py": FMT + "\n# uses sub\n"}},
    ])
    assert approve_session(run, ask=answers("1", "y"), out=Out(), environ=ENV) == "approve"
    out = Out()
    return run, run_session(run, out=out, environ=ENV, ask=scope_ask), out


def test_scope_prompt_asks_again_on_invalid_input_and_records_neither_allow_nor_deny(env):
    profile = env.write_profile()
    grant(profile)
    run, result, out = _scope_run(env, profile, _scripted("", "yes please", "expand", "Allow'"))
    # Nothing was recorded for the empty line, a sentence, or the wrong word.
    assert out.text.count("Nothing entered; nothing was decided.") == 1
    assert "'yes please' is not one of the choices." in out.text and "'expand' is not one of the choices." in out.text
    records = sorted((run / "scope-expansions").iterdir())
    assert len(records) == 1
    rec = rd.read_json(records[0])
    assert (rec["decision"], rec["answer"], rec["typed"]) == ("allow", "word", "Allow'")
    assert result["status"] == "verified" and len(result["implementer_rounds"]) == 2


def test_scope_prompt_by_number_and_interrupt_is_a_labelled_deny_that_keeps_the_work(env):
    profile = env.write_profile()
    grant(profile)
    run, result, _ = _scope_run(env, profile, _scripted("1"))
    rec = rd.read_json(run / "scope-expansions" / "01.json")
    assert (rec["decision"], rec["answer"]) == ("allow", "number")
    profile2 = env.write_profile()
    run2, result2, out2 = _scope_run(env, profile2, _scripted("??"))  # then end of input
    rec2 = rd.read_json(run2 / "scope-expansions" / "01.json")
    assert (rec2["decision"], rec2["answer"], rec2["granted"]) == ("deny", "interrupted", [])
    assert "Interrupted: recorded as deny, so the scope is unchanged." in out2.text
    # The completed work is kept: the first round's verified candidate stands.
    assert result2["status"] == "verified" and [c["path"] for c in result2["changes"]["changes"]] == ["calc/ops.py"]


# -- an interrupted session resumes without repeating completed work ---------------------


def test_interrupted_planned_session_resumes_with_agent_do_run_dir_without_replanning(env, monkeypatch):
    from typer.testing import CliRunner

    from ai_dev_orchestrator.agent import commands as cm
    from ai_dev_orchestrator.cli import app

    profile = env.write_profile()
    grant(profile)
    env.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"])}],
                 implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, REQ_A, "ok")
    # Interrupted at the session approval: nothing recorded, the run waits.
    out = Out()
    assert approve_session(run, ask=_scripted("1"), out=out, environ=ENV) == "cancelled"
    assert "Interrupted. Nothing was recorded; everything completed so far is kept." in out.text
    assert rd.derive_stage(run) == "awaiting_session_approval"
    planner_calls = [o for o in env.observations() if o["role"] == "planner"]
    assert len(planner_calls) == 1

    monkeypatch.setattr(cm, "_require_terminal", lambda: None)
    typed = iter(["1", "y", "1"])  # approve, transmit, accept (reviewed)
    monkeypatch.setattr("builtins.input", lambda _p="": next(typed))
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    res = CliRunner().invoke(app, ["agent-do", "--run-dir", str(run), "--transmit-approved-source", "--real-agent"])
    assert res.exit_code == 0, res.output
    assert "stage: accepted_applied_verified" in res.output
    assert [o for o in env.observations() if o["role"] == "planner"] == planner_calls  # never planned again
    assert len([o for o in env.observations() if o["role"] == "implementer"]) == 1

