"""Daily Beta release closure: observed facts for R-BETA-1, R-BETA-2, R-BETA-3.

Runs the same three offline scenarios against whichever AIDO source is first on
PYTHONPATH and records what happened, without asserting the outcome, so the
held candidate and the fixed one can be compared:

    set AIDO_CLOSURE_FACTS=facts.json
    .venv\\Scripts\\python.exe -m pytest -q -p no:cacheprovider experiments\\ws_release_closure

(for the held candidate, set PYTHONPATH to its src folder first). Scripted
models only: no network, no real project. The assertions are in
tests/test_ws_release_closure.py.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

import test_ws_release_closure as t  # noqa: E402
from test_ws1_workspace_mode import _roots, env  # noqa: E402,F401 - fixtures

FACTS = Path(os.environ.get("AIDO_CLOSURE_FACTS", "closure-facts.json"))


def record(name, facts):
    data = json.loads(FACTS.read_text(encoding="utf-8")) if FACTS.is_file() else {}
    data[name] = facts
    FACTS.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def test_r_beta_1(env):
    _, run = t.incomplete_run(env)
    out = t.Out()
    answer = t.accept_session(run, ask=t.answers("accept", "cancel"), out=out)
    d = t.rd.read_json(run / t.rd.DECISION_FILE) if (run / t.rd.DECISION_FILE).is_file() else None
    record("R-BETA-1: R1 approved, required R2 returned no valid review; the human types 'accept'", {
        "outcome": answer,
        "files_applied": (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") != t.OPS,
        "decision_valid_reviews": d and d["valid_reviews"],
        "missing_review_warning_shown": "WARNING" in out.text,
    })


def test_r_beta_2(env):
    path, _ = t.three_endpoints(env, lambda r: (dict(r, endpoint="beta", model="shared-model"), []))
    run = t.finished(env, path, t.UNUSABLE)
    env.scenario(reviewer=[{"final_text": t.APPROVE}])
    review = t.start_review(run, project_path=path)
    out, asked = t.Out(), []
    typed = iter(["approve", "transmit", "plaintext"])

    def ask(prompt):
        asked.append(prompt)
        return next(typed)

    environ = {**t.ENV_TEAM}
    t.approve_review(review, ask=ask, out=out, environ=environ)
    t.run_review_session(review, out=t.Out(), environ=environ)
    record("R-BETA-2: review-only session, reviewer on plaintext 'beta', default endpoint https", {
        "endpoint_shown": next(l for l in out.text.splitlines() if l.startswith("ENDPOINT")).strip(),
        "plaintext_confirmation_asked": len(asked) == 3,
        "request_went_to": t.launches(env, "reviewer")[0][0],
    })


def test_r_beta_3(env):
    run = t.start_two_steps(env, implementer=[t.S1, {"writes": {**t.S2["writes"], t.T1: t.WEAK}}])
    result = t.run_session(run, out=t.Out(), environ=t.ENV)
    held = run / "candidate" / t.T1
    record("R-BETA-3: step 2's implementer weakens the test step 1's Tester wrote", {
        "run_status": result["status"], "offered_for_acceptance": result["acceptable"],
        "stop_reason": result.get("stop_reason"),
        "tester_test_in_final_candidate": ("weakened" if held.read_text(encoding="utf-8") == t.WEAK else "original") if held.is_file() else "no candidate",
    })
