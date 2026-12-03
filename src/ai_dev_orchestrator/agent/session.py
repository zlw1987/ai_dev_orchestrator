"""The supervised agent session (P1-AGENT-1, corrected by P1-AGENT-2).

Four human-visible steps, each a separate invocation:

1. ``agent-start``  (offline) — prove the workspace, pin the harness, write the
   session plan: task, repository HEAD, editable files, commands, models, the
   reasoning parameters each model will actually receive, endpoint, budgets,
   correction bound. Reads no credential.
2. ``agent-approve`` (interactive) — ONE human decision authorizes the whole
   bounded session. The plan, task and config bytes shown are re-read after
   the prompt and must be unchanged; the record binds all three digests.
3. ``agent-run``   — consumes the approval once and runs, without further
   human interruption: implementer harness session(s) in a disposable copy,
   AIDO's own frozen verification in a FRESH copy built from the baseline plus
   the candidate post-images (and checked again after verification), up to
   ``correction.max_rounds`` correction rounds fed with AIDO-observed
   failures, then one independent review by a different model, also checked
   for candidate consistency afterwards. Writes the session result and a
   write-once snapshot of the verified candidate.
4. ``agent-accept`` (interactive) — the human's final decision on the exact
   candidate. Everything displayed is re-derived and cross-checked from the run
   directory first, and re-checked after the prompt; the decision binds the
   digest of that exact subject. Accept applies the bound post-images to the
   real repository (uncommitted), re-runs verification there, and reports the
   truthful terminal state (verified / verification failed / partial / refused).

Reviewer-only sessions on an existing verified candidate live in
:mod:`ai_dev_orchestrator.agent.review_session` (F-3).

Operations on one canonical repository and on one run directory are
serialized by OS-released locks (:mod:`ai_dev_orchestrator.agent.locks`).

No Git write, no commit, no push, no PR, no deployment, anywhere.
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.candidate import (
    Candidate,
    CandidateIntegrityError,
    FrozenInputs,
    acceptance_subject,
    collect_reviews,
    load_candidate,
    read_frozen_inputs,
    subject_sha256,
)
from ai_dev_orchestrator.agent.config import AgentConfigError, AgentSessionConfig, load_agent_config
from ai_dev_orchestrator.agent.locks import AgentLockBusy, operation_lock
from ai_dev_orchestrator.agent.workspace import (
    AgentWorkspaceRefused,
    ChangeSet,
    apply_accepted_changes,
    check_copy,
    copy_inconsistency_text,
    copy_tracked_files,
    detect_changes,
    is_inside,
    materialize_candidate,
    observe_workspace,
    read_editable_baseline,
    repository_status,
    sha256_bytes,
)

PLAN_SCHEMA = "aido-agent-session-plan.v2"
APPROVAL_SCHEMA = "aido-agent-session-approval.v2"
RESULT_SCHEMA = "aido-agent-session-result.v2"
DECISION_SCHEMA = "aido-agent-acceptance-decision.v2"
APPLY_SCHEMA = "aido-agent-apply-result.v2"

BASE_URL_ENV = "AIDO_LITELLM_BASE_URL"
KEY_ENV = "AIDO_LITELLM_API_KEY"
MAX_TASK_BYTES = 32 * 1024

APPROVAL_TEXT = (
    "I approve this bounded agent session: the task, the source transmission to the two "
    "named models at the named endpoint, and the listed command executions, as shown."
)
CONTINUABLE = ("completed", "provider_output_exhausted", "tool_budget_exhausted")
REVIEW_RETRY_ELIGIBLE = ("provider_output_exhausted", "unusable_output")

Ask = Callable[[str], str]
Out = Callable[[str], None]


class AgentSessionRefused(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def _refuse(category: str, message: str) -> AgentSessionRefused:
    return AgentSessionRefused(category, message)


def _from(exc: Exception) -> AgentSessionRefused:
    return AgentSessionRefused(getattr(exc, "category", type(exc).__name__), str(exc))


# -- start ---------------------------------------------------------------------


def _validate_commands(config: AgentSessionConfig) -> None:
    for cid, profile in config.commands.items():
        exe = profile.executable
        if not os.path.isfile(exe):
            raise _refuse("command_executable_missing", f"command {cid!r}: executable does not exist")
        if is_inside(exe, config.workspace_path) or is_inside(exe, config.runs_root):
            raise _refuse("command_executable_inside_workspace", f"command {cid!r}: executable must be outside the workspace and runs root")


def _endpoint_json(config: AgentSessionConfig) -> dict:
    e = config.provider.endpoint
    return {"scheme": e.scheme, "host": e.host, "port": e.port, "base_path": e.base_path, "transport_tls": e.scheme == "https"}


def role_plan(role, identity: ph.HarnessIdentity) -> dict:
    return {
        "model": role.model,
        "thinking": role.thinking,
        "reasoning": ph.reasoning_wire(role, identity.pi_version),
        "context_window": role.context_window,
        "max_output_tokens_sent_as_max_completion_tokens": role.max_output_tokens,
    }


def build_plan(config: AgentSessionConfig, config_raw: bytes, task_text: str, run_id: str) -> dict:
    obs = observe_workspace(config)
    editable = read_editable_baseline(obs, config.editable_paths)
    identity = ph.harness_identity(config)
    _validate_commands(config)
    title = next((line.strip("# ").strip() for line in task_text.splitlines() if line.strip()), "")[:120]
    return {
        "schema": PLAN_SCHEMA,
        "run_id": run_id,
        "created_at": rd.iso(rd.utc_now()),
        "task": {"title": title, "sha256": sha256_bytes(task_text.encode("utf-8")), "chars": len(task_text)},
        "agent_config_sha256": sha256_bytes(config_raw),
        "workspace": {
            "path": obs.root,
            "head": obs.head,
            "tracked_files": len(obs.tracked),
            "editable": editable,
        },
        "authority": {
            "source_transmission": (
                "The implementer model may read any tracked file of the repository copy through "
                "read-only tools and receives the task text; the reviewer model receives the task, "
                "the complete diff and AIDO's verification output, and may read files of the verified "
                "copy read-only" + ("" if config.reviewer.tools == "read_only" else " (disabled: reviewer has no tools)") + "."
            ),
            "editable_paths": list(config.editable_paths),
            "commands": {
                cid: {
                    "argv": [p.executable, *p.args],
                    "timeout_seconds": p.timeout_seconds,
                    "max_output_bytes": p.max_output_bytes,
                    "description": p.description,
                }
                for cid, p in config.commands.items()
            },
            "verification_command": config.verification.command,
            "verification_location": (
                "AIDO runs its verification in a fresh copy of the baseline with the candidate's "
                "post-images applied, and checks the copy again afterwards"
            ),
            "commands_note": "Commands run repository-controlled code in session copies; controlled invocation, not a sandbox.",
            "orchestrator_git_writes": "none (no stage, commit, branch, push or PR)",
            "real_repository_writes": "only after the final human acceptance: the exact accepted post-images, uncommitted",
        },
        "harness": identity.to_json(),
        "provider": {"kind": config.provider.kind, "endpoint": _endpoint_json(config)},
        "implementer": {
            **role_plan(config.implementer, identity),
            "budgets_per_round": config.implementer.budgets.model_dump(),
        },
        "reviewer": {
            **role_plan(config.reviewer, identity),
            "tools": config.reviewer.tools,
            "budgets_per_attempt": config.reviewer.budgets.model_dump(),
            "max_attempts": 2,
        },
        "correction": {"max_rounds": config.correction.max_rounds},
        "approval_ttl_minutes": int(rd.APPROVAL_TTL.total_seconds() // 60),
    }


def start_session(config_path: Path, task_path: Path) -> Path:
    try:
        config, raw = load_agent_config(config_path)
    except AgentConfigError as exc:
        raise _refuse("config_invalid", str(exc)) from None
    try:
        task_bytes = task_path.read_bytes()
        task_text = task_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise _refuse("task_unreadable", "the task file is not readable UTF-8 text") from None
    if not task_text.strip() or len(task_bytes) > MAX_TASK_BYTES:
        raise _refuse("task_invalid", f"the task must be non-empty and at most {MAX_TASK_BYTES} bytes")
    runs_root = Path(config.runs_root)
    run_id = rd.new_run_id()
    try:
        with operation_lock("workspace", config.workspace_path, operation="agent-start"):
            plan = build_plan(config, raw, task_text, run_id)
    except (AgentWorkspaceRefused, ph.HarnessSetupError, AgentLockBusy) as exc:
        raise _from(exc) from None
    runs_root.mkdir(parents=True, exist_ok=True)
    run_dir = runs_root / run_id
    run_dir.mkdir()
    rd.write_once(run_dir / rd.CONFIG_FILE, raw)
    rd.write_once(run_dir / rd.TASK_FILE, task_bytes)
    rd.write_json_once(run_dir / rd.PLAN_FILE, plan)
    return run_dir


# -- rendering -----------------------------------------------------------------


def render_role(label: str, role: dict, pi_version: str | None) -> list[str]:
    r = role["reasoning"]
    lines = [f"{label}  {role['model']} via Pi {pi_version}"]
    clamp = f" (Pi clamps it to {r['pi_thinking_level']})" if r["clamped"] else ""
    lines.append(f"  thinking: configured {r['configured_thinking']}{clamp} -> {r['summary']}")
    if not r["derivation_verified_for_this_pi_version"]:
        lines.append(f"  (UNVERIFIED for Pi {pi_version}: AIDO's reasoning derivation was checked against Pi 1.7.0 only)")
    return lines


def render_plan(plan: dict, task_text: str) -> str:
    imp, rev = plan["implementer"], plan["reviewer"]
    ep = plan["provider"]["endpoint"]
    pi_version = plan["harness"]["pi_version"]
    lines = [
        f"AGENT SESSION PLAN  run {plan['run_id']}",
        "",
        "TASK (as written by the human):",
        *("  | " + l for l in task_text.splitlines()),
        "",
        f"REPOSITORY  {plan['workspace']['path']}",
        f"  HEAD {plan['workspace']['head']}   tracked files: {plan['workspace']['tracked_files']}",
        "  The agent works in a disposable copy; your repository changes only if you accept at the end.",
        "EDITABLE FILES (the only files the agent may change):",
        *(f"  - {p}" for p in plan["authority"]["editable_paths"]),
        "COMMANDS the agent may run (fixed argv, no shell) and AIDO's verification:",
        *(
            f"  - {cid}: {' '.join(c['argv'])}  (timeout {c['timeout_seconds']} s)"
            + ("   <- AIDO verification" if cid == plan["authority"]["verification_command"] else "")
            for cid, c in plan["authority"]["commands"].items()
        ),
        "  " + plan["authority"]["verification_location"] + ".",
        "  " + plan["authority"]["commands_note"],
        "",
        f"ENDPOINT  {ep['scheme']}://{ep['host']}:{ep['port']}{ep['base_path']}"
        + ("" if ep["transport_tls"] else "   NOT TLS-ENCRYPTED"),
        *render_role("IMPLEMENTER", imp, pi_version),
        "  per round: " + ", ".join(f"{k}={v}" for k, v in imp["budgets_per_round"].items()),
        f"  correction rounds after a failed AIDO verification: up to {plan['correction']['max_rounds']}",
        *render_role("REVIEWER", rev, pi_version),
        f"  tools: {rev['tools']}, at most 2 attempts",
        "  per attempt: " + ", ".join(f"{k}={v}" for k, v in rev["budgets_per_attempt"].items()),
        "",
        "SOURCE TRANSMISSION: " + plan["authority"]["source_transmission"],
        "GIT: " + plan["authority"]["orchestrator_git_writes"],
    ]
    return "\n".join(lines)


# -- approve -------------------------------------------------------------------


def _authority(config: AgentSessionConfig):
    from ai_dev_orchestrator.review.egress import ReviewerEndpointAuthority

    return ReviewerEndpointAuthority.from_config(config.provider.endpoint)


def check_base_url(config: AgentSessionConfig, base_url: str | None) -> str:
    """The environment base URL must be exactly the authorized endpoint."""
    from ai_dev_orchestrator.review.egress import check_reviewer_destination, reviewer_request_url
    from ai_dev_orchestrator.review.models import ReviewerEgressRefused

    if not base_url or not base_url.strip():
        raise _refuse("endpoint_env_missing", f"{BASE_URL_ENV} is not set")
    try:
        check_reviewer_destination(reviewer_request_url(base_url), _authority(config))
    except ReviewerEgressRefused as exc:
        raise _refuse("endpoint_mismatch", f"{BASE_URL_ENV} does not match provider.endpoint ({exc})") from None
    return base_url.rstrip("/")


def load_config_bytes(raw: bytes, path: Path) -> AgentSessionConfig:
    try:
        config, loaded = load_agent_config(path)
    except AgentConfigError as exc:
        raise _refuse("config_invalid", str(exc)) from None
    if loaded != raw:
        raise _refuse("config_changed", "the run's frozen config changed while it was read")
    return config


def _frozen(run_dir: Path, *, plan_schema: str = PLAN_SCHEMA) -> tuple[FrozenInputs, AgentSessionConfig]:
    try:
        inputs = read_frozen_inputs(run_dir)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    if inputs.plan.get("schema") != plan_schema:
        raise _refuse("plan_schema_unsupported", f"this run's plan is {inputs.plan.get('schema')!r}; start a new session")
    return inputs, load_config_bytes(inputs.config_bytes, run_dir / rd.CONFIG_FILE)


def account() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "(unknown)"


def interactive_consent(*, ask: Ask, out: Out, what: str, models: str, host: str, tls: bool) -> dict | None:
    """approve/reject, then 'transmit' and (for http) 'plaintext'. Returns the
    record fields, or None when cancelled (nothing is recorded then)."""
    answer = ask(f"\nType 'approve' to authorize {what}, 'reject' to decline, anything else to cancel: ").strip()
    if answer not in ("approve", "reject"):
        out("Cancelled. Nothing was recorded.")
        return None
    fields: dict = {"decision": answer}
    if answer == "approve":
        if ask(f"Type 'transmit' to confirm sending repository source to {models} at {host}: ").strip() != "transmit":
            out("Cancelled. Nothing was recorded.")
            return None
        fields["transmission_confirmed"] = True
        if not tls:
            if ask("This endpoint is NOT TLS-ENCRYPTED. Type 'plaintext' to accept that: ").strip() != "plaintext":
                out("Cancelled. Nothing was recorded.")
                return None
            fields["plaintext_acknowledged"] = True
    return fields


def approve_session(run_dir: Path, *, ask: Ask, out: Out, environ: dict | None = None) -> str:
    env = os.environ if environ is None else environ
    stage = rd.derive_stage(run_dir)
    if stage != "awaiting_session_approval":
        raise _refuse("wrong_stage", f"this run is at stage {stage!r}, not awaiting_session_approval")
    shown, config = _frozen(run_dir)
    plan = shown.plan
    out(render_plan(plan, shown.task_text))
    check_base_url(config, env.get(BASE_URL_ENV))
    out(f"\n[OK] {BASE_URL_ENV} matches the endpoint above (the key is not read here).")
    ep = plan["provider"]["endpoint"]
    fields = interactive_consent(
        ask=ask, out=out, what="this whole agent session",
        models=f"{plan['implementer']['model']} and {plan['reviewer']['model']}",
        host=ep["host"], tls=ep["transport_tls"],
    )
    if fields is None:
        return "cancelled"
    # R-1: the exact plan, task and config shown must still be what is on disk.
    try:
        now = read_frozen_inputs(run_dir)
    except CandidateIntegrityError as exc:
        raise _refuse("subject_changed_during_prompt", f"the session changed during the prompt ({exc}); nothing was recorded") from None
    if (now.plan_bytes, now.task_bytes, now.config_bytes) != (shown.plan_bytes, shown.task_bytes, shown.config_bytes):
        raise _refuse("subject_changed_during_prompt", "the plan, task or config changed during the prompt; nothing was recorded")
    record = {
        "schema": APPROVAL_SCHEMA,
        "run_id": plan["run_id"],
        "plan_sha256": shown.plan_sha256,
        "task_sha256": shown.task_sha256,
        "agent_config_sha256": shown.config_sha256,
        "approved_at": rd.iso(rd.utc_now()),
        "source": "interactive",
        "observed_local_account": account(),
        **fields,
    }
    if fields["decision"] == "approve":
        record["approval_text"] = APPROVAL_TEXT
    rd.write_json_once(run_dir / rd.APPROVAL_FILE, record)
    out(f"Recorded: {fields['decision']}.")
    return fields["decision"]


# -- run -----------------------------------------------------------------------


@dataclass
class Ctx:
    run_dir: Path
    config: AgentSessionConfig
    plan: dict
    identity: ph.HarnessIdentity
    base_url: str
    api_key: str
    agent_root: Path
    session_root: Path
    guard_path: Path
    scrub: Callable[[str], str]
    out: Out
    task_text: str


def verify_in(run_dir: Path, config: AgentSessionConfig, label: str, cwd: Path, *, cwd_kind: str) -> dict:
    """Run AIDO's frozen verification command once in ``cwd`` and record it."""
    from ai_dev_orchestrator.verification.runner import (
        decode_verification_output,
        run_configured_verification,
        validate_verification_executable,
    )

    profile = config.commands[config.verification.command]
    exe = validate_verification_executable(profile.executable, workspace_root=str(cwd))
    execution = run_configured_verification(
        executable=exe,
        args=list(profile.args),
        cwd=str(cwd),
        timeout_seconds=profile.timeout_seconds,
        max_output_bytes=profile.max_output_bytes,
    )
    text, _ = decode_verification_output(execution.output_bytes)
    out_file = run_dir / "verification" / f"{label}.output.txt"
    rd.write_once(out_file, execution.output_bytes)
    record = {
        "label": label,
        "command_id": config.verification.command,
        "argv": list(execution.argv),
        "cwd_kind": cwd_kind,
        "passed": execution.passed,
        "completed": execution.completed,
        "timed_out": execution.timed_out,
        "output_limit_exceeded": execution.output_limit_exceeded,
        "return_code": execution.return_code,
        "output_complete": execution.output_complete,
        "output_sha256": sha256_bytes(execution.output_bytes),
        "output_file": str(out_file.relative_to(run_dir)).replace("\\", "/"),
        "orchestrator_executed": True,
        "child_effects": "not sandboxed",
    }
    return {"record": record, "text": text}


def verify_candidate(
    run_dir: Path,
    config: AgentSessionConfig,
    label: str,
    *,
    baseline_root: Path,
    manifest: dict,
    post_images: dict[str, bytes],
    cwd_kind: str,
) -> dict:
    """R-2: verify exactly "baseline + candidate" and prove it stayed that.

    A fresh copy is built from the baseline bytes (checked against the
    manifest) with the candidate post-images overlaid, the verification runs
    there, and the copy is compared again afterwards. ``passed`` is true only
    when the command passed AND the copy is still exactly the candidate: no
    tracked file changed and no new file appeared outside the ignored test
    caches. Nothing in the copy is ever applied."""
    copy_dir = run_dir / "verify" / label
    materialize_candidate(copy_dir, baseline_root, manifest, post_images)
    done = verify_in(run_dir, config, label, copy_dir, cwd_kind=cwd_kind)
    record = done["record"]
    after = check_copy(copy_dir, manifest, post_images)
    record.update(
        {
            "copy_dir": str(copy_dir.relative_to(run_dir)).replace("\\", "/"),
            "command_passed": record["passed"],
            "candidate_consistent_after_verification": after["consistent"],
            "copy_check_after_verification": after,
            "candidate_post_sha256": {p: sha256_bytes(b) for p, b in sorted(post_images.items())},
        }
    )
    record["passed"] = bool(record["command_passed"] and after["consistent"])
    rd.write_json_once(run_dir / "verification" / f"{label}.json", record)
    return {"record": record, "text": done["text"], "copy_dir": copy_dir}


def run_harness(
    ctx: Ctx,
    *,
    label: str,
    role: str,
    prompt: str,
    tools: list[str],
    continue_session: str | None,
    system_append: str,
    session_dir: Path,
    cwd: Path,
) -> ph.HarnessOutcome:
    role_cfg = ctx.config.implementer if role == "implementer" else ctx.config.reviewer
    ev = ctx.run_dir / label
    ev.mkdir(parents=True, exist_ok=False)
    agent_dir = ctx.agent_root / label.replace("/", "_")
    ph.prepare_agent_dir(agent_dir, base_url=ctx.base_url, role=role_cfg, config=ctx.config)
    audit = ev / "audit.jsonl"
    commands = role == "implementer" and ph.COMMAND_TOOL in tools
    policy = ph.build_guard_policy(
        role=role,
        workspace_root=cwd,
        allowed_tools=tools,
        editable=list(ctx.config.editable_paths),
        config=ctx.config,
        budgets=role_cfg.budgets,
        audit_log=audit,
        commands=commands,
    )
    policy_bytes = json.dumps(policy, indent=1).encode("utf-8")
    rd.write_once(ev / "guard-policy.json", policy_bytes)
    append = ev / "system-append.md"
    rd.write_once(append, system_append.encode("utf-8"))
    rd.write_once(ev / "prompt.md", prompt.encode("utf-8"))
    session_dir.mkdir(parents=True, exist_ok=True)
    argv = ph.build_pi_argv(
        ctx.identity,
        agent_dir=agent_dir,
        session_dir=session_dir,
        guard_path=ctx.guard_path,
        model=role_cfg.model,
        thinking=role_cfg.thinking,
        tools=tools,
        continue_session=continue_session,
        system_append=append,
    )
    rd.write_json_once(ev / "argv.json", {"argv": argv, "cwd": str(cwd)})
    wire = ph.reasoning_wire(role_cfg, ctx.identity.pi_version)
    ctx.out(
        f"[{label}] {role} {role_cfg.model}: running (wall {role_cfg.budgets.wall_clock_seconds} s, "
        f"idle {role_cfg.budgets.idle_timeout_seconds} s; thinking {wire['summary']})..."
    )
    outcome = ph.run_pi_session(
        argv=argv,
        env=ph.build_pi_env(api_key=ctx.api_key, policy_file=ev / "guard-policy.json"),
        cwd=cwd,
        stdin_text=prompt,
        evidence_dir=ev,
        budgets=role_cfg.budgets,
        audit_log=audit,
        policy_sha256=sha256_bytes(policy_bytes),
        session_dir=session_dir,
        scrub=ctx.scrub,
        progress=lambda line: ctx.out(f"[{label}] {line}"),
    )
    rd.write_json_once(ev / "outcome.json", outcome.to_json())
    rd.write_once(ev / "final-message.txt", outcome.final_text.encode("utf-8"))
    ctx.out(
        f"[{label}] {outcome.outcome}: {outcome.detail}; turns {outcome.turns}, tools "
        f"{sum(outcome.tool_executions.values())} (blocked {outcome.blocked_tool_calls}), "
        f"commands {outcome.command_runs}, {outcome.duration_seconds:.0f} s, output tokens "
        f"{outcome.usage_output_tokens if outcome.usage_output_tokens is not None else 'unknown'}"
    )
    return outcome


def run_review(
    ctx: Ctx,
    *,
    changed: list[dict],
    diff_text: str,
    verification: dict,
    verification_text: str,
    rounds_used: int,
    cwd: Path,
    manifest: dict,
    post_images: dict[str, bytes],
) -> dict:
    """The independent review: at most 2 attempts, unchanged strict parser,
    and a candidate-consistency check of the reviewed copy afterwards (R-2)."""
    from ai_dev_orchestrator.review.models import ReviewParseError, ReviewValidationError, parse_model_review_response

    reviewer_tools = ph.tools_for("reviewer", ctx.identity, reviewer_tools=ctx.config.reviewer.tools)
    base = dict(
        task_text=ctx.task_text,
        changed=changed,
        diff_text=diff_text,
        verification_id=ctx.config.verification.command,
        verification_passed=verification["passed"],
        exit_code=verification["return_code"],
        verification_output=verification_text,
        correction_rounds_used=rounds_used,
    )
    attempts = []
    review: dict | None = None
    for attempt in (1, 2):
        if attempt == 1:
            prompt = pr.reviewer_prompt(**base, tools_available=bool(reviewer_tools))
            tools = reviewer_tools
        else:
            prompt = pr.COMPACT_REVIEW_PROMPT + pr.reviewer_prompt(**base, tools_available=False)
            tools = []
        outcome = run_harness(
            ctx,
            label=f"review/attempt-{attempt}",
            role="reviewer",
            prompt=prompt,
            tools=tools,
            continue_session=None,
            system_append=pr.REVIEWER_SYSTEM_APPEND,
            session_dir=ctx.run_dir / "pi-sessions" / f"reviewer-{attempt}",
            cwd=cwd,
        )
        entry = {
            "attempt": attempt,
            "harness_outcome": outcome.outcome,
            "detail": outcome.detail,
            "duration_seconds": outcome.duration_seconds,
            "turns": outcome.turns,
            "tool_executions": outcome.tool_executions,
            "usage_output_tokens": outcome.usage_output_tokens,
            "last_stop_reason": outcome.last_stop_reason,
        }
        classification = outcome.outcome
        if outcome.outcome == "completed":
            try:
                result = parse_model_review_response(outcome.final_text)
            except (ReviewParseError, ReviewValidationError) as exc:
                classification = "unusable_output"
                entry["parse_error"] = f"{type(exc).__name__}: {exc}"[:600]
            else:
                review_json = result.model_dump(mode="json")
                review_bytes = json.dumps(review_json, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n"
                rd.write_once(ctx.run_dir / "review" / "review.json", review_bytes)
                entry["classification"] = "valid_review"
                attempts.append(entry)
                review = {
                    "status": "valid",
                    "model": ctx.config.reviewer.model,
                    "verdict": result.verdict,
                    "findings": len(result.findings),
                    "blocking_findings": sum(1 for f in result.findings if f.severity in ("blocker", "major")),
                    "attempts": attempts,
                    "review_file": "review/review.json",
                    "review_sha256": sha256_bytes(review_bytes),
                }
                break
        entry["classification"] = classification
        attempts.append(entry)
        if classification not in REVIEW_RETRY_ELIGIBLE:
            break
    if review is None:
        review = {"status": "unavailable", "model": ctx.config.reviewer.model, "attempts": attempts}
    after = check_copy(cwd, manifest, post_images)
    review["reviewed_copy"] = str(cwd.relative_to(ctx.run_dir)).replace("\\", "/")
    review["candidate_consistent_after_review"] = after["consistent"]
    review["copy_check_after_review"] = after
    if review["status"] == "valid" and not after["consistent"]:
        review["status"] = "invalidated"
        review["invalidated_reason"] = "the reviewed copy no longer matched the candidate after the review"
    return review


def _scrub_pi_files(ctx: Ctx) -> int:
    """Scrub the key/base URL from files Pi itself wrote (sessions, stderr)."""
    count = 0
    secrets_ = [ctx.api_key, ctx.base_url]
    for path in list((ctx.run_dir / "pi-sessions").rglob("*")) + list(ctx.run_dir.rglob("stderr.txt")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if any(s and s in text for s in secrets_):
            path.write_text(ctx.scrub(text), encoding="utf-8")
            count += 1
    return count


def read_key(env) -> str:
    api_key = env.get(KEY_ENV, "")
    if not api_key.strip():
        raise _refuse("key_env_missing", f"{KEY_ENV} is not set")
    return api_key


def run_session(run_dir: Path, *, out: Out, environ: dict | None = None) -> dict:
    env = os.environ if environ is None else environ
    try:
        with operation_lock("run", run_dir, operation="agent-run", run_dir=run_dir):
            return _run_session_locked(run_dir, out=out, env=env)
    except AgentLockBusy as exc:
        raise _from(exc) from None


def _run_session_locked(run_dir: Path, *, out: Out, env) -> dict:
    stage = rd.derive_stage(run_dir)
    if stage != "approved_ready_to_run":
        raise _refuse("wrong_stage", f"this run is at stage {stage!r}, not approved_ready_to_run")
    inputs, config = _frozen(run_dir)
    plan = inputs.plan
    approval = rd.read_json(run_dir / rd.APPROVAL_FILE)
    if approval.get("task_sha256") != inputs.task_sha256 or approval.get("agent_config_sha256") != inputs.config_sha256:
        raise _refuse("approval_mismatch", "the approval does not bind this task and config")
    with operation_lock("workspace", config.workspace_path, operation="agent-run (copy)", run_dir=run_dir):
        try:
            obs = observe_workspace(config)
            editable_now = read_editable_baseline(obs, config.editable_paths)
            identity = ph.harness_identity(config)
        except (AgentWorkspaceRefused, ph.HarnessSetupError) as exc:
            raise _from(exc) from None
        if obs.head != plan["workspace"]["head"] or editable_now != plan["workspace"]["editable"]:
            raise _refuse("workspace_changed", "the repository HEAD or an editable file changed since the plan; start a new session")
        if identity.to_json() != plan["harness"]:
            raise _refuse("harness_changed", "the Pi harness, node or AIDO guard changed since the plan; start a new session")
        _validate_commands(config)
        # Offline checks done; now, and only now, the environment.
        base_url = check_base_url(config, env.get(BASE_URL_ENV))
        api_key = read_key(env)

        rd.write_json_once(
            run_dir / rd.RUN_STARTED_FILE,
            {"started_at": rd.iso(rd.utc_now()), "plan_sha256": inputs.plan_sha256, "task_sha256": inputs.task_sha256},
        )
        baseline_root = run_dir / "baseline"
        session_root = run_dir / "workspace"
        manifest = copy_tracked_files(obs, [baseline_root, session_root])
        rd.write_json_once(run_dir / rd.BASELINE_MANIFEST_FILE, manifest)
        obs_after = observe_workspace(config)
        if obs_after.head != obs.head or any(manifest[p]["sha256"] != plan["workspace"]["editable"][p]["sha256"] for p in config.editable_paths):
            raise _refuse("workspace_changed_during_copy", "the repository changed while it was copied")

    guard_path = run_dir / "harness" / "pi_guard.js"
    rd.write_once(guard_path, ph.GUARD_SOURCE.read_bytes())
    agent_root = Path(tempfile.mkdtemp(prefix="aido-agent-"))
    ctx = Ctx(
        run_dir=run_dir,
        config=config,
        plan=plan,
        identity=identity,
        base_url=base_url,
        api_key=api_key,
        agent_root=agent_root,
        session_root=session_root.resolve(),
        guard_path=guard_path,
        scrub=ph.make_scrubber([api_key, base_url]),
        out=out,
        task_text=inputs.task_text,
    )
    try:
        result = _run_rounds(ctx, inputs, manifest, baseline_root)
    except AgentWorkspaceRefused as exc:
        # e.g. the run's baseline copy changed under AIDO: fail closed; the
        # run stays run_incomplete and nothing is accepted from it.
        raise _from(exc) from None
    finally:
        shutil.rmtree(agent_root, ignore_errors=True)
    result["secret_scrubbed_files"] = _scrub_pi_files(ctx)
    rd.write_json_once(run_dir / rd.RESULT_FILE, result)
    return result


def _post_images(session_root: Path, changes: ChangeSet) -> dict[str, bytes] | None:
    posts: dict[str, bytes] = {}
    for c in changes.changes:
        data = session_root.joinpath(*c.path.split("/")).read_bytes()
        if sha256_bytes(data) != c.post_sha256:
            return None
        posts[c.path] = data
    return posts


def _run_rounds(ctx: Ctx, inputs: FrozenInputs, manifest: dict, baseline_root: Path) -> dict:
    config = ctx.config
    impl_tools = ph.tools_for("implementer", ctx.identity)
    session_dir = ctx.run_dir / "pi-sessions" / "implementer"
    rounds: list[dict] = []
    verifications: list[dict] = []
    rounds_used = 0
    outcome = run_harness(
        ctx,
        label="rounds/r1-implementer",
        role="implementer",
        prompt=pr.implementer_task_prompt(
            task_text=ctx.task_text,
            editable=list(config.editable_paths),
            command_ids={cid: p.description for cid, p in config.commands.items()},
            verification_id=config.verification.command,
        ),
        tools=impl_tools,
        continue_session=None,
        system_append=pr.IMPLEMENTER_SYSTEM_APPEND,
        session_dir=session_dir,
        cwd=ctx.session_root,
    )
    rounds.append(outcome.to_json())
    status = None
    changes = ChangeSet()
    posts: dict[str, bytes] = {}
    verified: dict | None = None
    while True:
        changes = detect_changes(ctx.session_root, baseline_root, manifest, list(config.editable_paths))
        if outcome.outcome not in CONTINUABLE:
            status = f"implementer_{outcome.outcome}"
            break
        if changes.scope_violations:
            status = "scope_violation"
            break
        if not changes.changes:
            status = "no_changes"
            break
        read = _post_images(ctx.session_root, changes)
        if read is None:
            status = "candidate_unstable"
            break
        posts = read
        done = verify_candidate(
            ctx.run_dir, config, f"r{rounds_used + 1}",
            baseline_root=baseline_root, manifest=manifest, post_images=posts, cwd_kind="fresh_candidate_copy",
        )
        record = done["record"]
        verifications.append(record)
        ctx.out(
            f"[verification r{rounds_used + 1}] AIDO ran {config.verification.command} in a fresh copy: "
            f"{'PASSED' if record['command_passed'] else 'FAILED'} (exit {record['return_code']})"
            + ("" if record["candidate_consistent_after_verification"] else "; the copy is no longer the candidate: "
               + copy_inconsistency_text(record["copy_check_after_verification"]))
        )
        if record["command_passed"] and not record["candidate_consistent_after_verification"]:
            status = "verification_mutated_candidate"
            break
        if record["passed"]:
            status = "verified"
            verified = done
            break
        if rounds_used >= config.correction.max_rounds or outcome.session_file is None:
            status = "verification_failed"
            break
        rounds_used += 1
        outcome = run_harness(
            ctx,
            label=f"rounds/r{rounds_used + 1}-implementer",
            role="implementer",
            prompt=pr.correction_prompt(
                round_number=rounds_used,
                max_rounds=config.correction.max_rounds,
                verification_id=config.verification.command,
                exit_code=record["return_code"],
                timed_out=record["timed_out"],
                output=done["text"],
            ),
            tools=impl_tools,
            continue_session=outcome.session_file,
            system_append=pr.IMPLEMENTER_SYSTEM_APPEND,
            session_dir=session_dir,
            cwd=ctx.session_root,
        )
        rounds.append(outcome.to_json())

    rd.write_once(ctx.run_dir / rd.DIFF_FILE, changes.diff_text.encode("utf-8"))
    review = {"status": "skipped", "reason": "verification did not pass"}
    candidate = None
    if status == "verified":
        for rel, data in sorted(posts.items()):
            rd.write_once(ctx.run_dir.joinpath(rd.CANDIDATE_DIR, *rel.split("/")), data)
        candidate = {
            "dir": rd.CANDIDATE_DIR,
            "files": {c.path: {"pre_sha256": c.pre_sha256, "post_sha256": c.post_sha256} for c in changes.changes},
            "verified_by": verified["record"]["label"],
        }
        review = run_review(
            ctx,
            changed=[c.__dict__ for c in changes.changes],
            diff_text=changes.diff_text,
            verification=verified["record"],
            verification_text=verified["text"],
            rounds_used=rounds_used,
            cwd=verified["copy_dir"],
            manifest=manifest,
            post_images=posts,
        )
        ctx.out(
            f"[review] {review['status']}"
            + (f": {review['verdict']} with {review['findings']} finding(s)" if review["status"] == "valid" else "")
        )
    return {
        "schema": RESULT_SCHEMA,
        "run_id": ctx.plan["run_id"],
        "plan_sha256": inputs.plan_sha256,
        "task_sha256": inputs.task_sha256,
        "agent_config_sha256": inputs.config_sha256,
        "baseline_manifest_sha256": sha256_bytes((ctx.run_dir / rd.BASELINE_MANIFEST_FILE).read_bytes()),
        "finished_at": rd.iso(rd.utc_now()),
        "status": status,
        "acceptable": status == "verified",
        "implementer_model": config.implementer.model,
        "implementer_rounds": rounds,
        "correction_rounds_used": rounds_used,
        "verifications": verifications,
        "changes": changes.to_json(),
        "diff_file": rd.DIFF_FILE,
        "candidate": candidate,
        "review": review,
        "orchestrator_committed": False,
        "orchestrator_pushed": False,
        "orchestrator_branch_created": False,
        "real_repository_written": False,
        "wait_policy": ph.WAIT_POLICY,
    }


# -- accept --------------------------------------------------------------------


def render_review(review: dict) -> list[str]:
    rv = review["body"]
    label = "INDEPENDENT REVIEW" if review["kind"] == "session_review" else f"REVIEW-ONLY SESSION {review['id']}"
    lines = [f"{label} ({review['model']}): {rv['verdict']}", "  " + rv["summary"].replace("\n", "\n  ")]
    for f in rv["findings"]:
        loc = f" line {f['line']}" if f.get("line") else ""
        lines.append(f"  - [{f['severity']}/{f['category']}]{loc} {f['message']}")
        lines.append(f"      suggested: {f['suggested_action']}")
    for r in rv.get("residual_risks", []):
        lines.append(f"  risk: {r}")
    for n in rv["human_notes"]:
        lines.append(f"  note: {n}")
    return lines


def render_result(result: dict, *, reviews: list[dict] | None = None, notes: list[str] | None = None, diff_text: str | None = None) -> str:
    ch = result["changes"]
    lines = [
        f"AGENT SESSION RESULT  run {result['run_id']}  status: {result['status']}",
        f"Implementer {result['implementer_model']}: {len(result['implementer_rounds'])} harness round(s), "
        f"{result['correction_rounds_used']} correction round(s)",
    ]
    for i, r in enumerate(result["implementer_rounds"], 1):
        lines.append(
            f"  round {i}: {r['outcome']} — turns {r['turns']}, tool calls {sum(r['tool_executions'].values())}, "
            f"blocked {r['blocked_tool_calls']}, commands {r['command_runs']}, {r['duration_seconds']:.0f} s, "
            f"output tokens {r['usage_output_tokens'] if r['usage_output_tokens'] is not None else 'unknown'}"
        )
    for v in result["verifications"]:
        extra = ""
        if "candidate_consistent_after_verification" in v and not v["candidate_consistent_after_verification"]:
            extra = "  (copy no longer the candidate: " + copy_inconsistency_text(v.get("copy_check_after_verification") or {}) + ")"
        lines.append(f"  AIDO verification {v['label']}: {'PASSED' if v['passed'] else 'FAILED'} (exit {v['return_code']}) -> {v['output_file']}{extra}")
    lines.append("CHANGED FILES:")
    for c in ch["changes"]:
        lines.append(f"  {c['path']}  +{c['added_lines']} -{c['removed_lines']}  {c['pre_sha256'][:12]} -> {c['post_sha256'][:12]}")
    if ch["untracked_new_files"]:
        lines.append("  (new untracked files in the session copy, NOT applied: " + ", ".join(ch["untracked_new_files"]) + ")")
    review = result["review"]
    if reviews is None:
        if review["status"] == "valid":
            lines.append(f"INDEPENDENT REVIEW ({review['model']}): {review['verdict']} with {review['findings']} finding(s)")
        else:
            lines.append(f"INDEPENDENT REVIEW: {review['status'].upper()}")
    else:
        if review["status"] != "valid":
            lines.append(
                f"INDEPENDENT REVIEW ({review.get('model')}): {review['status'].upper()} — "
                + "; ".join(f"attempt {a['attempt']}: {a.get('classification', a['harness_outcome'])}" for a in review.get("attempts", []))
            )
        for r in reviews:
            lines += render_review(r)
    for n in notes or []:
        lines.append(f"  ({n})")
    if diff_text is not None:
        lines += ["", "COMPLETE DIFF:", diff_text]
    return "\n".join(lines)


def _load_for_acceptance(run_dir: Path) -> tuple[Candidate, list[dict], list[str], dict]:
    try:
        c = load_candidate(run_dir)
        reviews, notes = collect_reviews(c)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    return c, reviews, notes, acceptance_subject(c, reviews)


def accept_session(run_dir: Path, *, ask: Ask, out: Out) -> str:
    stage = rd.derive_stage(run_dir)
    if stage != "awaiting_acceptance":
        raise _refuse("wrong_stage", f"this run is at stage {stage!r}, not awaiting_acceptance")
    try:
        inputs = read_frozen_inputs(run_dir)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    config = load_config_bytes(inputs.config_bytes, run_dir / rd.CONFIG_FILE)
    try:
        with operation_lock("run", run_dir, operation="agent-accept", run_dir=run_dir), operation_lock(
            "workspace", config.workspace_path, operation="agent-accept", run_dir=run_dir
        ):
            return _accept_locked(run_dir, config, ask=ask, out=out)
    except AgentLockBusy as exc:
        raise _from(exc) from None


def _accept_locked(run_dir: Path, config: AgentSessionConfig, *, ask: Ask, out: Out) -> str:
    if rd.derive_stage(run_dir) != "awaiting_acceptance":
        raise _refuse("wrong_stage", "this run is no longer awaiting acceptance")
    c, reviews, notes, subject = _load_for_acceptance(run_dir)
    shown_sha = subject_sha256(subject)
    out(render_result(c.result, reviews=reviews, notes=notes + c.warnings, diff_text=c.diff_text))
    out(f"\nDecision subject SHA-256: {shown_sha}")
    reviewed = bool(reviews)
    accept_word = "accept" if reviewed else "accept-without-review"
    if not reviewed:
        out("\nWARNING: there is NO valid independent review of this change.")
    answer = ask(f"\nType '{accept_word}' to apply this exact change to your repository (uncommitted), 'reject' to discard it, anything else to cancel: ").strip()
    if answer not in (accept_word, "reject"):
        out("Cancelled. Nothing was recorded.")
        return "cancelled"
    # R-1: what was shown must still be exactly what is on disk.
    try:
        c2, reviews2, _, subject2 = _load_for_acceptance(run_dir)
    except AgentSessionRefused as exc:
        raise _refuse(
            "subject_changed_during_prompt", f"the run changed during the prompt ({exc.category}: {exc}); nothing was recorded"
        ) from None
    if subject_sha256(subject2) != shown_sha:
        raise _refuse("subject_changed_during_prompt", "the candidate, diff, result or review evidence changed during the prompt; nothing was recorded")
    decision = "accept" if answer == accept_word else "reject"
    rd.write_json_once(
        run_dir / rd.DECISION_FILE,
        {
            "schema": DECISION_SCHEMA,
            "run_id": c2.run_id,
            "result_sha256": c2.result_sha256,
            "diff_sha256": c2.diff_sha256,
            "subject": subject2,
            "subject_sha256": shown_sha,
            "decision": decision,
            "typed": answer,
            "valid_reviews": len(reviews2),
            "decided_at": rd.iso(rd.utc_now()),
            "observed_local_account": account(),
        },
    )
    if decision == "reject":
        out("Recorded: reject. Your repository was not touched.")
        return "reject"
    return _apply(run_dir, config, c2, out=out)


def _apply(run_dir: Path, config: AgentSessionConfig, c: Candidate, *, out: Out) -> str:
    record: dict = {"schema": APPLY_SCHEMA, "run_id": c.run_id, "orchestrator_committed": False, "orchestrator_pushed": False}
    try:
        applied = apply_accepted_changes(
            config, bound_head=c.plan["workspace"]["head"], changes=c.changes, post_images=c.post_images
        )
    except AgentWorkspaceRefused as exc:
        record.update({"applied": [], "refused": f"{exc.category}: {exc}", "repository_written": False})
        rd.write_json_once(run_dir / rd.APPLY_FILE, record)
        out(f"REFUSED, nothing applied: {exc}")
        return "apply_refused"
    record.update({"applied": applied.applied, "refused": applied.refused, "git_status_after_apply": applied.status_records})
    record["repository_written"] = bool(applied.applied)
    if applied.refused is not None:
        record["leftover_temp_files"] = applied.leftover_temp_files
        if not applied.applied:
            # The first write failed: no accepted file was written. This is a
            # refusal (apply_refused, exit 1), never a partial apply.
            record["repository_written"] = bool(applied.leftover_temp_files)
            rd.write_json_once(run_dir / rd.APPLY_FILE, record)
            out(f"REFUSED, no accepted file was written: {applied.refused}.")
            if applied.leftover_temp_files:
                out(
                    "WARNING: AIDO could not remove its own temporary file(s) in your repository: "
                    + ", ".join(applied.leftover_temp_files) + ". Delete them yourself."
                )
            return rd.apply_stage(record)
        rd.write_json_once(run_dir / rd.APPLY_FILE, record)
        if applied.leftover_temp_files:
            out(
                "WARNING: AIDO could not remove its own temporary file(s) in your repository: "
                + ", ".join(applied.leftover_temp_files) + "."
            )
        out(
            f"APPLY INCOMPLETE: {applied.refused}. Files ALREADY WRITTEN to your repository: "
            + (", ".join(applied.applied) or "none")
            + ". Nothing was rolled back; inspect with 'git status' / 'git diff'."
        )
        return rd.apply_stage(record)
    post_record: dict
    try:
        post = verify_in(run_dir, config, "post-apply", Path(config.workspace_path), cwd_kind="real_repository")
        post_record = {**post["record"], "ran": True}
    except Exception as exc:  # noqa: BLE001 - the change is applied; record why it is unverified
        post_record = {"ran": False, "passed": False, "error": f"{type(exc).__name__}: {exc}"[:400]}
    # R-2/R-3: the repository must still be exactly the accepted change.
    mismatched = []
    for ch in c.changes:
        try:
            data = Path(config.workspace_path, *ch.path.split("/")).read_bytes()
        except OSError:
            data = b""
        if sha256_bytes(data) != ch.post_sha256:
            mismatched.append(ch.path)
    try:
        status_rows = repository_status(config)
    except Exception as exc:  # noqa: BLE001
        status_rows = [f"(git status failed: {type(exc).__name__})"]
    expected_rows = {f" M {p}" for p in c.post_images}
    other_rows = [r for r in status_rows if r not in expected_rows and not r.startswith("?? ")]
    post_record["repository_consistent_after_verification"] = not mismatched and not other_rows and set(status_rows) >= expected_rows
    post_record["post_images_changed_after_verification"] = mismatched
    post_record["unexpected_git_status_rows"] = other_rows
    post_record["untracked_after_verification"] = [r for r in status_rows if r.startswith("?? ")]
    record["post_apply_verification"] = post_record
    rd.write_json_once(run_dir / rd.APPLY_FILE, record)
    stage = rd.apply_stage(record)
    out(f"Applied {len(applied.applied)} file(s) to your repository (uncommitted).")
    if stage == "accepted_applied_verified":
        out(f"AIDO re-ran {config.verification.command} in your repository: PASSED. The repository is exactly the accepted change.")
        result = "accept"
    else:
        if not post_record.get("ran"):
            out(f"WARNING: AIDO could NOT run the post-apply verification ({post_record.get('error')}). The change IS applied and is UNVERIFIED.")
        elif not post_record.get("passed"):
            out(f"WARNING: AIDO re-ran {config.verification.command} in your repository: FAILED (exit {post_record.get('return_code')}). The change IS applied.")
        if not post_record["repository_consistent_after_verification"]:
            out(
                "WARNING: after verification the repository is not exactly the accepted change: "
                + "; ".join(filter(None, [
                    ("changed: " + ", ".join(mismatched)) if mismatched else "",
                    ("other status rows: " + ", ".join(other_rows)) if other_rows else "",
                ]))
            )
        out("Nothing was rolled back. Inspect with 'git status' / 'git diff' and decide yourself.")
        result = "accept_unverified"
    out("Nothing was staged or committed. Review with 'git diff' and commit yourself if you want to keep it.")
    return result


def status_text(run_dir: Path) -> str:
    stage = rd.derive_stage(run_dir)
    nxt = {
        "awaiting_session_approval": f"ai-dev-orchestrator agent-approve --run-dir \"{run_dir}\"",
        "approved_ready_to_run": f"ai-dev-orchestrator agent-run --run-dir \"{run_dir}\" --transmit-approved-source --real-agent",
        "awaiting_acceptance": f"ai-dev-orchestrator agent-accept --run-dir \"{run_dir}\"   (or first: agent-review-start --run-dir \"{run_dir}\" --review-config <file>)",
        "approval_expired": "start a new session (agent-start); the approval expired before the run started",
        "apply_interrupted": "the apply was interrupted; inspect 'git status' / 'git diff' in the repository yourself",
        "apply_partial": "some files were written; inspect 'git status' / 'git diff' in the repository yourself",
        "accepted_applied_verification_failed": "the change is applied but NOT verified; inspect it yourself",
        "accepted_applied_unverified": "the change is applied but NOT verified; inspect it yourself",
    }.get(stage, "(terminal; nothing further)")
    text = f"stage: {stage}\nnext:  {nxt}"
    if (run_dir / rd.RESULT_FILE).is_file():
        result = rd.read_json(run_dir / rd.RESULT_FILE)
        text += "\n\n" + render_result(result)
    reviews_root = run_dir / rd.REVIEWS_DIR
    if reviews_root.is_dir():
        for d in sorted(p for p in reviews_root.iterdir() if p.is_dir()):
            try:
                rstage = rd.derive_review_stage(d)
                model = rd.read_json(d / rd.REVIEW_PLAN_FILE).get("reviewer", {}).get("model")
                tail = ""
                if rstage == "review_completed":
                    res = rd.read_json(d / rd.REVIEW_RESULT_FILE)
                    rv = res.get("review", {})
                    tail = f", {res.get('status')}" + (f": {rv.get('verdict')}" if rv.get("status") == "valid" else "")
                text += f"\nreview-only session {d.name} ({model}): {rstage}{tail}"
            except rd.RunDirError as exc:
                text += f"\nreview-only session {d.name}: unreadable ({exc})"
    return text
