"""WS-A10..A12: endpoint registry, combined model catalog, per-role routing and
multiple independent reviewers with an all-required-reviewers gate -- offline.

The discovery tests use httpx.MockTransport (no socket). The end-to-end tests
reuse the WS-1 fixture: a dirty synthetic Git workspace under tmp_path and the
scripted fake Pi (tests/agent_fake_pi.py) through the real launch, guard
policy, verification and acceptance path. No model, no socket, no real project.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import yaml

from ai_dev_orchestrator.agent import endpoints as ep
from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import review_team as rt
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent import workspace_mode as wm
from ai_dev_orchestrator.agent.candidate import collect_reviews, load_candidate
from ai_dev_orchestrator.agent.config import AgentSessionConfig, load_agent_config
from ai_dev_orchestrator.review.models import ReviewParseError, ReviewValidationError, parse_model_review_response
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session_by_authorization,
    resolve_routes,
    run_session,
)

from test_ws1_workspace_mode import (  # noqa: F401 - fixtures and helpers
    APPROVE, ENV, KEY, OPS, OPS_SUB, REQ, TEST_SUB, Out, _roots, answers, env, plan_reply,
)

KEY_A = "alpha-secret-key-0001"
ENV_TEAM = {**ENV, "AIDO_EP_ALPHA_KEY": KEY_A}
EP_A = {"scheme": "https", "host": "alpha.example.invalid", "port": 443, "base_path": "/v1"}
EP_B = {"scheme": "http", "host": "10.9.8.7", "port": 4000, "base_path": ""}
TEST_SUB_ONLY = ("import unittest\n\nfrom calc import ops\n\n\nclass T(unittest.TestCase):\n"
                 "    def test_sub(self):\n        self.assertEqual(ops.sub(5, 3), 2)\n")


def review(verdict: str, findings=()) -> str:
    return json.dumps({"verdict": verdict, "summary": f"{verdict}.", "findings": list(findings),
                       "residual_risks": [], "human_notes": []})


def finding(sev="major", msg="sub() returns a + b", line=5):
    return {"severity": sev, "category": "correctness", "line": line, "message": msg,
            "suggested_action": "Return a - b."}


CHANGES = review("changes_requested", [finding()])
NIT_APPROVE = review("approve", [finding("nit", "Consider a docstring.", 4)])


def team_profile(env, *, reviewers=None, advisory=False, correction=None):
    """Planner minimax-m3@alpha, implementer qwen3.8-27b@beta, reviewer 1
    minimax-m3@alpha, reviewer 2 shared-model@beta (both serve 'minimax-m3'
    too: identity is (endpoint, model))."""
    base = env.profile_dict()
    base["endpoints"] = {
        "alpha": {"endpoint": dict(EP_A), "api_key_env": "AIDO_EP_ALPHA_KEY"},
        "beta": {"endpoint": dict(EP_B), "allow_insecure_http": True},
    }
    base["planner"]["endpoint"] = "alpha"
    base["implementer"]["endpoint"] = "beta"
    base["reviewer"]["endpoint"] = "alpha"
    r2 = dict(base["reviewer"], model="shared-model", endpoint="beta")
    if advisory:
        r2["required"] = False
    base["additional_reviewers"] = reviewers if reviewers is not None else [r2]
    base["correction"] = correction or {"max_rounds": 2, "on_review": "auto"}
    path = wm.profile_path_for(str(env.repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(base), encoding="utf-8")
    return path, base


def team_auth(profile: Path) -> dict:
    config, _ = load_agent_config(profile)
    # beta is plaintext http: a separate yes is required.
    record = wm.prompt_authorization(config, ask=answers("session", "plaintext"), out=Out(), profile_path=profile)
    assert record is not None
    return record


def run_team(env, profile, auth, **scenario):
    env.scenario(**scenario)
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV_TEAM,
                       workspace_authorization=auth)
    assert approve_session_by_authorization(run, auth, out=Out(), environ=ENV_TEAM) == "approve"
    return run, run_session(run, out=Out(), environ=ENV_TEAM)


PLAN = {"final_text": plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py"], targets=["tests.test_sub"])}
GOOD = {"calc/ops.py": OPS_SUB, "tests/test_sub.py": TEST_SUB_ONLY}


# -- configuration ---------------------------------------------------------------------------


def test_team_fields_need_workspace_mode_and_valid_references(env):
    _p, base = team_profile(env)
    AgentSessionConfig.model_validate(base)
    controlled = dict(base)
    controlled.pop("workspace")
    controlled["editable_paths"] = ["calc/"]
    with pytest.raises(ValueError, match="need Workspace Mode"):
        AgentSessionConfig.model_validate(controlled)
    bad = json.loads(json.dumps(base))
    bad["implementer"]["endpoint"] = "gamma"
    with pytest.raises(ValueError, match="not a configured endpoint"):
        AgentSessionConfig.model_validate(bad)
    bad = json.loads(json.dumps(base))
    bad["endpoints"]["beta"]["allow_insecure_http"] = False
    with pytest.raises(ValueError, match="allow_insecure_http"):
        AgentSessionConfig.model_validate(bad)
    bad = json.loads(json.dumps(base))
    bad["additional_reviewers"][0]["model"] = "qwen3.8-27b"  # = the implementer
    with pytest.raises(ValueError, match="must differ"):
        AgentSessionConfig.model_validate(bad)
    bad = json.loads(json.dumps(base))
    bad["additional_reviewers"][0].update(model="minimax-m3", endpoint="alpha")  # = reviewer 1
    with pytest.raises(ValueError, match="listed twice"):
        AgentSessionConfig.model_validate(bad)
    bad = json.loads(json.dumps(base))
    bad["reviewer"]["required"] = False
    with pytest.raises(ValueError, match="always required"):
        AgentSessionConfig.model_validate(bad)
    bad = json.loads(json.dumps(base))
    bad["endpoints"]["beta"]["api_key_env"] = "sk-not-a-name"
    with pytest.raises(ValueError, match="NAME"):
        AgentSessionConfig.model_validate(bad)


def test_routes_read_each_endpoints_own_key_and_skip_unused_default(env):
    _p, base = team_profile(env)
    config = AgentSessionConfig.model_validate(base)
    assert config.used_endpoint_ids() == ["alpha", "beta"]
    routes = resolve_routes(config, {"AIDO_EP_ALPHA_KEY": KEY_A})  # no AIDO_LITELLM_* needed
    assert routes["alpha"].base_url == "https://alpha.example.invalid:443/v1" and routes["alpha"].api_key == KEY_A
    assert routes["beta"].base_url == "http://10.9.8.7:4000" and routes["beta"].key_source.startswith("placeholder")
    with pytest.raises(AgentSessionRefused) as err:
        resolve_routes(config, {})
    assert err.value.category == "key_env_missing"


def test_authorization_binds_every_destination_and_a_team_change_makes_it_stale(env):
    profile, base = team_profile(env)
    config, _ = load_agent_config(profile)
    subject = wm.authorization_subject(config)
    assert [(d["endpoint_id"], d["model"]) for d in subject["destinations"]] == [
        ("alpha", "minimax-m3"), ("beta", "qwen3.8-27b"), ("beta", "shared-model")]
    lines = "\n".join(wm.disclosure_lines(config))
    assert "http://10.9.8.7:4000   NOT TLS-ENCRYPTED" in lines and "shared-model @ beta" in lines
    # Plaintext needs its own yes; declining records nothing.
    assert wm.prompt_authorization(config, ask=answers("persistent", "no"), out=Out(), profile_path=profile) is None
    record = wm.prompt_authorization(config, ask=answers("persistent", "plaintext"), out=Out(), profile_path=profile)
    assert wm.check_authorization(profile, config)[1] == "valid"
    base["additional_reviewers"][0]["required"] = False
    profile.write_text(yaml.safe_dump(base), encoding="utf-8")
    config2, _ = load_agent_config(profile)
    assert "STALE" in wm.check_authorization(profile, config2)[1]
    assert record["subject"]["reviewers"][1]["required"] is True


def test_released_single_endpoint_subject_is_unchanged(env):
    config, _ = load_agent_config(env.write_profile())
    subject = wm.authorization_subject(config)
    assert "destinations" not in subject and "reviewers" not in subject


# -- registry, discovery and the combined catalog --------------------------------------------


@pytest.fixture
def reg(tmp_path, monkeypatch):
    monkeypatch.setattr(ep, "REGISTRY_PATH", tmp_path / "endpoints.yaml")
    monkeypatch.setattr(ep, "CATALOG_PATH", tmp_path / "model-catalog.json")
    ep.add_endpoint("alpha", "https://alpha.example.invalid:443/v1", key_env="AIDO_EP_ALPHA_KEY", name="Alpha GPU")
    ep.add_endpoint("beta", "http://10.9.8.7:4000", allow_http=True)
    return tmp_path


def _server(seen: list, *, beta_status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.url.path, request.headers.get("authorization")))
        if request.url.host == "alpha.example.invalid":
            return httpx.Response(200, json={"data": [{"id": "minimax-m3"}, {"id": "shared-model", "max_model_len": 65536}]})
        if beta_status != 200:
            return httpx.Response(beta_status, text="upstream down")
        return httpx.Response(200, json={"object": "list", "data": [{"id": "shared-model"}, {"id": "qwen3.8-27b"}]})
    return httpx.MockTransport(handler)


def test_registry_never_stores_a_key_and_refuses_plaintext_without_ack(reg):
    text = (reg / "endpoints.yaml").read_text(encoding="utf-8")
    assert "AIDO_EP_ALPHA_KEY" in text and KEY_A not in text
    with pytest.raises(ep.EndpointError):
        ep.add_endpoint("gamma", "http://10.0.0.1:80")  # http without --allow-http
    with pytest.raises(ep.EndpointError):
        ep.add_endpoint("delta", "https://x.example.invalid:443", key_env="sk-123")  # a key, not a name
    with pytest.raises(Exception):
        ep.add_endpoint("default", "https://x.example.invalid:443")


def test_discovery_routes_each_key_to_its_own_endpoint_and_keeps_both_same_named_models(reg):
    seen: list = []
    result = ep.refresh(env={"AIDO_EP_ALPHA_KEY": KEY_A}, transport=_server(seen))
    assert result == {"alpha": "ok, 2 model(s)", "beta": "ok, 2 model(s)"}
    assert ("alpha.example.invalid", "/v1/models", f"Bearer {KEY_A}") in seen
    assert ("10.9.8.7", "/models", "Bearer no_api_key") in seen  # keyless: placeholder, never alpha's key
    rows = ep.combined_catalog()
    names = [f"{r['model']}@{r['endpoint']}" for r in rows]
    assert names == ["minimax-m3@alpha", "shared-model@alpha", "shared-model@beta", "qwen3.8-27b@beta"]
    assert rows[1]["advertised_context"] == 65536
    assert KEY_A not in (reg / "model-catalog.json").read_text(encoding="utf-8")


def test_one_failed_endpoint_keeps_the_others_and_its_own_last_list_marked_stale(reg):
    env_ = {"AIDO_EP_ALPHA_KEY": KEY_A}
    ep.refresh(env=env_, transport=_server([]))
    result = ep.refresh(env=env_, transport=_server([], beta_status=503))
    assert result["alpha"].startswith("ok") and "HTTP 503" in result["beta"] and "stale" in result["beta"]
    rows = {f"{r['model']}@{r['endpoint']}": r for r in ep.combined_catalog()}
    assert not rows["minimax-m3@alpha"]["stale"] and rows["shared-model@beta"]["stale"]
    cat = ep.load_catalog()["endpoints"]["beta"]
    assert cat["status"] == "error" and cat["last_refresh"] and cat["models"]  # last good list kept


def test_missing_key_redirect_and_manual_models(reg):
    assert "key_env_missing" in ep.refresh("alpha", env={}, transport=_server([]))["alpha"]

    def redirect(request):
        return httpx.Response(302, headers={"location": "https://evil.example.invalid/models"})
    result = ep.refresh("alpha", env={"AIDO_EP_ALPHA_KEY": KEY_A}, transport=httpx.MockTransport(redirect))
    assert "HTTP 302" in result["alpha"]  # never followed: the key goes to the configured endpoint only
    ep.add_manual_model("beta", "nemotron-3-super", {"context_window": 128000})
    assert "nemotron-3-super@beta" in [f"{r['model']}@{r['endpoint']}" for r in ep.combined_catalog()]
    meta, source = ep.model_metadata("beta", "nemotron-3-super")
    assert meta["context_window"] == 128000 and "operator" in source
    meta, source = ep.model_metadata("alpha", "minimax-m3")
    assert source == "AIDO preset"
    with pytest.raises(ep.EndpointError) as err:
        ep.require_selectable("alpha", "not-there")
    assert err.value.category == "model_not_in_catalog"


def test_apply_team_writes_a_valid_routed_profile(reg, env):
    ep.refresh(env={"AIDO_EP_ALPHA_KEY": KEY_A}, transport=_server([]))
    cfg = env.profile_dict()
    team = ep.parse_team(planner="minimax-m3@alpha", implementer="qwen3.8-27b@beta",
                         reviewers=["minimax-m3@alpha", "shared-model@beta"])
    new, notes = ep.apply_team(cfg, team)
    config = AgentSessionConfig.model_validate(new)
    assert [(config.role_endpoint_id(r), r.model, r.required) for r in config.reviewers] == [
        ("alpha", "minimax-m3", True), ("beta", "shared-model", True)]
    assert config.endpoints["alpha"].api_key_env == "AIDO_EP_ALPHA_KEY" and config.endpoints["beta"].allow_insecure_http
    assert config.implementer.budgets == AgentSessionConfig.model_validate(cfg).implementer.budgets  # budgets kept
    assert any("UNVERIFIED" in n for n in notes)  # shared-model has no preset
    with pytest.raises(ep.EndpointError):
        ep.parse_team(planner="minimax-m3", implementer="x@beta", reviewers=["y@beta"])  # no @endpoint


# -- the deterministic merge -----------------------------------------------------------------


def _entry(i, verdict, findings=(), required=True, status="valid"):
    body = json.loads(review(verdict, findings)) if status == "valid" else None
    return {"label": rt.reviewer_label(i, "e", f"m{i}"), "endpoint": "e", "model": f"m{i}", "required": required,
            "status": status, "verdict": verdict if status == "valid" else None, "body": body,
            "review_file": None, "review_sha256": None}


def test_merge_gate_is_a_conjunction_of_required_reviewers():
    assert rt.merge([_entry(0, "approve"), _entry(1, "approve")])["gate"] == rt.GATE_PASSED
    m = rt.merge([_entry(0, "approve"), _entry(1, "changes_requested", [finding()])])
    assert m["gate"] == rt.GATE_CHANGES and m["verdict"] == "changes_requested"
    assert "R2" in m["findings"][0]["message"]  # the dissent keeps its origin
    assert rt.merge([_entry(0, "approve"), _entry(1, "", status="unavailable")])["gate"] == rt.GATE_INCOMPLETE
    assert rt.merge([_entry(0, "approve"), _entry(1, "changes_requested", [finding()], required=False)])["gate"] == rt.GATE_PASSED
    assert rt.merge([_entry(0, "approve"), _entry(1, "needs_human_review")])["gate"] == rt.GATE_HUMAN


def test_merge_combines_only_exactly_equivalent_findings_and_keeps_the_highest_severity():
    a = _entry(0, "changes_requested", [finding("minor", "sub()  RETURNS a + b"), finding("nit", "Docs.", 1)])
    b = _entry(1, "changes_requested", [finding("blocker", "sub() returns a + b"), finding("major", "Another issue.", 9)])
    m = rt.merge([a, b])
    assert len(m["findings"]) == 3
    top = m["findings"][0]
    assert top["severity"] == "blocker" and top["raised_by"] == [a["label"], b["label"]]
    assert top["severities"] == {a["label"]: "minor", b["label"]: "blocker"}
    assert [f["severity"] for f in m["findings"]] == ["blocker", "major", "nit"]


# -- end to end ------------------------------------------------------------------------------


def test_e2e_roles_are_routed_to_their_endpoints_and_no_key_leaks(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    run, result = run_team(env, profile, auth, planner=[PLAN], implementer=[{"writes": GOOD}],
                           reviewer=[{"final_text": APPROVE}, {"final_text": APPROVE}])
    assert result["status"] == "verified", result
    obs = env.observations()
    by_role = {}
    for o in obs:
        provider = next(iter(json.loads(o["models_json"])["providers"].values()))
        by_role.setdefault(o["role"], []).append((provider["baseUrl"], provider["models"][0]["id"], o["key_value"]))
    assert by_role["planner"] == [("https://alpha.example.invalid:443/v1", "minimax-m3", KEY_A)]
    assert by_role["implementer"] == [("http://10.9.8.7:4000", "qwen3.8-27b", "no_api_key")]
    assert by_role["reviewer"] == [("https://alpha.example.invalid:443/v1", "minimax-m3", KEY_A),
                                   ("http://10.9.8.7:4000", "shared-model", "no_api_key")]
    route = rd.read_json(run / "review" / "reviewer-2" / "attempt-1" / "route.json")
    assert route["endpoint_id"] == "beta" and route["key_source"].startswith("placeholder")
    planned = rd.read_json(run / rd.PLAN_FILE)
    assert [r["endpoint_id"] for r in planned["team"]["reviewers"]] == ["alpha", "beta"]
    # No credential in any file AIDO wrote (the default provider key was never needed or read).
    for f in run.rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert KEY_A.encode() not in data and KEY.encode() not in data, f
    assert result["review"]["gate"] == rt.GATE_PASSED


def test_e2e_dissenting_reviewer_drives_a_correction_and_fresh_approvals_from_all(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    buggy = {"calc/ops.py": OPS + "\n\ndef sub(a, b):\n    return a + b\n", "tests/test_sub.py":
             TEST_SUB_ONLY.replace("ops.sub(5, 3), 2", "ops.sub(2, 0), 2")}  # a weak test that passes
    run, result = run_team(
        env, profile, auth, planner=[PLAN],
        implementer=[{"writes": buggy, "final_text": "Done."},
                     {"writes": GOOD, "final_text": "Finding 1: fixed (sub now subtracts); test strengthened."}],
        # cycle 1: R1 approves, R2 finds the defect; cycle 2: both approve the new bytes.
        reviewer=[{"final_text": APPROVE}, {"final_text": CHANGES}, {"final_text": APPROVE}, {"final_text": NIT_APPROVE}],
    )
    assert result["status"] == "verified" and result["correction_rounds_by_trigger"] == {"verification": 0, "review": 1}
    c1 = json.loads((run / "review" / "merged-review.json").read_text(encoding="utf-8"))
    assert c1["gate"] == rt.GATE_CHANGES and [r["verdict"] for r in c1["reviewers"]] == ["approve", "changes_requested"]
    assert c1["findings"][0]["raised_by"] == ["R2 shared-model @ beta"]
    c2 = json.loads((run / "review-c2" / "merged-review.json").read_text(encoding="utf-8"))
    assert c2["gate"] == rt.GATE_PASSED and [r["status"] for r in c2["reviewers"]] == ["valid", "valid"]
    # Fresh reviews of the corrected candidate came from BOTH reviewers (4 reviewer launches in all).
    assert sum(1 for o in env.observations() if o["role"] == "reviewer") == 4
    cycles = result["review_cycles"]
    assert cycles[0]["diff_sha256"] != cycles[1]["diff_sha256"] and cycles[1]["review"]["gate"] == rt.GATE_PASSED
    # The correction prompt carried the merged review with provenance.
    prompt = (run / "rounds" / "r2-implementer" / "prompt.md").read_text(encoding="utf-8")
    assert "merged by AIDO" in prompt and "R2 shared-model @ beta" in prompt
    # The nit did not trigger another round; the human sees the merged final review and accepts.
    out = Out()
    assert accept_session(run, ask=answers("accept"), out=out) == "accept"
    assert "Gate: every required reviewer approved" in out.text
    assert (env.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_SUB


def test_e2e_an_unusable_required_review_is_incomplete_never_approval(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    run, result = run_team(env, profile, auth, planner=[PLAN], implementer=[{"writes": GOOD}],
                           reviewer=[{"final_text": APPROVE}, {"final_text": "not json"}, {"final_text": "still not json"}])
    assert result["status"] == "verified"
    assert result["review"]["status"] == "incomplete" and result["review"]["gate"] == rt.GATE_INCOMPLETE
    assert result["correction_rounds_used"] == 0  # a missing review never drives a correction
    merged = json.loads((run / "review" / "merged-review.json").read_text(encoding="utf-8"))
    assert merged["verdict"] == "needs_human_review" and "INCOMPLETE" in merged["summary"]
    reviews, _notes = collect_reviews(load_candidate(run))
    assert reviews[0]["verdict"] == "needs_human_review"


FENCED = "```json\n" + APPROVE + "\n```"


@pytest.mark.parametrize("reply", [
    FENCED, "```\n" + APPROVE + "\n```", "\n  " + FENCED + "  \n", FENCED.replace("```json", "```JSON"), FENCED.replace("\n", "\r\n"),
])
def test_one_whole_reply_fence_is_unwrapped_and_still_strictly_parsed(reply):
    text, envelope = rt.review_reply_text(reply)
    assert envelope == rt.JSON_FENCE and parse_model_review_response(text).verdict == "approve"


@pytest.mark.parametrize("reply", [
    APPROVE,                                              # bare JSON: untouched, still valid
    "Looks good.\n" + FENCED,                             # prose before
    FENCED + "\nBut check the overflow.",                 # prose after
    FENCED + "\n" + FENCED,                               # two fences
    "```json\n" + APPROVE,                                # never closed (truncated)
    APPROVE + "\n```",                                    # never opened
    "```python\n" + APPROVE + "\n```",                    # another language
    "```json " + APPROVE + "```",                         # not on its own line
    "````json\n" + APPROVE + "\n````",                    # another fence form
    "```json\n```",                                       # nothing inside
])
def test_any_other_envelope_is_left_for_the_strict_parser(reply):
    text, envelope = rt.review_reply_text(reply)
    assert (text, envelope) == (reply, None)
    if reply != APPROVE:
        with pytest.raises((ReviewParseError, ReviewValidationError)):
            parse_model_review_response(text)


@pytest.mark.parametrize("inner", [
    "",                                                   # empty
    APPROVE[:-10],                                        # truncated JSON
    APPROVE + "\n" + APPROVE,                             # two objects
    "note\n" + APPROVE,                                   # prose inside
    "[" + APPROVE + "]",                                  # not an object
    json.dumps({k: v for k, v in json.loads(APPROVE).items() if k != "human_notes"}),  # the live missing field
    json.dumps({**json.loads(APPROVE), "patch": "x"}),    # a forbidden key
    json.dumps({**json.loads(APPROVE), "verdict": "changes_requested"}),  # contradicts its findings
])
def test_an_invalid_review_inside_a_fence_is_still_rejected(inner):
    text, _ = rt.review_reply_text("```json\n" + inner + "\n```")
    with pytest.raises((ReviewParseError, ReviewValidationError)):
        parse_model_review_response(text)


def test_e2e_a_fenced_review_needs_no_second_attempt_and_is_recorded(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    run, result = run_team(env, profile, auth, planner=[PLAN], implementer=[{"writes": GOOD}],
                           reviewer=[{"final_text": FENCED}, {"final_text": APPROVE}])
    r1, r2 = (r["result"]["attempts"] for r in result["review"]["reviewers"])
    assert result["review"]["gate"] == rt.GATE_PASSED
    assert [a["classification"] for a in r1] == ["valid_review"] and r1[0]["reply_envelope"] == rt.JSON_FENCE
    assert "reply_envelope" not in r2[0]
    raw = run / "review" / "reviewer-1" / "attempt-1" / "final-message.txt"
    assert raw.read_text(encoding="utf-8") == FENCED  # the evidence keeps the reply as it was sent


def test_e2e_prose_around_a_fence_still_costs_the_retry(env):
    profile, _ = team_profile(env)
    auth = team_auth(profile)
    _, result = run_team(env, profile, auth, planner=[PLAN], implementer=[{"writes": GOOD}],
                         reviewer=[{"final_text": "I have doubts.\n" + FENCED}, {"final_text": APPROVE}, {"final_text": APPROVE}])
    attempts = result["review"]["reviewers"][0]["result"]["attempts"]
    assert [a["classification"] for a in attempts] == ["unusable_output", "valid_review"]


def test_e2e_advisory_dissent_is_shown_but_does_not_gate(env):
    profile, _ = team_profile(env, advisory=True)
    auth = team_auth(profile)
    run, result = run_team(env, profile, auth, planner=[PLAN], implementer=[{"writes": GOOD}],
                           reviewer=[{"final_text": APPROVE}, {"final_text": CHANGES}])
    assert result["review"]["gate"] == rt.GATE_PASSED and result["correction_rounds_used"] == 0
    merged = json.loads((run / "review" / "merged-review.json").read_text(encoding="utf-8"))
    assert "(advisory): changes_requested" in merged["summary"] and merged["findings"]


def test_e2e_single_reviewer_workspace_profile_keeps_released_layout(env):
    profile = env.write_profile()
    config, _ = load_agent_config(profile)
    auth = wm.prompt_authorization(config, ask=answers("session"), out=Out(), profile_path=profile)
    env.scenario(planner=[PLAN], implementer=[{"writes": GOOD}], reviewer=[{"final_text": APPROVE}])
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=Out(), environ=ENV, workspace_authorization=auth)
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    result = run_session(run, out=Out(), environ=ENV)
    assert result["review"]["review_file"] == "review/review.json" and "gate" not in result["review"]
    assert not (run / "review" / "merged-review.json").exists()
    assert not list(run.rglob("route.json")) and "team" not in rd.read_json(run / rd.PLAN_FILE)


# -- planner clarification (WS-A13) ----------------------------------------------------------


def plan_with_questions(*questions):
    text = plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py"], targets=["tests.test_sub"])
    return {"final_text": text.replace('"questions": []', '"questions": ' + json.dumps(list(questions)))}


def test_needs_clarification_answer_goes_back_to_the_planner_before_anything_runs(env):
    profile = env.write_profile()
    config, _ = load_agent_config(profile)
    auth = wm.prompt_authorization(config, ask=answers("session"), out=Out(), profile_path=profile)
    env.scenario(planner=[plan_with_questions("Should sub() accept floats, or ints only?"), PLAN])
    out = Out()
    answer = "Ints and floats both; no type checks."
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers(answer, "ok"), out=out, environ=ENV,
                       workspace_authorization=auth)
    assert run is not None and "NEEDS CLARIFICATION" in out.text
    obs = env.observations()
    assert [o["role"] for o in obs] == ["planner", "planner"]  # re-planned; nothing implemented
    assert answer in obs[1]["stdin"] and "accept floats" in obs[1]["stdin"]
    task = (run / rd.TASK_FILE).read_text(encoding="utf-8")
    assert answer in task  # the answer stays authoritative for the implementer too
    assert "Questions to the human (Workspace Mode)" in obs[0]["stdin"]


def test_clarification_skip_and_cancel(env):
    profile = env.write_profile()
    config, _ = load_agent_config(profile)
    auth = wm.prompt_authorization(config, ask=answers("session"), out=Out(), profile_path=profile)
    env.scenario(planner=[plan_with_questions("Which module?")])
    # A skipped question is not dropped: it stays UNRESOLVED and is confirmed again at ok.
    run = pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("skip", "ok", "y"), out=Out(), environ=ENV,
                       workspace_authorization=auth)
    assert run is not None and len(env.observations()) == 1
    assert "UNRESOLVED questions" in (run / rd.TASK_FILE).read_text(encoding="utf-8")
    env.scenario(planner=[plan_with_questions("Which module?")])
    assert pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("cancel"), out=Out(), environ=ENV,
                        workspace_authorization=auth) is None


def test_a_clear_task_is_not_asked_anything(env):
    profile = env.write_profile()
    config, _ = load_agent_config(profile)
    auth = wm.prompt_authorization(config, ask=answers("session"), out=Out(), profile_path=profile)
    env.scenario(planner=[PLAN])
    out = Out()
    assert pl.plan_task(profile, REQ.encode("utf-8"), ask=answers("ok"), out=out, environ=ENV,
                        workspace_authorization=auth) is not None
    assert "NEEDS CLARIFICATION" not in out.text
