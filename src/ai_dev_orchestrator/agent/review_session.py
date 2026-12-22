"""Reviewer-only session on an existing verified candidate (P1-AGENT-2, F-3).

Re-review an agent run's verified candidate without invoking the implementer
again: after the original reviewer failed, with a different explicitly chosen
reviewer, or for a second independent opinion on an unchanged candidate.

Three steps, mirroring the session lifecycle, all inside the reviewed run
directory under ``reviews/<review-id>/``:

1. ``agent-review-start`` (offline) — load and cross-check the run's verified
   candidate (:func:`candidate.load_candidate`), validate the review config
   against the run's frozen config (the reviewer must differ from the run's
   implementer), pin the harness, and write a review plan bound to the exact
   task, baseline, candidate post-images, complete diff and verification
   evidence. Reads no credential.
2. ``agent-review-approve`` (interactive) — one fresh human approval of this
   review: source transmission to the named reviewer at the named endpoint,
   and AIDO's re-verification run. Re-checked after the prompt.
3. ``agent-review-run`` — consumes the approval once. Re-loads the candidate
   and requires it to be exactly the bound subject; rebuilds a fresh copy from
   the run's baseline plus the candidate post-images; runs AIDO's verification
   there and checks the copy afterwards (an unverified or changed candidate
   never inherits an earlier verification); only then runs the reviewer
   (unchanged strict parser, at most two attempts, a stall is terminal), and
   checks the reviewed copy again.

The run's own records — its result, its original review, any acceptance
decision and apply result — are never modified. For a run still awaiting
acceptance, a valid review-only result is shown and bound at ``agent-accept``.
For a run already decided, the review is advisory evidence only: it cannot
reopen or rewrite the decision. That is judged again when the review runs: a
review planned while the run awaited acceptance, whose run was decided before
the review ran, is recorded as advisory too (``run_decided_after_review_plan``).
Prior reviews are never sent to the reviewer.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.candidate import (
    CandidateIntegrityError,
    candidate_subject,
    load_candidate,
)
from ai_dev_orchestrator.agent.config import (
    REVIEW_CONFIG_SCHEMA,
    AgentConfigError,
    effective_review_config,
    load_agent_config,
    parse_review_config,
)
from ai_dev_orchestrator.agent.locks import AgentLockBusy, operation_lock
from ai_dev_orchestrator.agent.session import (
    Ask,
    Ctx,
    Out,
    _from,
    _refuse,
    _scrub_pi_files,
    _validate_commands,
    account,
    check_destinations,
    resolve_routes,
    route_secrets,
    destination_check_text,
    interactive_consent,
    load_config_bytes,
    render_review,
    render_role,
    role_destination,
    role_plan,
    run_review,
    verify_candidate,
)
from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused, copy_inconsistency_text, sha256_bytes

REVIEW_PLAN_SCHEMA = "aido-agent-review-plan.v1"
REVIEW_APPROVAL_SCHEMA = "aido-agent-review-approval.v1"
REVIEW_RESULT_SCHEMA = "aido-agent-review-result.v1"

REVIEW_APPROVAL_TEXT = (
    "I approve this reviewer-only session: AIDO's re-verification of the unchanged candidate "
    "and the source transmission to the named reviewer model at the named endpoint, as shown."
)
DECIDED_STAGES = (
    "rejected",
    "apply_interrupted",
    "apply_refused",
    "apply_partial",
    "accepted_applied_verified",
    "accepted_applied_verification_failed",
    "accepted_applied_unverified",
)


ADVISORY_AFTER_DECISION_NOTE = (
    "The run awaited acceptance when this review was planned, but its human decision was recorded "
    "before the review ran; this review is advisory evidence only and cannot reopen or change that decision."
)


def run_stage_now(run_dir: Path, plan: dict) -> dict:
    """Whether the review is advisory, judged against the run's stage NOW.

    A review planned while the run awaited acceptance becomes advisory when the
    run's decision is recorded before the review runs. The plan keeps its
    historical ``advisory_only``; the effective value and the decision record's
    digest are reported alongside it. Both agent-accept and agent-review-run
    hold the run lock, so under it the stage cannot change mid-review."""
    stage = rd.derive_stage(run_dir)
    decided_after_plan = not plan["advisory_only"] and stage != "awaiting_acceptance"
    now = {
        "run_stage_at_review_run": stage,
        "advisory_only": bool(plan["advisory_only"] or decided_after_plan),
        "run_decided_after_review_plan": decided_after_plan,
    }
    if decided_after_plan:
        now["advisory_note"] = ADVISORY_AFTER_DECISION_NOTE
        decision = run_dir / rd.DECISION_FILE
        if decision.is_file():
            now["run_decision_sha256"] = sha256_bytes(decision.read_bytes())
    return now


def _run_config(run_dir: Path):
    from ai_dev_orchestrator.agent.candidate import read_frozen_inputs

    try:
        inputs = read_frozen_inputs(run_dir)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    return load_config_bytes(inputs.config_bytes, run_dir / rd.CONFIG_FILE)


def _effective(run_dir: Path, review_cfg_bytes: bytes, review_cfg_path: Path | None = None):
    """The run's frozen config with the review's reviewer/harness/provider."""
    run_config = _run_config(run_dir)
    try:
        review_cfg = parse_review_config(review_cfg_bytes, review_cfg_path or "(review config)")
    except AgentConfigError as exc:
        raise _refuse("review_config_invalid", str(exc)) from None
    try:
        config = effective_review_config(run_config, review_cfg)
    except AgentConfigError as exc:
        raise _refuse("review_config_invalid", str(exc)) from None
    return config, review_cfg


def review_config_from_run(run_dir: Path, index: int) -> tuple[bytes, dict]:
    """R-BETA-1: a review config for ONE required reviewer of the run itself
    (0 = the first), exactly as the run's frozen config defines it: the same
    model at the same endpoint, tools and budgets. Nothing is substituted."""
    import yaml

    from ai_dev_orchestrator.agent.review_team import reviewer_label

    config = _run_config(run_dir)
    if not 0 <= index < len(config.reviewers) or not config.reviewers[index].required:
        raise _refuse("usage", f"the run has no required reviewer {index + 1}")
    role = config.reviewers[index]
    label = reviewer_label(index, config.role_endpoint_id(role), role.model)
    body = yaml.safe_dump({"schema": REVIEW_CONFIG_SCHEMA, "reviewer": role.model_dump(mode="json")}, sort_keys=False)
    header = f"# AIDO-derived review config: required reviewer {label} of this run's frozen config.\n"
    return (header + body).encode("utf-8"), {"kind": "run_reviewer", "index": index, "label": label}


def _required_reviewer_label(run_config, destination: dict) -> str | None:
    """The run's required reviewer that is exactly this (endpoint, model), if any."""
    from ai_dev_orchestrator.agent.review_team import reviewer_label

    for i, rv in enumerate(run_config.reviewers):
        if rv.required and role_destination(run_config, rv) == destination:
            return reviewer_label(i, destination["endpoint_id"], rv.model)
    return None


def _check_project_endpoint(run_dir: Path, profile_path: Path, plan: dict) -> None:
    """R-BETA-2, Workspace Mode: endpoints come from the reviewed run. If the
    project's reviewer now lives elsewhere, the operator who named the project
    would get another server than the one they expect, so it is refused."""
    if _run_config(run_dir).workspace is None:
        return
    profile, _ = load_agent_config(profile_path)
    here = role_destination(profile, profile.reviewer)["endpoint"]
    if here != plan["provider"]["endpoint"]:
        raise _refuse(
            "reviewer_endpoint_differs_from_run",
            f"the project's reviewer is at {here['scheme']}://{here['host']}:{here['port']}{here['base_path']}, but this "
            "run's frozen endpoint of that name is another server; AIDO does not reroute silently. Use the run's own "
            "reviewers (agent-do --run-dir, then 'review') or start a new run",
        )


def review_config_from_project(profile_path: Path) -> tuple[bytes, dict]:
    """P1-DAILY-RELIABILITY: a review config holding exactly the reviewer role
    (model, metadata, tools and per-attempt budgets) of a registered project
    profile, so the operator need not write YAML. Harness and provider are taken
    from the reviewed run, as for any review config without them. Returns the
    bytes (frozen into the review directory like a file) and their source."""
    import yaml

    try:
        profile, raw = load_agent_config(profile_path)
    except AgentConfigError as exc:
        raise _refuse("review_config_invalid", f"project profile: {exc}") from None
    source = {"kind": "project_profile", "profile_path": str(profile_path), "profile_sha256": sha256_bytes(raw)}
    body = yaml.safe_dump(
        {"schema": REVIEW_CONFIG_SCHEMA, "reviewer": profile.reviewer.model_dump(mode="json")}, sort_keys=False
    )
    header = (
        "# AIDO-derived review config (P1-DAILY-RELIABILITY): the reviewer role of project profile\n"
        f"# {profile_path} (sha256 {source['profile_sha256']}). Harness and provider: from the reviewed run.\n"
    )
    return (header + body).encode("utf-8"), source


def build_review_plan(
    run_dir: Path, review_id: str, review_cfg_bytes: bytes, review_cfg_path: Path | None, source: dict | None = None
) -> dict:
    stage = rd.derive_stage(run_dir)
    if stage not in ("awaiting_acceptance", *DECIDED_STAGES):
        raise _refuse("candidate_not_verified", f"the run is at stage {stage!r}; only a verified candidate can be reviewed")
    try:
        c = load_candidate(run_dir)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    config, review_cfg = _effective(run_dir, review_cfg_bytes, review_cfg_path)
    try:
        identity = ph.harness_identity(config)
    except ph.HarnessSetupError as exc:
        raise _from(exc) from None
    _validate_commands(config)
    profile = config.commands[config.verification.command]
    original = c.result.get("review") or {}
    advisory = stage != "awaiting_acceptance"
    # R-BETA-2: the ONE destination this session sends to (role_destination is
    # what the route is resolved from), never the profile's default provider.
    run_config = _run_config(run_dir)
    dest = role_destination(config, config.reviewer)
    tester_tests = sorted(c.result.get("tester_files") or {})
    return {
        "schema": REVIEW_PLAN_SCHEMA,
        "review_id": review_id,
        "run_id": c.run_id,
        "created_at": rd.iso(rd.utc_now()),
        "subject": candidate_subject(c),
        "run_stage_at_review_start": stage,
        "advisory_only": advisory,
        "advisory_note": (
            "The run's human decision is already recorded; this review is advisory evidence only and "
            "cannot reopen or change that decision."
            if advisory
            else "The run awaits acceptance; a valid result of this review is shown and bound at agent-accept."
        ),
        "context": {
            "task_title": c.plan["task"]["title"],
            "implementer_model": c.result.get("implementer_model"),
            "correction_rounds_used": c.result.get("correction_rounds_used"),
            "changed_files": [ch.path for ch in c.changes],
            "original_review": {"status": original.get("status"), "model": original.get("model"), "verdict": original.get("verdict")},
            "prior_reviews_sent_to_reviewer": False,
        },
        "review_config_sha256": sha256_bytes(review_cfg_bytes),
        "review_config_source": source or {"kind": "file"},
        "run_reviewer_model": run_config.reviewer.model,
        **({"completes_required_reviewer": _required_reviewer_label(run_config, dest)} if config.workspace is not None else {}),
        "inherited_from_run_config": {"harness": review_cfg.harness is None, "provider": review_cfg.provider is None},
        "harness": identity.to_json(),
        "provider": {"kind": config.provider.kind, "endpoint": dest["endpoint"]},
        "reviewer": {
            **({"endpoint_id": dest["endpoint_id"]} if config.workspace is not None else {}),
            **role_plan(config.reviewer, identity),
            "tools": config.reviewer.tools,
            "budgets_per_attempt": config.reviewer.budgets.model_dump(),
            "max_attempts": 2,
        },
        "verification": {
            "command_id": config.verification.command,
            "argv": [profile.executable, *profile.args, *tester_tests],
            "timeout_seconds": profile.timeout_seconds,
            "note": (
                "Before anything is sent, AIDO rebuilds a fresh copy from the run's baseline plus the candidate "
                "post-images, runs this verification there and checks the copy afterwards. Controlled invocation, "
                "not a sandbox. If it does not pass, nothing is sent."
            ),
        },
        "authority": {
            "source_transmission": (
                "The reviewer model receives the original task, the complete diff of the candidate and AIDO's fresh "
                "verification output" + (
                    ", and may read files of the fresh candidate copy read-only."
                    if config.reviewer.tools == "read_only"
                    else ". It has no tools."
                )
            ),
            "implementer_invoked": False,
            "orchestrator_git_writes": "none",
            "real_repository_writes": "none",
            "run_records_modified": "none (the run's result, original review, decision and apply records stay as they are)",
        },
        "warnings": c.warnings,
        "approval_ttl_minutes": int(rd.APPROVAL_TTL.total_seconds() // 60),
    }


def start_review(
    run_dir: Path,
    review_config_path: Path | None = None,
    *,
    project_path: Path | None = None,
    run_reviewer: int | None = None,
    require_run_reviewer: bool = False,
) -> Path:
    """Exactly one of ``review_config_path`` (a review YAML), ``project_path``
    (the reviewer role of a project profile) or ``run_reviewer`` (the index of
    a required reviewer of the run itself: the recovery of a missing review). With
    ``require_run_reviewer`` the reviewer model must be the run's own configured
    reviewer: no other model is substituted silently (agent-do's recovery)."""
    if sum(x is not None for x in (review_config_path, project_path, run_reviewer)) != 1:
        raise _refuse("usage", "pass exactly one of a review config or a project")
    source = None
    if run_reviewer is not None:
        raw, source = review_config_from_run(run_dir, run_reviewer)
    elif project_path is not None:
        raw, source = review_config_from_project(project_path)
    else:
        try:
            raw = review_config_path.read_bytes()
        except OSError:
            raise _refuse("review_config_invalid", "the review config is not readable") from None
    review_id = rd.new_run_id()
    try:
        with operation_lock("run", run_dir, operation="agent-review-start", run_dir=run_dir):
            plan = build_review_plan(run_dir, review_id, raw, review_config_path, source)
            if require_run_reviewer and plan["reviewer"]["model"] != plan["run_reviewer_model"]:
                raise _refuse(
                    "reviewer_differs_from_run",
                    f"the project's reviewer is {plan['reviewer']['model']} but this run's reviewer is "
                    f"{plan['run_reviewer_model']}; AIDO does not substitute a model here. Start the review "
                    "explicitly with agent-review-start --review-config <file> if you want another reviewer",
                )
            if project_path is not None:
                _check_project_endpoint(run_dir, project_path, plan)
            review_dir = run_dir / rd.REVIEWS_DIR / review_id
            review_dir.mkdir(parents=True)
            rd.write_once(review_dir / rd.REVIEW_CONFIG_FILE, raw)
            rd.write_json_once(review_dir / rd.REVIEW_PLAN_FILE, plan)
    except AgentLockBusy as exc:
        raise _from(exc) from None
    return review_dir


def _run_dir_of(review_dir: Path) -> Path:
    run_dir = review_dir.resolve().parent.parent
    if review_dir.resolve().parent.name != rd.REVIEWS_DIR or not (run_dir / rd.PLAN_FILE).is_file():
        raise _refuse("not_a_review", "the review directory is not inside an agent run's reviews/ directory")
    return run_dir


def render_review_plan(plan: dict) -> str:
    s = plan["subject"]
    ctx = plan["context"]
    ep = plan["provider"]["endpoint"]
    rev = plan["reviewer"]
    lines = [
        f"REVIEWER-ONLY SESSION PLAN  review {plan['review_id']}  of run {plan['run_id']}",
        "",
        f"CANDIDATE  task: {ctx['task_title']}",
        f"  implemented by {ctx['implementer_model']} ({ctx['correction_rounds_used']} correction round(s)); the implementer is NOT invoked again",
        f"  baseline HEAD {s['baseline_head']}",
        *(
            f"  - {p}  " + (f"{v['pre_sha256'][:12]} -> " if v.get("pre_sha256") else "NEW FILE -> ") + v["post_sha256"][:12]
            for p, v in s["candidate"].items()
        ),
        f"  diff SHA-256 {s['diff_sha256']}",
        f"  original verification {s['verification']['label']}: passed (output {s['verification']['output_sha256'][:12]})",
        f"  original review: {ctx['original_review']['status']} ({ctx['original_review']['model']})"
        + (f", {ctx['original_review']['verdict']}" if ctx["original_review"].get("verdict") else "")
        + " — NOT sent to the new reviewer",
        f"  run stage: {plan['run_stage_at_review_start']}. {plan['advisory_note']}",
        *_source_lines(plan),
        *(f"  NOTE: {w}" for w in plan["warnings"]),
        "",
        "RE-VERIFICATION: " + " ".join(plan["verification"]["argv"]) + f"  (timeout {plan['verification']['timeout_seconds']} s)",
        "  " + plan["verification"]["note"],
        "",
        f"ENDPOINT  {ep['scheme']}://{ep['host']}:{ep['port']}{ep['base_path']}"
        + ("" if ep["transport_tls"] else "   NOT TLS-ENCRYPTED")
        + ("   (from the run's config)" if plan["inherited_from_run_config"]["provider"] else ""),
        *render_role("REVIEWER", rev, plan["harness"]["pi_version"]),
        f"  tools: {rev['tools']}, at most 2 attempts",
        "  per attempt: " + ", ".join(f"{k}={v}" for k, v in rev["budgets_per_attempt"].items()),
        "",
        "SOURCE TRANSMISSION: " + plan["authority"]["source_transmission"],
        "GIT / REPOSITORY: no Git write and no write to your repository; the run's records are not modified.",
    ]
    return "\n".join(lines)


def _source_lines(plan: dict) -> list[str]:
    lines = []
    src = plan.get("review_config_source") or {}
    if src.get("kind") == "project_profile":
        lines.append(f"  review config: the reviewer role of project profile {src['profile_path']} (sha256 {src['profile_sha256'][:12]})")
    if src.get("kind") == "run_reviewer":
        lines.append(f"  review config: required reviewer {src['label']} of the run itself (its frozen config)")
    if "completes_required_reviewer" in plan:
        label = plan["completes_required_reviewer"]
        lines.append(
            f"  completes the required review of {label}" if label else
            "  NOTE: this reviewer is NOT one of the run's required reviewers (model and endpoint must both match); its "
            "review is shown at acceptance but does not complete a missing required review"
        )
        return lines
    run_model = plan.get("run_reviewer_model")
    if run_model and run_model != plan["reviewer"]["model"]:
        lines.append(f"  NOTE: this reviewer ({plan['reviewer']['model']}) is NOT the run's configured reviewer ({run_model})")
    return lines


def _read_review_plan(review_dir: Path) -> tuple[bytes, dict]:
    try:
        raw = (review_dir / rd.REVIEW_PLAN_FILE).read_bytes()
        import json

        plan = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise _refuse("record_unreadable", "the review plan is missing or unreadable") from None
    if plan.get("schema") != REVIEW_PLAN_SCHEMA:
        raise _refuse("record_unreadable", "unsupported review plan schema")
    return raw, plan


def _check_bindings(review_dir: Path, plan: dict) -> tuple:
    run_dir = _run_dir_of(review_dir)
    cfg_bytes = (review_dir / rd.REVIEW_CONFIG_FILE).read_bytes()
    if sha256_bytes(cfg_bytes) != plan["review_config_sha256"]:
        raise _refuse("review_config_changed", "the review's frozen config no longer matches its plan")
    config, _ = _effective(run_dir, cfg_bytes, review_dir / rd.REVIEW_CONFIG_FILE)
    try:
        c = load_candidate(run_dir)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    if candidate_subject(c) != plan["subject"]:
        raise _refuse("candidate_changed", "the run's candidate is no longer exactly the subject this review was planned for")
    shown = {"endpoint_id": plan["reviewer"].get("endpoint_id"), "endpoint": plan["provider"]["endpoint"], "model": plan["reviewer"]["model"]}
    if shown != _bound_destination(config):
        raise _refuse(
            "review_destination_mismatch",
            "the review plan shows another destination than the one its reviewer is routed to; nothing was sent. "
            "Start a new review",
        )
    return run_dir, config, c, cfg_bytes


def _bound_destination(config) -> dict:
    """The reviewer's destination as a review plan records it (Controlled Mode
    has one endpoint and records no endpoint id)."""
    dest = role_destination(config, config.reviewer)
    return dest if config.workspace is not None else {**dest, "endpoint_id": None}


def approve_review(review_dir: Path, *, ask: Ask, out: Out, environ: dict | None = None) -> str:
    env = os.environ if environ is None else environ
    stage = rd.derive_review_stage(review_dir)
    if stage != "awaiting_review_approval":
        raise _refuse("wrong_stage", f"this review is at stage {stage!r}, not awaiting_review_approval")
    shown_bytes, plan = _read_review_plan(review_dir)
    run_dir, config, _c, cfg_bytes = _check_bindings(review_dir, plan)
    out(render_review_plan(plan))
    now = run_stage_now(run_dir, plan)
    if now["run_decided_after_review_plan"]:
        out(f"\nNOTE: the run is now at stage {now['run_stage_at_review_run']!r}. {ADVISORY_AFTER_DECISION_NOTE}")
    check_destinations(config, env, [config.reviewer])
    out("\n" + destination_check_text(config, [config.reviewer]))
    ep = plan["provider"]["endpoint"]
    fields = interactive_consent(
        ask=ask, out=out, what="this reviewer-only session", models=plan["reviewer"]["model"],
        host=ep["host"], tls=ep["transport_tls"],
    )
    if fields is None:
        return "cancelled"
    now_bytes, now_plan = _read_review_plan(review_dir)
    if now_bytes != shown_bytes:
        raise _refuse("subject_changed_during_prompt", "the review plan changed during the prompt; nothing was recorded")
    _check_bindings(review_dir, now_plan)
    record = {
        "schema": REVIEW_APPROVAL_SCHEMA,
        "review_id": plan["review_id"],
        "run_id": plan["run_id"],
        "review_plan_sha256": sha256_bytes(shown_bytes),
        "review_config_sha256": sha256_bytes(cfg_bytes),
        "approved_at": rd.iso(rd.utc_now()),
        "source": "interactive",
        "observed_local_account": account(),
        **({"destination": _bound_destination(config)} if config.workspace is not None else {}),
        **fields,
    }
    if fields["decision"] == "approve":
        record["approval_text"] = REVIEW_APPROVAL_TEXT
    rd.write_json_once(review_dir / rd.REVIEW_APPROVAL_FILE, record)
    out(f"Recorded: {fields['decision']}.")
    return fields["decision"]


def run_review_session(review_dir: Path, *, out: Out, environ: dict | None = None) -> dict:
    env = os.environ if environ is None else environ
    run_dir = _run_dir_of(review_dir)
    try:
        with operation_lock("run", run_dir, operation="agent-review-run", run_dir=review_dir):
            return _run_locked(review_dir, out=out, env=env)
    except AgentLockBusy as exc:
        raise _from(exc) from None


def _run_locked(review_dir: Path, *, out: Out, env) -> dict:
    stage = rd.derive_review_stage(review_dir)
    if stage != "review_approved_ready_to_run":
        raise _refuse("wrong_stage", f"this review is at stage {stage!r}, not review_approved_ready_to_run")
    plan_bytes, plan = _read_review_plan(review_dir)
    run_dir, config, c, _ = _check_bindings(review_dir, plan)
    advisory = run_stage_now(run_dir, plan)
    try:
        identity = ph.harness_identity(config)
    except ph.HarnessSetupError as exc:
        raise _from(exc) from None
    if identity.to_json() != plan["harness"]:
        raise _refuse("harness_changed", "the Pi harness, node or AIDO guard changed since the review plan; start a new review")
    _validate_commands(config)
    routes = resolve_routes(config, env, [config.reviewer])
    route = routes[config.role_endpoint_id(config.reviewer)]
    base_url, api_key = route.base_url, route.api_key
    rd.write_json_once(
        review_dir / rd.REVIEW_STARTED_FILE,
        {"started_at": rd.iso(rd.utc_now()), "review_plan_sha256": sha256_bytes(plan_bytes)},
    )
    if advisory["run_decided_after_review_plan"]:
        out(f"[review {plan['review_id']}] NOTE: the run is now at stage {advisory['run_stage_at_review_run']!r}. {ADVISORY_AFTER_DECISION_NOTE}")
    out(f"[review {plan['review_id']}] re-verifying the unchanged candidate of run {plan['run_id']} in a fresh copy...")
    try:
        verified = verify_candidate(
            review_dir, config, "review",
            baseline_root=run_dir / "baseline", manifest=c.manifest, post_images=c.post_images,
            cwd_kind="fresh_candidate_copy_for_review", extra_targets=sorted(c.result.get("tester_files") or {}),
        )
    except AgentWorkspaceRefused as exc:
        raise _from(exc) from None
    record = verified["record"]
    out(
        f"[verification] AIDO ran {config.verification.command}: {'PASSED' if record['command_passed'] else 'FAILED'} "
        f"(exit {record['return_code']})"
        + ("" if record["candidate_consistent_after_verification"] else "; the copy is no longer the candidate: "
           + copy_inconsistency_text(record["copy_check_after_verification"]))
    )
    result = {
        "schema": REVIEW_RESULT_SCHEMA,
        "review_id": plan["review_id"],
        "run_id": plan["run_id"],
        "review_plan_sha256": sha256_bytes(plan_bytes),
        "subject_sha256": rd.sha256_hex(rd.canonical_json(plan["subject"])),
        "verification": record,
        "implementer_invoked": False,
        "advisory_only_at_plan": plan["advisory_only"],
        **advisory,
        "orchestrator_committed": False,
        "orchestrator_pushed": False,
        "real_repository_written": False,
        "run_records_modified": False,
        "wait_policy": ph.WAIT_POLICY,
    }
    if not record["passed"]:
        result["status"] = (
            "verification_mutated_candidate" if record["command_passed"] else "verification_failed"
        )
        result["review"] = {"status": "skipped", "reason": "AIDO's re-verification of the candidate did not pass; nothing was sent"}
    else:
        guard_path = review_dir / "harness" / "pi_guard.js"
        rd.write_once(guard_path, ph.GUARD_SOURCE.read_bytes())
        agent_root = Path(tempfile.mkdtemp(prefix="aido-review-"))
        ctx = Ctx(
            run_dir=review_dir,
            config=config,
            plan=plan,
            identity=identity,
            base_url=base_url,
            api_key=api_key,
            agent_root=agent_root,
            session_root=verified["copy_dir"].resolve(),
            guard_path=guard_path,
            scrub=ph.make_scrubber(route_secrets(routes)),
            out=out,
            task_text=c.inputs.task_text,
            routes=routes,
        )
        try:
            review = run_review(
                ctx,
                changed=[ch.__dict__ for ch in c.changes],
                diff_text=c.diff_text,
                verification=record,
                verification_text=verified["text"],
                rounds_used=int(c.result.get("correction_rounds_used") or 0),
                cwd=verified["copy_dir"].resolve(),
                manifest=c.manifest,
                post_images=c.post_images,
            )
        finally:
            shutil.rmtree(agent_root, ignore_errors=True)
        result["secret_scrubbed_files"] = _scrub_pi_files(ctx)
        result["review"] = review
        result["status"] = "reviewed" if review["status"] == "valid" else f"review_{review['status']}"
        out(
            f"[review] {review['status']}"
            + (f": {review['verdict']} with {review['findings']} finding(s)" if review["status"] == "valid" else "")
        )
    result["finished_at"] = rd.iso(rd.utc_now())
    rd.write_json_once(review_dir / rd.REVIEW_RESULT_FILE, result)
    return result


def review_status_text(review_dir: Path) -> str:
    stage = rd.derive_review_stage(review_dir)
    _raw, plan = _read_review_plan(review_dir)
    nxt = {
        "awaiting_review_approval": f"ai-dev-orchestrator agent-review-approve --review-dir \"{review_dir}\"",
        "review_approved_ready_to_run": f"ai-dev-orchestrator agent-review-run --review-dir \"{review_dir}\" --transmit-approved-source --real-agent",
        "review_approval_expired": "start a new review (agent-review-start); the approval expired before the review started",
    }.get(stage)
    if nxt is None:
        run_stage = rd.derive_stage(_run_dir_of(review_dir))
        nxt = (
            f"ai-dev-orchestrator agent-accept --run-dir \"{_run_dir_of(review_dir)}\""
            if stage == "review_completed" and run_stage == "awaiting_acceptance"
            else "(terminal; nothing further)"
        )
    text = f"review stage: {stage}  (reviewer {plan['reviewer']['model']}, run {plan['run_id']})\nnext:  {nxt}"
    if stage == "review_completed":
        res = rd.read_json(review_dir / rd.REVIEW_RESULT_FILE)
        v = res["verification"]
        text += f"\nre-verification: {'PASSED' if v['passed'] else 'FAILED'} (exit {v['return_code']})"
        review = res.get("review", {})
        text += f"\nresult: {res['status']}"
        for a in review.get("attempts", []):
            text += (
                f"\n  attempt {a['attempt']}: {a.get('classification', a['harness_outcome'])} — {a.get('detail')}, "
                f"{a.get('turns')} turn(s), {a.get('duration_seconds')} s, output tokens "
                f"{a.get('usage_output_tokens') if a.get('usage_output_tokens') is not None else 'unknown'}"
            )
        if review.get("status") == "valid":
            import json

            body = json.loads((review_dir / review["review_file"]).read_text(encoding="utf-8"))
            text += "\n" + "\n".join(
                render_review({"kind": "review_only", "id": plan["review_id"], "model": review["model"], "body": body})
            )
        if res.get("advisory_only", plan["advisory_only"]):
            text += "\n(advisory only: the run's recorded decision is unchanged)"
            if res.get("run_decided_after_review_plan"):
                text += "\n(" + ADVISORY_AFTER_DECISION_NOTE + ")"
    return text
