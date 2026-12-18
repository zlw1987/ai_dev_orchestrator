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

from ai_dev_orchestrator.agent import interaction as ix
from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.candidate import (
    Candidate,
    CandidateIntegrityError,
    FrozenInputs,
    acceptance_subject,
    collect_review_history,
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
    is_protected,
    materialize_candidate,
    observe_workspace,
    repository_status,
    resolve_editable,
    sha256_bytes,
    tracked_in_create_scope,
    under,
    unprotected_create_paths,
)

# P1-DAILY-1: plan v3 / result v3 / apply v3. Runs planned by the released
# P1 (plan v2) still approve, run, review and accept unchanged.
PLAN_SCHEMA = "aido-agent-session-plan.v3"
PLAN_SCHEMAS = ("aido-agent-session-plan.v2", PLAN_SCHEMA)
APPROVAL_SCHEMA = "aido-agent-session-approval.v2"
RESULT_SCHEMA = "aido-agent-session-result.v3"
DECISION_SCHEMA = "aido-agent-acceptance-decision.v2"
APPLY_SCHEMA = "aido-agent-apply-result.v3"

BASE_URL_ENV = "AIDO_LITELLM_BASE_URL"
KEY_ENV = "AIDO_LITELLM_API_KEY"
MAX_TASK_BYTES = 32 * 1024

APPROVAL_TEXT = (
    "I approve this bounded agent session: the task, the source transmission to the two "
    "named models at the named endpoint, and the listed command executions, as shown."
)
CONTINUABLE = ("completed", "provider_output_exhausted", "tool_budget_exhausted")
REVIEW_RETRY_ELIGIBLE = ("provider_output_exhausted", "unusable_output")
# After a reviewer-driven correction attempt that does not end in a new
# verified candidate, the previous verified and reviewed candidate stands
# (AG-13) -- except after these, which fail the whole session closed.
NO_FALLBACK = ("scope_violation", "candidate_unstable")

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


def command_parameters_text(p) -> str | None:
    """One line saying what arguments the agent may append to a profile."""
    s = p.parameters
    if s is None:
        return None
    what = (
        "pytest node ids (path[::Class][::test]) under " if s.kind == "pytest_node" else "dotted module/test ids under "
    ) + ", ".join(s.prefixes)
    flags = f"; flags {' '.join(s.allowed_flags)}" if s.allowed_flags else ""
    if s.min_args > 0:
        # P1-DAILY-RELIABILITY: the guard (v4 and later) refuses a run with fewer than
        # min_args non-flag arguments, so the count is stated wherever the
        # arguments are described. "Target" covers every parameter kind (a
        # pytest path/node id or a dotted module id), not only tests.
        return f"at least {s.min_args} and up to {s.max_args} args: {what}{flags}"
    return f"up to {s.max_args} args: {what}{flags}"


def command_requirement_text(p) -> str | None:
    """For a profile with ``min_args > 0``: what a run must include."""
    s = p.parameters
    if s is None or s.min_args <= 0:
        return None
    return f"at least {s.min_args} must be a target, not a flag; running it without one is refused"


def tool_counts_text(outcome: dict) -> str:
    """Blocked = the guard's refusals (from its audit); failed = other tool
    errors Pi reported (absent in records written before P1-DAILY-RELIABILITY);
    repeated = calls identical to an earlier one."""
    text = f"blocked {outcome.get('blocked_tool_calls', 0)}"
    if "failed_tool_calls" in outcome:
        text += f", failed {outcome['failed_tool_calls']}"
    if outcome.get("repeated_tool_calls"):
        text += f", repeated {outcome['repeated_tool_calls']}"
    return text


def command_descriptions(config: AgentSessionConfig) -> dict[str, str]:
    out = {}
    for cid, p in config.commands.items():
        params = command_parameters_text(p)
        required = command_requirement_text(p)
        if params is None:
            out[cid] = p.description
        elif required is not None:
            out[cid] = p.description + f" (requires {params}; {required})"
        else:
            out[cid] = p.description + f" (optional {params}; no args = the full command)"
    return out


def build_plan(config: AgentSessionConfig, config_raw: bytes, task_text: str, run_id: str) -> dict:
    obs = observe_workspace(config)
    protected = config.protected_paths
    scope = resolve_editable(obs, list(config.editable_paths), protected)
    create_paths = unprotected_create_paths(config)
    if protected and not scope.paths and not create_paths:
        raise AgentWorkspaceRefused("scope_all_protected", "every editable and create entry is protected by the project profile")
    editable = scope.baseline
    identity = ph.harness_identity(config)
    _validate_commands(config)
    title = next((line.strip("# ").strip() for line in task_text.splitlines() if line.strip()), "")[:120]
    create = None
    if config.create is not None and create_paths:
        create = {
            "paths": create_paths,
            "max_files": config.create.max_files,
            "max_file_bytes": config.create.max_file_bytes,
            "tracked_files_in_scope_not_overwritable": len(tracked_in_create_scope(obs.tracked, create_paths)),
            "rule": (
                "only NEW files the implementer writes itself, inside these paths; never over a tracked file; "
                "files generated by commands are reported and never applied"
            ),
        }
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
            "editable_scope": list(config.editable_paths),
            "editable_excluded_not_utf8": list(scope.excluded_not_utf8),
            **({"editable_excluded_protected": list(scope.excluded_protected)} if protected else {}),
            "create": create,
        },
        "authority": {
            "source_transmission": (
                "The implementer model may read any tracked file of the repository copy through "
                "read-only tools and receives the task text; the reviewer model receives the task, "
                "the complete diff and AIDO's verification output, and may read files of the verified "
                "copy read-only" + ("" if config.reviewer.tools == "read_only" else " (disabled: reviewer has no tools)") + "."
                + (
                    " After a reviewer-driven correction the next reviewer also receives the earlier review and "
                    "the implementer's response."
                    if config.correction.on_review == "auto"
                    else ""
                )
            ),
            "editable_paths": list(scope.paths),
            "create_paths": create_paths,
            **({"protected_paths": protected} if protected else {}),
            "commands": {
                cid: {
                    "argv": [p.executable, *p.args],
                    "timeout_seconds": p.timeout_seconds,
                    "max_output_bytes": p.max_output_bytes,
                    "description": p.description,
                    **({"parameters": p.parameters.model_dump(mode="json"), "parameters_text": command_parameters_text(p)} if p.parameters else {}),
                }
                for cid, p in config.commands.items()
            },
            "verification_command": config.verification.command,
            "verification_location": (
                "AIDO runs its verification (the fixed argv, never with agent arguments) in a fresh copy of the "
                "baseline with the candidate's post-images and created files applied, and checks the copy again afterwards"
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
        "correction": {
            "max_rounds": config.correction.max_rounds,
            "on_review": config.correction.on_review,
            "budget": "one total budget across verification-driven and reviewer-driven correction rounds",
        },
        "approval_ttl_minutes": int(rd.APPROVAL_TTL.total_seconds() // 60),
        **({"planning": _planning_plan_entry(config, obs)} if config.task_scope is not None else {}),
    }


def _planning_plan_entry(config: AgentSessionConfig, obs) -> dict:
    """P1-AUTOPLAN-1: which approved task scope this session's config was
    derived from. The planned HEAD must still be the HEAD (a changed baseline
    needs a new plan)."""
    ts = config.task_scope
    if obs.head != ts.planned_head:
        raise AgentWorkspaceRefused(
            "baseline_changed_since_planning",
            "the repository HEAD changed since the task was planned; plan the task again",
        )
    return {
        "planning_id": ts.planning_id,
        "scope_sha256": ts.scope_sha256,
        "profile_sha256": ts.profile_sha256,
        "request_sha256": ts.request_sha256,
        "pairing": ts.pairing,
        "planner_model": config.planner.model if config.planner else None,
        "scope_expansion_during_run": (
            {
                "max_decisions": config.planning.max_run_scope_expansions,
                "ceiling_editable_paths": list(ts.ceiling_editable_paths),
                "ceiling_create_paths": list(ts.ceiling_create_paths),
                "protected_paths": list(ts.protected_paths),
                "rule": (
                    "a write the guard blocks outside the task scope is shown to the human after the implementer's "
                    "turn; only an explicit human decision adds those exact files (never a protected path), and the "
                    "implementer is then resumed in the same session"
                ),
            }
            if config.planning and config.planning.allow_scope_expansion and config.planning.max_run_scope_expansions
            else None
        ),
    }


def start_session(config_path: Path, task_path: Path) -> Path:
    try:
        task_bytes = task_path.read_bytes()
    except OSError:
        raise _refuse("task_unreadable", "the task file is not readable UTF-8 text") from None
    return start_session_text(config_path, task_bytes)


def start_session_text(config_path: Path, task_bytes: bytes) -> Path:
    """agent-start from the task's bytes (P1-DAILY-1: a task typed at agent-do
    needs no separate task file; the run directory keeps it as 01-task.md)."""
    try:
        config, raw = load_agent_config(config_path)
    except AgentConfigError as exc:
        raise _refuse("config_invalid", str(exc)) from None
    try:
        task_text = task_bytes.decode("utf-8")
    except UnicodeDecodeError:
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


MAX_RENDERED_EDITABLE = 40


def _render_editable(plan: dict) -> list[str]:
    paths = plan["authority"]["editable_paths"]
    scope = plan["workspace"].get("editable_scope") or paths
    dirs = [e for e in scope if e.endswith("/")]
    lines = ["EDITABLE FILES (the only existing files the agent may change):"]
    if dirs and len(paths) > MAX_RENDERED_EDITABLE:
        for d in dirs:
            under_d = [p for p in paths if p.startswith(d)]
            lines.append(f"  - {d}  (every tracked file under it: {len(under_d)} files, listed in the plan file)")
        lines += [f"  - {p}" for p in paths if not any(p.startswith(d) for d in dirs)]
    else:
        if dirs:
            lines.append("  (from the configured scope " + ", ".join(scope) + ")")
        lines += [f"  - {p}" for p in paths]
    excluded = plan["workspace"].get("editable_excluded_not_utf8") or []
    if excluded:
        lines.append(f"  (not editable, not UTF-8 text: {', '.join(excluded[:10])}" + (" ..." if len(excluded) > 10 else "") + ")")
    create = plan["workspace"].get("create")
    if create:
        lines.append("NEW FILES the agent may CREATE (with any missing directories):")
        lines += [f"  - {p}" + ("  (anywhere under this directory)" if p.endswith("/") else "  (this exact file)") for p in create["paths"]]
        lines.append(
            f"  at most {create['max_files']} new files of at most {create['max_file_bytes']} bytes each; "
            f"{create['tracked_files_in_scope_not_overwritable']} tracked file(s) there can NOT be created over."
        )
        lines.append("  Only files the agent writes itself are applied; files generated by commands are reported, never applied.")
    else:
        lines.append("NEW FILES: none (the agent cannot create files)")
    protected = plan["authority"].get("protected_paths") or []
    if protected:
        n = len(plan["workspace"].get("editable_excluded_protected") or [])
        lines.append("PROTECTED by the project profile (never changed or created, even inside the directories above): "
                     + ", ".join(protected) + (f"  ({n} tracked file(s) excluded from the editable scope)" if n else ""))
    return lines


def _render_planning(plan: dict) -> list[str]:
    p = plan.get("planning")
    if not p:
        return []
    lines = [
        f"PLANNED TASK  planning record {p['planning_id']} (planner {p['planner_model']}; pairing {p['pairing']}); "
        f"approved scope sha256 {p['scope_sha256'][:16]}",
    ]
    exp = p.get("scope_expansion_during_run")
    if exp:
        lines.append(
            f"  If the implementer needs a file outside this scope, AIDO asks you during the run (at most "
            f"{exp['max_decisions']} decisions); nothing is widened without your explicit decision."
        )
    else:
        lines.append("  Scope expansion during the run: disabled (a write outside the scope stays blocked).")
    return lines


def render_plan(plan: dict, task_text: str) -> str:
    imp, rev = plan["implementer"], plan["reviewer"]
    ep = plan["provider"]["endpoint"]
    pi_version = plan["harness"]["pi_version"]
    corr = plan["correction"]
    if corr.get("on_review") == "auto":
        corr_line = (
            f"  correction rounds: up to {corr['max_rounds']} IN TOTAL, after a failed AIDO verification OR a valid "
            "'changes_requested' review (findings are advice; each corrected candidate is verified and reviewed again)"
        )
    else:
        corr_line = f"  correction rounds after a failed AIDO verification: up to {corr['max_rounds']}"
    lines = [
        f"AGENT SESSION PLAN  run {plan['run_id']}",
        "",
        "TASK (as written by the human):",
        *("  | " + l for l in task_text.splitlines()),
        "",
        f"REPOSITORY  {plan['workspace']['path']}",
        f"  HEAD {plan['workspace']['head']}   tracked files: {plan['workspace']['tracked_files']}",
        "  The agent works in a disposable copy; your repository changes only if you accept at the end.",
        *_render_editable(plan),
        "COMMANDS the agent may run (fixed program and base arguments, no shell) and AIDO's verification:",
        *(
            f"  - {cid}: {' '.join(c['argv'])}  (timeout {c['timeout_seconds']} s)"
            + ("   <- AIDO verification" if cid == plan["authority"]["verification_command"] else "")
            + (
                (
                    f"\n      the agent must append {c['parameters_text']}; at least "
                    f"{c['parameters']['min_args']} must be a target (a run without one is refused)"
                    if (c.get("parameters") or {}).get("min_args")
                    else f"\n      the agent may append {c['parameters_text']}"
                )
                if c.get("parameters_text")
                else ""
            )
            for cid, c in plan["authority"]["commands"].items()
        ),
        "  " + plan["authority"]["verification_location"] + ".",
        "  " + plan["authority"]["commands_note"],
        *_render_planning(plan),
        "",
        f"ENDPOINT  {ep['scheme']}://{ep['host']}:{ep['port']}{ep['base_path']}"
        + ("" if ep["transport_tls"] else "   NOT TLS-ENCRYPTED"),
        *render_role("IMPLEMENTER", imp, pi_version),
        "  per round: " + ", ".join(f"{k}={v}" for k, v in imp["budgets_per_round"].items()),
        corr_line,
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


def _frozen(run_dir: Path, *, plan_schemas: tuple[str, ...] = PLAN_SCHEMAS) -> tuple[FrozenInputs, AgentSessionConfig]:
    try:
        inputs = read_frozen_inputs(run_dir)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    if inputs.plan.get("schema") not in plan_schemas:
        raise _refuse("plan_schema_unsupported", f"this run's plan is {inputs.plan.get('schema')!r}; start a new session")
    return inputs, load_config_bytes(inputs.config_bytes, run_dir / rd.CONFIG_FILE)


def account() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "(unknown)"


def interactive_consent(*, ask: Ask, out: Out, what: str, models: str, host: str, tls: bool) -> dict | None:
    """approve/reject, then 'transmit' and (for http) 'plaintext', through the
    shared prompt helper. Returns the record fields, or None when cancelled or
    interrupted (nothing is recorded then)."""
    first = ix.choose(
        ask, out,
        question=f"\nDECISION: authorize {what}?",
        choices=[
            ix.Choice("approve", "authorize it (separate confirmations of the transmission follow)"),
            ix.Choice("reject", "decline; recorded, the session ends"),
            ix.Choice("cancel", "decide later; nothing is recorded"),
        ],
    )
    if first.key not in ("approve", "reject"):
        out(_not_recorded(first))
        return None
    fields: dict = {"decision": first.key}
    if first.key == "approve":
        sent = ix.yes_no(
            ask, out, question=f"\nSOURCE TRANSMISSION: repository source will be sent to {models} at {host}.",
            yes_word="transmit", yes_label=f"yes, send repository source to {models} at {host}",
        )
        if sent.key != "transmit":
            out(_not_recorded(sent))
            return None
        fields["transmission_confirmed"] = True
        if not tls:
            plain = ix.yes_no(
                ask, out, question=f"\nPLAINTEXT TRANSPORT: {host} is http, NOT TLS-ENCRYPTED; the source is sent unencrypted.",
                yes_word="plaintext", yes_label="yes, accept sending it over plaintext http",
            )
            if plain.key != "plaintext":
                out(_not_recorded(plain))
                return None
            fields["plaintext_acknowledged"] = True
    return fields


def _not_recorded(answer: "ix.Answer") -> str:
    if answer.key == ix.INTERRUPTED:
        return "Interrupted. Nothing was recorded; everything completed so far is kept."
    if answer.key == ix.TOO_MANY_INVALID:
        return "Stopped. Nothing was recorded."
    return "Cancelled. Nothing was recorded."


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
    # P1-DAILY-1: the plan's exact editable files and the create scope.
    editable: list[str] | None = None
    create_paths: list[str] | None = None
    create_protected: list[str] | None = None
    # P1-AUTOPLAN-1: a human at the terminal for scope-expansion decisions
    # (agent-do), the manifest of the baseline, and the decisions made.
    ask: Ask | None = None
    manifest: dict | None = None
    scope_decisions: list[dict] | None = None
    unanswered: list[dict] | None = None

    @property
    def editable_files(self) -> list[str]:
        return list(self.editable) if self.editable is not None else list(self.config.editable_paths)


def agent_written_paths(run_dir: Path) -> dict[str, str]:
    """For each path the implementer's OWN write/edit tool successfully wrote,
    the SHA-256 of the bytes that tool left (its LAST successful write), from
    the guard's ``write_result`` audit records of every implementer round, in
    order (R-DAILY-1).

    An allowed ``tool_call`` alone is NOT evidence that anything was written:
    only a ``write_result`` the guard matched to an allowed call, with no tool
    error and an observed digest, counts. Used only to NARROW which new files
    become candidate additions (never to widen the scope): a new file whose
    final bytes differ from what the agent's last successful write left was
    produced or changed by something else (a command) and is not applied."""
    written: dict[str, str] = {}
    for audit in sorted((run_dir / "rounds").glob("*/audit.jsonl")):
        for record in ph._read_audit(audit):
            if (
                record.get("event") == "write_result"
                and record.get("tool") in ("write", "edit")
                and record.get("is_error") is False
                and isinstance(record.get("path"), str)
                and isinstance(record.get("sha256"), str)
            ):
                written[record["path"]] = record["sha256"]
    return written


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
    role_cfg = {"implementer": ctx.config.implementer, "planner": ctx.config.planner}.get(role, ctx.config.reviewer)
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
        editable=ctx.editable_files,
        config=ctx.config,
        budgets=role_cfg.budgets,
        audit_log=audit,
        commands=commands,
        create_paths=ctx.create_paths or [],
        create_protected_paths=ctx.create_protected or [],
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
        f"{sum(outcome.tool_executions.values())} ({tool_counts_text(outcome.to_json())}), "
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
    review_dir: str = "review",
    prior_context: str | None = None,
) -> dict:
    """The independent review: at most 2 attempts, unchanged strict parser,
    and a candidate-consistency check of the reviewed copy afterwards (R-2).

    ``review_dir`` is ``review`` for the first review of a session (as
    released) and ``review-c<N>`` for the re-review of cycle N after a
    reviewer-driven correction (AG-13), which also carries ``prior_context``."""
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
            prompt = pr.reviewer_prompt(**base, tools_available=bool(reviewer_tools), prior_context=prior_context)
            tools = reviewer_tools
        else:
            prompt = pr.COMPACT_REVIEW_PROMPT + pr.reviewer_prompt(**base, tools_available=False, prior_context=prior_context)
            tools = []
        outcome = run_harness(
            ctx,
            label=f"{review_dir}/attempt-{attempt}",
            role="reviewer",
            prompt=prompt,
            tools=tools,
            continue_session=None,
            system_append=pr.REVIEWER_SYSTEM_APPEND,
            session_dir=ctx.run_dir / "pi-sessions" / (f"reviewer-{attempt}" if review_dir == "review" else f"{review_dir}-reviewer-{attempt}"),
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
                rd.write_once(ctx.run_dir / review_dir / "review.json", review_bytes)
                entry["classification"] = "valid_review"
                attempts.append(entry)
                review = {
                    "status": "valid",
                    "model": ctx.config.reviewer.model,
                    "verdict": result.verdict,
                    "findings": len(result.findings),
                    "blocking_findings": sum(1 for f in result.findings if f.severity in ("blocker", "major")),
                    "attempts": attempts,
                    "review_file": f"{review_dir}/review.json",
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


def _scrub_pi_files(ctx: Ctx, stderr_root: Path | None = None) -> int:
    """Scrub the key/base URL from files Pi itself wrote (sessions, stderr).

    Bytes that are not UTF-8 (a process killed while writing) are kept as they
    are and do not stop the scrub. ``stderr_root`` (the planner's rounds)
    narrows where stderr files are looked for."""
    count = 0
    secrets_ = [ctx.api_key, ctx.base_url]
    for path in list((ctx.run_dir / "pi-sessions").rglob("*")) + list((stderr_root or ctx.run_dir).rglob("stderr.txt")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="surrogateescape")
        except OSError:
            continue
        if any(s and s in text for s in secrets_):
            path.write_text(ctx.scrub(text), encoding="utf-8", errors="surrogateescape")
            count += 1
    return count


def read_key(env) -> str:
    api_key = env.get(KEY_ENV, "")
    if not api_key.strip():
        raise _refuse("key_env_missing", f"{KEY_ENV} is not set")
    return api_key


def run_session(run_dir: Path, *, out: Out, environ: dict | None = None, ask: Ask | None = None) -> dict:
    """``ask`` (agent-do only): a human at the terminal who may decide a scope
    request during the run (P1-AUTOPLAN-1). Without it, nothing is asked and
    a blocked out-of-scope write stays blocked (it is reported)."""
    env = os.environ if environ is None else environ
    try:
        with operation_lock("run", run_dir, operation="agent-run", run_dir=run_dir):
            return _run_session_locked(run_dir, out=out, env=env, ask=ask)
    except AgentLockBusy as exc:
        raise _from(exc) from None


def _run_session_locked(run_dir: Path, *, out: Out, env, ask: Ask | None = None) -> dict:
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
            scope = resolve_editable(obs, list(config.editable_paths), config.protected_paths)
            identity = ph.harness_identity(config)
        except (AgentWorkspaceRefused, ph.HarnessSetupError) as exc:
            raise _from(exc) from None
        if (
            obs.head != plan["workspace"]["head"]
            or scope.baseline != plan["workspace"]["editable"]
            or list(scope.paths) != plan["authority"]["editable_paths"]
        ):
            raise _refuse("workspace_changed", "the repository HEAD or an editable file changed since the plan; start a new session")
        if config.task_scope is not None and obs.head != config.task_scope.planned_head:
            raise _refuse("baseline_changed_since_planning", "the repository HEAD changed since the task was planned; plan the task again")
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
        if obs_after.head != obs.head or any(
            manifest[p]["sha256"] != meta["sha256"] for p, meta in plan["workspace"]["editable"].items()
        ):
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
        editable=list(plan["authority"]["editable_paths"]),
        create_paths=unprotected_create_paths(config),
        # The guard refuses creating over these exact paths. It has no notion of
        # a protected DIRECTORY inside a create directory; detect_changes fails
        # the session closed on a file created there.
        create_protected=sorted({
            *tracked_in_create_scope(obs.tracked, config.create_paths),
            *(p for p in config.protected_paths if not p.endswith("/")),
        }),
        ask=ask,
        manifest=manifest,
        scope_decisions=[],
        unanswered=[],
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


# -- scope requests during a run (P1-AUTOPLAN-1) ----------------------------------

SCOPE_EXPANSION_SCHEMA = "aido-agent-scope-expansion.v1"
SCOPE_DIR = "scope-expansions"


def blocked_write_paths(audit_path: Path) -> list[str]:
    """Repo-relative paths of edit/write calls the guard BLOCKED in one round,
    in first-seen order. Only a blocked call with a path inside the workspace
    carries one; nothing else is ever read as a request."""
    paths: list[str] = []
    for record in ph._read_audit(audit_path):
        if (
            record.get("event") == "tool_call"
            and record.get("decision") == "blocked"
            and record.get("tool") in ("edit", "write")
            and isinstance(record.get("path"), str)
            and record["path"] not in paths
        ):
            paths.append(record["path"])
    return paths


def _classify_request(ctx: Ctx, rel: str) -> dict:
    from ai_dev_orchestrator.agent.config import _repo_relative

    ts = ctx.config.task_scope
    manifest = ctx.manifest or {}
    kind = "modify" if rel in manifest else "create"
    entry = {"path": rel, "kind": kind}
    try:
        _repo_relative(rel, "scope request", allow_dir=False)
    except ValueError:
        return {**entry, "grantable": False, "why": "not a plain repository path"}
    if is_protected(rel, ctx.config.protected_paths):
        return {**entry, "grantable": False, "why": "protected by the project profile"}
    if kind == "modify":
        try:
            (ctx.run_dir / "baseline").joinpath(*rel.split("/")).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return {**entry, "grantable": False, "why": "not a UTF-8 text file"}
        in_profile = any(under(rel, e) for e in ts.ceiling_editable_paths)
    else:
        if rel.endswith(".pyc") or any(part in ("__pycache__", ".pytest_cache") for part in rel.split("/")):
            return {**entry, "grantable": False, "why": "a cache location"}
        in_profile = any(under(rel, e) for e in ts.ceiling_create_paths)
    return {**entry, "grantable": True, "in_profile": in_profile}


def scope_requests_after_round(ctx: Ctx, label: str) -> list[dict]:
    """After an implementer round: surface writes the guard blocked outside the
    task scope and, when a human is at the terminal and the bound allows it,
    let them decide. Returns the files granted (empty: nothing changes).

    Never silent: a grant needs the explicit choice ``allow`` (inside the
    project profile) or ``expand`` (when any file is outside the profile), by
    word or menu number (PO-AMEND-UX1). Unrecognized input is asked again; only
    ``deny`` or an interrupt records a deny. Protected paths can never be granted. Each
    decision is a write-once record bound to the run and its plan, which the
    result lists and acceptance re-checks."""
    config = ctx.config
    ts = config.task_scope
    if ts is None or config.planning is None:
        return []
    decided = {r["path"] for d in (ctx.scope_decisions or []) for r in d["requests"]}
    decided |= {u["path"] for u in (ctx.unanswered or [])}
    in_scope = set(ctx.editable_files) | {c for c in (ctx.create_paths or []) if not c.endswith("/")}
    paths = [p for p in blocked_write_paths(ctx.run_dir / label / "audit.jsonl") if p not in decided and p not in in_scope]
    if not paths:
        return []
    requests = [_classify_request(ctx, p) for p in paths]
    planning = config.planning
    allowed_now = planning.allow_scope_expansion and len(ctx.scope_decisions or []) < planning.max_run_scope_expansions
    grantable = [r for r in requests if r["grantable"]]
    lines = [f"\nSCOPE REQUEST after {label}: the implementer tried to change file(s) outside the approved task scope (blocked):"]
    for r in requests:
        what = "existing file" if r["kind"] == "modify" else "NEW file"
        if not r["grantable"]:
            lines.append(f"  - {r['path']} ({what}; {r['why']}: cannot be allowed)")
        else:
            lines.append(f"  - {r['path']} ({what}; " + ("inside the project profile" if r["in_profile"] else "OUTSIDE the project profile") + ")")
    ctx.out("\n".join(lines))
    if not grantable or not allowed_now or ctx.ask is None:
        reason = (
            "no file can be allowed" if not grantable
            else "scope expansion is disabled or its bound is used up" if not allowed_now
            else "no human at the terminal (agent-run); use agent-do to decide scope requests"
        )
        ctx.out(f"  Not asked: {reason}. The scope is unchanged.")
        for r in requests:
            ctx.unanswered.append({**r, "after": label, "reason": reason})
        return []
    outside = any(not r["in_profile"] for r in grantable)
    word = "expand" if outside else "allow"
    answer = ix.choose(
        ctx.ask, ctx.out,
        question="\nSCOPE DECISION:",
        choices=[
            ix.Choice(
                word,
                "add the allowable file(s) above to THIS task's scope and resume the implementer"
                + (" (beyond the project profile, for this task only)" if outside else ""),
            ),
            ix.Choice("deny", "keep the scope; the run continues with what the implementer produced"),
        ],
        # PO-AMEND-UX1: unrecognized input is asked again, never a recorded
        # deny; only a chosen answer or an interrupt ends the prompt.
        invalid_limit=None,
    )
    typed = answer.typed.strip()
    decision = "allow" if answer.key == word else "deny"
    if answer.key == ix.INTERRUPTED:
        ctx.out("Interrupted: recorded as deny, so the scope is unchanged. The run continues so the completed work is kept.")
    seq = len(ctx.scope_decisions) + 1
    granted = []
    if decision == "allow":
        for r in grantable:
            g = {"path": r["path"], "kind": r["kind"], "in_profile": r["in_profile"]}
            if r["kind"] == "modify":
                g["baseline_sha256"] = ctx.manifest[r["path"]]["sha256"]
            granted.append(g)
    record = {
        "schema": SCOPE_EXPANSION_SCHEMA,
        "run_id": ctx.plan["run_id"],
        "plan_sha256": rd.plan_sha256(ctx.run_dir),
        "sequence": seq,
        "after_round": label,
        "requests": requests,
        "decision": decision,
        "typed": typed[:200],
        "required_word": word,
        "answer": answer.via,
        "granted": granted,
        "decided_at": rd.iso(rd.utc_now()),
        "source": "interactive",
        "observed_local_account": account(),
    }
    rel_file = f"{SCOPE_DIR}/{seq:02d}.json"
    rd.write_json_once(ctx.run_dir.joinpath(*rel_file.split("/")), record)
    ctx.scope_decisions.append({"file": rel_file, "requests": requests, "decision": decision})
    if decision != "allow":
        ctx.out("Recorded: deny. The scope is unchanged; the run continues with what the implementer produced.")
        return []
    for g in granted:
        if g["kind"] == "modify":
            ctx.editable.append(g["path"])
        else:
            ctx.create_paths = [*(ctx.create_paths or []), g["path"]]
    ctx.out("Recorded: allow (" + ", ".join(g["path"] for g in granted) + "). The implementer resumes.")
    return granted


def _scope_expansion_refs(ctx: Ctx) -> list[dict]:
    refs = []
    for d in ctx.scope_decisions or []:
        data = ctx.run_dir.joinpath(*d["file"].split("/")).read_bytes()
        refs.append({"file": d["file"], "sha256": sha256_bytes(data), "decision": d["decision"]})
    return refs


def _post_images(session_root: Path, changes: ChangeSet) -> dict[str, bytes] | None:
    posts: dict[str, bytes] = {}
    for c in changes.changes:
        data = session_root.joinpath(*c.path.split("/")).read_bytes()
        if sha256_bytes(data) != c.post_sha256:
            return None
        posts[c.path] = data
    return posts


def _run_rounds(ctx: Ctx, inputs: FrozenInputs, manifest: dict, baseline_root: Path) -> dict:
    """Implementer rounds, AIDO verification, review, and bounded correction.

    One total budget, ``correction.max_rounds``, covers both correction
    triggers: AIDO's failed verification (AG-4) and, when
    ``correction.on_review`` is ``auto`` (AG-13), a valid ``changes_requested``
    review of a verified candidate. Every verified candidate is reviewed
    independently; each review cycle's candidate, verification and review are
    kept (``candidates/c<N>``, ``review`` / ``review-c<N>``). A reviewer-driven
    correction that does not end in a new verified candidate leaves the
    previous verified and reviewed candidate standing (except a scope
    violation or an unstable candidate, which fail the session). Reviewer
    failures never trigger a correction. The session ends at a human decision.
    """
    config = ctx.config
    impl_tools = ph.tools_for("implementer", ctx.identity)
    session_dir = ctx.run_dir / "pi-sessions" / "implementer"
    max_rounds = config.correction.max_rounds
    on_review = config.correction.on_review
    create = config.create
    rounds: list[dict] = []
    verifications: list[dict] = []
    cycles: list[dict] = []
    responses: list[dict] = []
    by_trigger = {"verification": 0, "review": 0}
    rounds_used = 0

    def implementer(prompt: str, continue_session: str | None, trigger: str) -> ph.HarnessOutcome:
        label = f"rounds/r{len(rounds) + 1}-implementer"
        o = run_harness(
            ctx, label=label, role="implementer", prompt=prompt, tools=impl_tools,
            continue_session=continue_session, system_append=pr.IMPLEMENTER_SYSTEM_APPEND,
            session_dir=session_dir, cwd=ctx.session_root,
        )
        entry = o.to_json()
        entry["trigger"] = trigger
        entry["label"] = label
        rounds.append(entry)
        return o

    outcome = implementer(
        pr.implementer_task_prompt(
            task_text=ctx.task_text,
            editable=ctx.editable_files,
            command_ids=command_descriptions(config),
            verification_id=config.verification.command,
            editable_scope=list(config.editable_paths),
            create_paths=list(ctx.create_paths or []),
            protected=config.protected_paths,
            scope_requests=bool(
                config.task_scope is not None and config.planning is not None
                and config.planning.allow_scope_expansion and config.planning.max_run_scope_expansions
            ),
        ),
        None,
        "initial",
    )
    status = None
    changes = ChangeSet()
    best: dict | None = None  # the last verified AND reviewed candidate
    while True:
        if outcome.outcome in CONTINUABLE and outcome.session_file is not None:
            granted = scope_requests_after_round(ctx, rounds[-1]["label"])
            if granted:
                outcome = implementer(pr.scope_granted_prompt(granted), outcome.session_file, "scope")
                continue
        changes = detect_changes(
            ctx.session_root, baseline_root, manifest, ctx.editable_files,
            create_paths=list(ctx.create_paths or []),
            agent_written=agent_written_paths(ctx.run_dir),
            # A creation the human allowed during the run (P1-AUTOPLAN-1) on a
            # task without a create scope uses the released create defaults.
            max_created_files=create.max_files if create else (20 if ctx.create_paths else 0),
            max_created_file_bytes=create.max_file_bytes if create else (512 * 1024 if ctx.create_paths else 0),
            protected=config.protected_paths,
        )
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
        if best is not None and posts == best["posts"]:
            # The implementer answered the review without changing the
            # candidate: the reviewed candidate stands, with its response.
            status = "unchanged_after_review_correction"
            break
        label = f"r{len(verifications) + 1}"
        done = verify_candidate(
            ctx.run_dir, config, label,
            baseline_root=baseline_root, manifest=manifest, post_images=posts, cwd_kind="fresh_candidate_copy",
        )
        record = done["record"]
        verifications.append(record)
        ctx.out(
            f"[verification {label}] AIDO ran {config.verification.command} in a fresh copy: "
            f"{'PASSED' if record['command_passed'] else 'FAILED'} (exit {record['return_code']})"
            + ("" if record["candidate_consistent_after_verification"] else "; the copy is no longer the candidate: "
               + copy_inconsistency_text(record["copy_check_after_verification"]))
        )
        if record["command_passed"] and not record["candidate_consistent_after_verification"]:
            status = "verification_mutated_candidate"
            break
        if not record["passed"]:
            if rounds_used >= max_rounds or outcome.session_file is None:
                status = "verification_failed"
                break
            rounds_used += 1
            by_trigger["verification"] += 1
            ctx.out(f"[correction] round {rounds_used} of {max_rounds}: verification failed; the implementer continues")
            outcome = implementer(
                pr.correction_prompt(
                    round_number=rounds_used,
                    max_rounds=max_rounds,
                    verification_id=config.verification.command,
                    exit_code=record["return_code"],
                    timed_out=record["timed_out"],
                    output=done["text"],
                ),
                outcome.session_file,
                "verification",
            )
            continue

        # A verified candidate: snapshot it and review it independently.
        cycle = len(cycles) + 1
        cdir = f"candidates/c{cycle}"
        for rel, data in sorted(posts.items()):
            rd.write_once(ctx.run_dir.joinpath(*cdir.split("/"), *rel.split("/")), data)
        rd.write_once(ctx.run_dir / f"{cdir}.diff", changes.diff_text.encode("utf-8"))
        prior = None
        if best is not None and responses:
            prior = pr.prior_review_context(
                cycle=cycle,
                previous_review_json=(ctx.run_dir / best["review"]["review_file"]).read_text(encoding="utf-8"),
                implementer_response=(ctx.run_dir / responses[-1]["file"]).read_text(encoding="utf-8"),
            )
        review_dir = "review" if cycle == 1 else f"review-c{cycle}"
        ctx.out(f"[review c{cycle}] independent review of the verified candidate by {config.reviewer.model}...")
        review = run_review(
            ctx,
            changed=[c.to_json() for c in changes.changes],
            diff_text=changes.diff_text,
            verification=record,
            verification_text=done["text"],
            rounds_used=rounds_used,
            cwd=done["copy_dir"],
            manifest=manifest,
            post_images=posts,
            review_dir=review_dir,
            prior_context=prior,
        )
        ctx.out(
            f"[review c{cycle}] {review['status']}"
            + (f": {review['verdict']} with {review['findings']} finding(s)" if review["status"] == "valid" else "")
        )
        cycle_record = {
            "cycle": cycle,
            "candidate_dir": cdir,
            "diff_file": f"{cdir}.diff",
            "diff_sha256": sha256_bytes(changes.diff_text.encode("utf-8")),
            "files": {c.path: {"kind": c.kind, "pre_sha256": c.pre_sha256, "post_sha256": c.post_sha256} for c in changes.changes},
            "verified_by": label,
            "review": {k: review.get(k) for k in ("status", "model", "verdict", "findings", "blocking_findings", "review_file", "review_sha256")},
            "prior_review_context_sent": prior is not None,
        }
        cycles.append(cycle_record)
        best = {"changes": changes, "posts": posts, "verified": done, "review": review, "cycle": cycle}
        if on_review == "auto" and review["status"] == "valid" and review["verdict"] == "changes_requested":
            if rounds_used >= max_rounds:
                cycle_record["review_correction"] = "not run: the correction budget is used up"
            elif outcome.session_file is None:
                cycle_record["review_correction"] = "not run: no implementer session to continue"
            else:
                rounds_used += 1
                by_trigger["review"] += 1
                cycle_record["review_correction"] = f"round {rounds_used} of {max_rounds}"
                ctx.out(
                    f"[correction] round {rounds_used} of {max_rounds}: the review requested changes; "
                    "the implementer investigates the findings (advice, not authority)"
                )
                outcome = implementer(
                    pr.review_correction_prompt(
                        round_number=rounds_used,
                        max_rounds=max_rounds,
                        reviewer_model=config.reviewer.model,
                        review_json=(ctx.run_dir / review["review_file"]).read_text(encoding="utf-8"),
                        verification_id=config.verification.command,
                    ),
                    outcome.session_file,
                    "review",
                )
                label_dir = rounds[-1]["label"]
                response_file = f"{label_dir}/final-message.txt"
                responses.append(
                    {
                        "after_review_cycle": cycle,
                        "round": len(rounds),
                        "file": response_file,
                        "sha256": sha256_bytes((ctx.run_dir / response_file).read_bytes()),
                        "harness_outcome": outcome.outcome,
                        "note": "untrusted model text, shown to the human as the implementer's response to the review",
                    }
                )
                continue
        status = "verified"
        break

    fallback = None
    final = None
    if status == "verified":
        final = best
    elif best is not None and status not in NO_FALLBACK:
        fallback = {
            "reason": status,
            "candidate_cycle": best["cycle"],
            "note": (
                "the implementer did not change the candidate in response to the review; the reviewed candidate stands"
                if status == "unchanged_after_review_correction"
                else "the reviewer-driven correction did not produce a new verified candidate; the previous "
                "verified and reviewed candidate stands, and the corrected attempt is NOT applied"
            ),
        }
        ctx.out(f"[correction] {fallback['note']} (cycle {best['cycle']}).")
        status = "verified"
        final = best
    if final is not None:
        changes = final["changes"]
        posts = final["posts"]
    rd.write_once(ctx.run_dir / rd.DIFF_FILE, changes.diff_text.encode("utf-8"))
    review = {"status": "skipped", "reason": "verification did not pass"}
    candidate = None
    if final is not None:
        for rel, data in sorted(posts.items()):
            rd.write_once(ctx.run_dir.joinpath(rd.CANDIDATE_DIR, *rel.split("/")), data)
        files = {}
        for c in changes.changes:
            files[c.path] = {"pre_sha256": c.pre_sha256, "post_sha256": c.post_sha256}
            if c.kind != "modify":
                files[c.path]["kind"] = c.kind
        candidate = {
            "dir": rd.CANDIDATE_DIR,
            "files": files,
            "verified_by": final["verified"]["record"]["label"],
            "review_cycle": final["cycle"],
        }
        review = final["review"]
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
        "correction_rounds_by_trigger": by_trigger,
        "correction_policy": {"max_rounds": max_rounds, "on_review": on_review},
        "correction_fallback": fallback,
        "verifications": verifications,
        "changes": changes.to_json(),
        "diff_file": rd.DIFF_FILE,
        "candidate": candidate,
        "review": review,
        "review_cycles": cycles,
        "implementer_responses_to_review": responses,
        "orchestrator_committed": False,
        "orchestrator_pushed": False,
        "orchestrator_branch_created": False,
        "real_repository_written": False,
        "wait_policy": ph.WAIT_POLICY,
        **({"scope_expansions": _scope_expansion_refs(ctx)} if ctx.scope_decisions else {}),
        **({"unanswered_scope_requests": ctx.unanswered} if ctx.unanswered else {}),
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


def render_history(history: list[dict]) -> list[str]:
    """Earlier review cycles of this session (AG-13): what each reviewer said
    about an EARLIER candidate and how the implementer responded. History
    only: these reviews are not reviews of the candidate being decided."""
    lines = []
    for h in history:
        rv = h.get("body")
        head = f"EARLIER REVIEW (cycle {h['cycle']}, of a previous version; history only)"
        if h.get("is_final"):
            if h.get("response_text") is not None:
                lines.append(f"IMPLEMENTER RESPONSE to the cycle {h['cycle']} review above (untrusted model text; the candidate was not changed):")
                lines += ["    | " + l for l in h["response_text"].splitlines()[:40]]
            continue
        if rv is None:
            lines.append(f"{head}: {h['status']}")
        else:
            lines.append(f"{head} ({h['model']}): {rv['verdict']}")
            lines.append("  " + rv["summary"].replace("\n", "\n  "))
            for f in rv["findings"]:
                loc = f" line {f['line']}" if f.get("line") else ""
                lines.append(f"  - [{f['severity']}/{f['category']}]{loc} {f['message']}")
        if h.get("response_text") is not None:
            lines.append("  IMPLEMENTER RESPONSE (untrusted model text):")
            lines += ["    | " + l for l in h["response_text"].splitlines()[:40]]
    return lines


def render_result(
    result: dict,
    *,
    reviews: list[dict] | None = None,
    notes: list[str] | None = None,
    diff_text: str | None = None,
    history: list[dict] | None = None,
) -> str:
    ch = result["changes"]
    lines = [
        f"AGENT SESSION RESULT  run {result['run_id']}  status: {result['status']}",
        f"Implementer {result['implementer_model']}: {len(result['implementer_rounds'])} harness round(s), "
        f"{result['correction_rounds_used']} correction round(s)",
    ]
    policy = result.get("correction_policy")
    if policy and policy.get("on_review") == "auto":
        bt = result.get("correction_rounds_by_trigger") or {}
        lines.append(
            f"  correction budget {policy['max_rounds']} in total: {bt.get('verification', 0)} after failed verification, "
            f"{bt.get('review', 0)} after review findings"
        )
    for i, r in enumerate(result["implementer_rounds"], 1):
        trigger = {
            "verification": " (after failed verification)",
            "review": " (after review findings)",
            "scope": " (after your scope decision)",
        }.get(r.get("trigger"), "")
        lines.append(
            f"  round {i}{trigger}: {r['outcome']} — turns {r['turns']}, tool calls {sum(r['tool_executions'].values())}, "
            f"{tool_counts_text(r)}, commands {r['command_runs']}, {r['duration_seconds']:.0f} s, "
            f"output tokens {r['usage_output_tokens'] if r['usage_output_tokens'] is not None else 'unknown'}"
        )
    for v in result["verifications"]:
        extra = ""
        if "candidate_consistent_after_verification" in v and not v["candidate_consistent_after_verification"]:
            extra = "  (copy no longer the candidate: " + copy_inconsistency_text(v.get("copy_check_after_verification") or {}) + ")"
        lines.append(f"  AIDO verification {v['label']}: {'PASSED' if v['passed'] else 'FAILED'} (exit {v['return_code']}) -> {v['output_file']}{extra}")
    for ref in result.get("scope_expansions") or []:
        lines.append(f"  SCOPE DECISION during the run ({ref['file']}): {ref['decision']}")
    for u in result.get("unanswered_scope_requests") or []:
        lines.append(f"  SCOPE REQUEST not granted: {u['path']} ({u.get('reason') or u.get('why')})")
    fallback = result.get("correction_fallback")
    if fallback:
        lines.append(f"  NOTE: {fallback['note']} (stood: candidate of review cycle {fallback['candidate_cycle']}; reason {fallback['reason']})")
    lines.append("CHANGED FILES:")
    for c in ch["changes"]:
        if c.get("kind") == "create":
            lines.append(f"  {c['path']}  NEW FILE  +{c['added_lines']}  {c['post_size']} bytes  -> {c['post_sha256'][:12]}")
        else:
            lines.append(f"  {c['path']}  +{c['added_lines']} -{c['removed_lines']}  {c['pre_sha256'][:12]} -> {c['post_sha256'][:12]}")
    generated = ch.get("generated_in_create_scope") or []
    changed_after = ch.get("changed_after_agent_write") or []
    by_command = [p for p in generated if p not in changed_after]
    if by_command:
        lines.append("  (files generated by commands inside the create scope, NOT applied: " + ", ".join(by_command) + ")")
    if changed_after:
        lines.append("  (new files changed after the implementer's own write, e.g. by a command, NOT applied: " + ", ".join(changed_after) + ")")
    other = [p for p in ch["untracked_new_files"] if p not in generated]
    if other:
        lines.append("  (new untracked files in the session copy, NOT applied: " + ", ".join(other) + ")")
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
    if history:
        lines += render_history(history)
    for n in notes or []:
        lines.append(f"  ({n})")
    if diff_text is not None:
        lines += ["", "COMPLETE DIFF:", diff_text]
    return "\n".join(lines)


def _load_for_acceptance(run_dir: Path) -> tuple[Candidate, list[dict], list[str], dict, list[dict]]:
    try:
        c = load_candidate(run_dir)
        reviews, notes = collect_reviews(c)
        history = collect_review_history(c)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    return c, reviews, notes, acceptance_subject(c, reviews, history), history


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
    c, reviews, notes, subject, history = _load_for_acceptance(run_dir)
    shown_sha = subject_sha256(subject)
    out(render_result(c.result, reviews=reviews, notes=notes + c.warnings, diff_text=c.diff_text, history=history))
    out(f"\nDecision subject SHA-256: {shown_sha}")
    reviewed = bool(reviews)
    accept_word = "accept" if reviewed else "accept-without-review"
    if not reviewed:
        out("\nWARNING: there is NO valid independent review of this change.")
    choices = [
        ix.Choice(
            accept_word,
            "apply this exact change to your repository (uncommitted; AIDO never commits or pushes)"
            + ("" if reviewed else " WITHOUT an independent review (a separate confirmation follows)"),
        )
    ]
    if not reviewed:
        choices.append(ix.Choice(
            "review", "first get an independent reviewer-only review of this exact candidate (nothing is applied now)"
        ))
    choices += [
        ix.Choice("reject", "discard the change; your repository is not touched"),
        ix.Choice("show", "show the result, review findings and diff again"),
        ix.Choice("cancel", "decide later; nothing is recorded (agent-accept continues it)"),
    ]
    without_review_confirmed = None
    while True:
        picked = ix.choose(ask, out, question="\nFINAL DECISION:", choices=choices)
        if picked.key == "show":
            out(render_result(c.result, reviews=reviews, notes=notes + c.warnings, diff_text=c.diff_text, history=history))
            out(f"\nDecision subject SHA-256: {shown_sha}")
            continue
        if picked.key == accept_word and not reviewed:
            # PO-AMEND-UX1: acceptance without an independent review needs a
            # separate, deliberate confirmation.
            sure = ix.yes_no(
                ask, out,
                question="\nNO INDEPENDENT REVIEW: no reviewer has checked this change. Apply it anyway?",
                yes_word="accept-without-review",
                yes_label="yes, apply it WITHOUT an independent review",
                no_label="no, go back to the decision (nothing is recorded)",
            )
            if sure.key == "cancel":
                out("Not applied. Nothing was recorded.")
                continue
            if sure.key != "accept-without-review":
                picked = sure
                break
            without_review_confirmed = sure.via
        break
    if picked.key == "review":
        out("Nothing was recorded. The run keeps awaiting your decision.")
        return "review_requested"
    if picked.key not in (accept_word, "reject"):
        out(_not_recorded(picked))
        return "cancelled"
    answer = picked.key
    # R-1: what was shown must still be exactly what is on disk.
    try:
        c2, reviews2, _, subject2, _h = _load_for_acceptance(run_dir)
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
            "answer": picked.via,
            **({"without_review_confirmed": without_review_confirmed} if without_review_confirmed else {}),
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
    kinds = {ch.path: ch.kind for ch in c.changes}
    record["applied_created"] = [p for p in applied.applied if kinds.get(p) == "create"]
    record["created_dirs"] = applied.created_dirs
    record["repository_written"] = bool(applied.applied or applied.created_dirs)
    if applied.refused is not None:
        record["leftover_temp_files"] = applied.leftover_temp_files
        if not applied.applied:
            # The first write failed: no accepted file was written. This is a
            # refusal (apply_refused, exit 1), never a partial apply.
            record["repository_written"] = bool(applied.leftover_temp_files or applied.created_dirs)
            rd.write_json_once(run_dir / rd.APPLY_FILE, record)
            out(f"REFUSED, no accepted file was written: {applied.refused}.")
            if applied.created_dirs:
                out("NOTE: AIDO had created these (empty) directories: " + ", ".join(applied.created_dirs) + ". Remove them if you wish.")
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
            + (" Directories AIDO created: " + ", ".join(applied.created_dirs) + "." if applied.created_dirs else "")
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
            data = None
        if data is None or sha256_bytes(data) != ch.post_sha256:
            mismatched.append(ch.path)
    try:
        status_rows = repository_status(config)
    except Exception as exc:  # noqa: BLE001
        status_rows = [f"(git status failed: {type(exc).__name__})"]
    expected_rows = {f" M {ch.path}" for ch in c.changes if ch.kind != "create"}
    created_rows = {f"?? {ch.path}" for ch in c.changes if ch.kind == "create"}
    other_rows = [r for r in status_rows if r not in expected_rows and not r.startswith("?? ")]
    post_record["repository_consistent_after_verification"] = not mismatched and not other_rows and set(status_rows) >= expected_rows
    post_record["post_images_changed_after_verification"] = mismatched
    post_record["unexpected_git_status_rows"] = other_rows
    post_record["untracked_after_verification"] = [r for r in status_rows if r.startswith("?? ")]
    # A created file Git does not list as untracked is most likely matched by
    # .gitignore: it exists with the accepted bytes, but Git will not track it.
    not_listed = sorted(r[3:] for r in created_rows - set(status_rows))
    if created_rows:
        post_record["created_files_not_listed_as_untracked"] = not_listed
    record["post_apply_verification"] = post_record
    rd.write_json_once(run_dir / rd.APPLY_FILE, record)
    stage = rd.apply_stage(record)
    created_n = len(record["applied_created"])
    out(
        f"Applied {len(applied.applied)} file(s) to your repository (uncommitted)"
        + (f", {created_n} of them NEW" if created_n else "") + "."
    )
    if created_rows and not_listed:
        out("WARNING: Git does not list these new files as untracked (ignored by .gitignore?): " + ", ".join(not_listed))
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
    out("Nothing was staged or committed. Review with 'git status' / 'git diff' (new files are untracked: add them yourself) and commit yourself if you want to keep it.")
    return result


def status_text(run_dir: Path) -> str:
    stage = rd.derive_stage(run_dir)
    nxt = {
        "awaiting_session_approval": f"ai-dev-orchestrator agent-approve --run-dir \"{run_dir}\"",
        "approved_ready_to_run": f"ai-dev-orchestrator agent-run --run-dir \"{run_dir}\" --transmit-approved-source --real-agent",
        "awaiting_acceptance": (
            f"ai-dev-orchestrator agent-accept --run-dir \"{run_dir}\"   (or, for a reviewer-only review first: "
            f"agent-do --run-dir \"{run_dir}\" --project <project> --transmit-approved-source --real-agent)"
        ),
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
