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
from ai_dev_orchestrator.agent import confine as cf
from ai_dev_orchestrator.agent.candidate import (
    Candidate,
    CandidateIntegrityError,
    FrozenInputs,
    acceptance_subject,
    collect_review_history,
    collect_reviews,
    completed_reviews,
    load_candidate,
    read_frozen_inputs,
    subject_sha256,
)
from ai_dev_orchestrator.agent.config import DEFAULT_ENDPOINT_ID, AgentConfigError, AgentSessionConfig, load_agent_config
from ai_dev_orchestrator.agent.locks import AgentLockBusy, operation_lock
from ai_dev_orchestrator.agent.workspace import (
    AgentWorkspaceRefused,
    ChangeSet,
    FileChange,
    apply_accepted_changes,
    check_copy,
    copy_inconsistency_text,
    config_scope,
    copy_tracked_files,
    detect_changes,
    file_diff,
    is_inside,
    is_protected,
    materialize_candidate,
    observe_workspace,
    remove_tree,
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
TEAM_APPROVAL_TEXT = (
    "I approve this bounded agent session: the task, the source transmission to every listed "
    "model at its own listed endpoint, and the listed command executions, as shown."
)
CONTINUABLE = ("completed", "provider_output_exhausted", "tool_budget_exhausted")
REVIEW_RETRY_ELIGIBLE = ("provider_output_exhausted", "unusable_output")
# After a reviewer-driven correction attempt that does not end in a new
# verified candidate, the previous verified and reviewed candidate stands
# (AG-13) -- except after these, which fail the whole session closed.
NO_FALLBACK = ("scope_violation", "candidate_unstable", "tester_tests_modified")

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


def _workspace_env_executable(config: AgentSessionConfig, exe: str) -> bool:
    """WS-1: in Workspace Mode the project's own interpreter may live in a
    virtual-environment directory of the workspace (``.venv/``, ``venv/``,
    ``.tox/``, ``.nox/``): such a directory is always excluded from the
    snapshot, so no model can read or change it through AIDO, and commands run
    it by its absolute path in the real workspace, never from a copy."""
    from ai_dev_orchestrator.agent.workspace_mode import EXECUTABLE_DIR_NAMES

    if config.workspace is None:
        return False
    try:
        rel = os.path.relpath(os.path.realpath(exe), os.path.realpath(config.workspace_path))
    except ValueError:
        return False
    first = rel.replace(os.sep, "/").split("/")[0]
    return not rel.startswith("..") and first.lower() in EXECUTABLE_DIR_NAMES


def _validate_commands(config: AgentSessionConfig) -> None:
    for cid, profile in config.commands.items():
        exe = profile.executable
        if not os.path.isfile(exe):
            raise _refuse("command_executable_missing", f"command {cid!r}: executable does not exist")
        if is_inside(exe, config.runs_root) or (
            is_inside(exe, config.workspace_path) and not _workspace_env_executable(config, exe)
        ):
            raise _refuse("command_executable_inside_workspace", f"command {cid!r}: executable must be outside the workspace and runs root")


def _endpoint_json(config: AgentSessionConfig) -> dict:
    return _endpoint_json_of(config.provider.endpoint)


def _endpoint_json_of(e) -> dict:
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
    scope = config_scope(obs, config)
    create_paths = unprotected_create_paths(config)
    if protected and not scope.paths and not create_paths:
        raise AgentWorkspaceRefused("scope_all_protected", "every editable and create entry is protected by the project profile")
    editable = scope.baseline
    identity = ph.harness_identity(config)
    _validate_commands(config)
    title = next((line.strip("# ").strip() for line in task_text.splitlines() if line.strip()), "")[:120]
    create = None
    if (config.create is not None or config.workspace is not None) and create_paths:
        max_files, max_bytes = config.create_limits
        create = {
            "paths": create_paths,
            "max_files": max_files,
            "max_file_bytes": max_bytes,
            "tracked_files_in_scope_not_overwritable": len(tracked_in_create_scope(obs.tracked, create_paths)),
            "rule": (
                "only NEW files the implementer writes itself, inside these paths; never over a tracked file; "
                "files generated by commands are reported and never applied"
            ) if config.workspace is None else (
                "only NEW files the implementer writes itself, anywhere in the workspace except protected paths, .git "
                "and excluded names; never over an existing file; never inside an existing directory the snapshot "
                "left out; files generated by commands are reported and never applied"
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
            **(
                {
                    "mode": "workspace",
                    "snapshot": {
                        "files": len(obs.tracked),
                        "untracked": len(obs.untracked),
                        "with_uncommitted_changes": len(obs.modified),
                        "excluded": len(obs.excluded),
                        "bytes": obs.total_bytes,
                        "exclude_patterns": list(config.workspace.exclude),
                    },
                }
                if config.workspace is not None else {}
            ),
            "editable": editable,
            "editable_scope": list(config.editable_paths),
            "editable_excluded_not_utf8": list(scope.excluded_not_utf8),
            **({"editable_excluded_protected": list(scope.excluded_protected)} if protected else {}),
            "create": create,
        },
        "authority": {
            **({"workspace_mode": (
                "WS-1: the whole workspace snapshot (tracked and untracked files, uncommitted changes as they are, "
                "minus exclusions) is copied; the implementer may change any UTF-8 file and create files anywhere in "
                "the copy except protected paths, .git and excluded names; accepted changes are applied with each file "
                "pinned to its snapshot bytes. " + _ws_note(config)
            )} if config.workspace is not None else {}),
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
        **({"team": _team_plan_entry(config, identity)} if _has_team(config) else {}),
    }


def _has_team(config: AgentSessionConfig) -> bool:
    """More destinations than the released implementer + reviewer at one endpoint."""
    return bool(config.endpoints or config.multi_reviewer or config.tester is not None)


def session_destinations(config: AgentSessionConfig) -> list[dict]:
    """Every distinct (endpoint, model) an approved session sends source to
    (the planner has finished by then), in role order."""
    seen: dict[tuple, dict] = {}
    for role in [config.implementer, *([config.tester] if config.tester is not None else []), *config.reviewers]:
        d = role_destination(config, role)
        seen.setdefault((d["endpoint_id"], d["model"]), d)
    return list(seen.values())


def role_destination(config: AgentSessionConfig, role) -> dict:
    """The one destination of ``role``: exactly what ``resolve_routes`` and
    ``Ctx.route_for`` use for its requests."""
    eid = config.role_endpoint_id(role)
    return {"endpoint_id": eid, "endpoint": _endpoint_json_of(config.endpoint_authority(eid)), "model": role.model}


def _team_plan_entry(config: AgentSessionConfig, identity) -> dict:
    """WS-A10..A12: every role's (endpoint, model) and the review gate."""
    def one(role, **extra) -> dict:
        eid = config.role_endpoint_id(role)
        return {"endpoint_id": eid, "endpoint": _endpoint_json_of(config.endpoint_authority(eid)),
                **role_plan(role, identity), **extra}

    return {
        "implementer": one(config.implementer),
        **({"tester": one(config.tester)} if config.tester is not None else {}),
        "reviewers": [one(r, required=r.required, tools=r.tools) for r in config.reviewers],
        "review_gate": ("every REQUIRED reviewer reviews the same verified candidate independently; the gate passes only "
                        "when all of them approve it; a missing, stalled or invalid required review is incomplete, never approval"),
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


def _ws_note(config=None) -> str:
    from ai_dev_orchestrator.agent.workspace_mode import execution_note

    return execution_note(config)


def _render_workspace_scope(plan: dict) -> list[str]:
    s = plan["workspace"]["snapshot"]
    create = plan["workspace"].get("create") or {}
    lines = [
        "WORKSPACE MODE: the whole workspace, as it is now",
        f"  snapshot: {s['files']} files ({s['untracked']} untracked, {s['with_uncommitted_changes']} with uncommitted changes), "
        f"{s['excluded']} excluded and never copied",
        f"  editable: {len(plan['authority']['editable_paths'])} UTF-8 file(s); "
        f"{len(plan['workspace'].get('editable_excluded_not_utf8') or [])} non-UTF-8 file(s) can be read but not changed",
        f"  new files: anywhere except protected paths, .git and excluded names; at most {create.get('max_files')} "
        f"files of at most {create.get('max_file_bytes')} bytes each",
        "  your uncommitted changes are kept: each accepted file is applied only if it still has its snapshot bytes",
    ]
    if s.get("exclude_patterns"):
        lines.append("  your exclude patterns: " + ", ".join(s["exclude_patterns"]))
    protected = plan["authority"].get("protected_paths") or []
    if protected:
        lines.append("  PROTECTED (never changed or created): " + ", ".join(protected))
    return lines


def _render_editable(plan: dict) -> list[str]:
    if plan["workspace"].get("mode") == "workspace":
        return _render_workspace_scope(plan)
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
        + ("" if ep["transport_tls"] else "   NOT TLS-ENCRYPTED")
        + (f"   (the default endpoint; this team routes roles as listed under ROLE TEAM)" if plan.get("team") else ""),
        *render_role("IMPLEMENTER", imp, pi_version),
        "  per round: " + ", ".join(f"{k}={v}" for k, v in imp["budgets_per_round"].items()),
        corr_line,
        *render_role("REVIEWER 1 (of the team below)" if plan.get("team") else "REVIEWER", rev, pi_version),
        f"  tools: {rev['tools']}, at most 2 attempts",
        "  per attempt: " + ", ".join(f"{k}={v}" for k, v in rev["budgets_per_attempt"].items()),
        *_render_team(plan),
        "",
        "SOURCE TRANSMISSION: " + plan["authority"]["source_transmission"],
        "GIT: " + plan["authority"]["orchestrator_git_writes"],
    ]
    return "\n".join(lines)


def _render_team(plan: dict) -> list[str]:
    team = plan.get("team")
    if not team:
        return []
    def ep(e):
        a = e["endpoint"]
        return f"{a['scheme']}://{a['host']}:{a['port']}{a['base_path']}" + ("" if a["transport_tls"] else " NOT TLS-ENCRYPTED")
    lines = ["ROLE TEAM (model @ endpoint):",
             f"  implementer {team['implementer']['model']} @ {team['implementer']['endpoint_id']} ({ep(team['implementer'])})"]
    if team.get("tester"):
        t = team["tester"]
        lines.append(f"  tester {t['model']} @ {t['endpoint_id']} ({ep(t)}): reads the source, writes NEW test files only")
    for i, r in enumerate(team["reviewers"]):
        lines.append(f"  reviewer {i + 1} {r['model']} @ {r['endpoint_id']} ({ep(r)}) "
                     f"{'REQUIRED' if r['required'] else 'advisory'}, tools {r['tools']}")
    lines.append("  review gate: " + team["review_gate"])
    return lines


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


# -- routes: which endpoint each role talks to (WS-A10/A11) ------------------------

NO_API_KEY = "no_api_key"  # a keyless server's fixed placeholder; never authentication


@dataclass(frozen=True)
class Route:
    """One endpoint as a run uses it. ``key_source`` names where the key came
    from (an environment variable name, or the placeholder); never the key."""

    endpoint_id: str
    base_url: str
    api_key: str
    key_source: str


def base_url_from_authority(authority) -> str:
    return f"{authority.scheme}://{authority.host}:{authority.port}{authority.base_path}"


def _named_endpoint_base_url(config: AgentSessionConfig, endpoint_id: str) -> str:
    from ai_dev_orchestrator.review.egress import (
        ReviewerEndpointAuthority, check_reviewer_destination, reviewer_request_url,
    )
    from ai_dev_orchestrator.review.models import ReviewerEgressRefused

    authority = config.endpoints[endpoint_id].endpoint
    url = base_url_from_authority(authority)
    try:  # the URL AIDO builds must parse back to exactly the authority
        check_reviewer_destination(reviewer_request_url(url), ReviewerEndpointAuthority.from_config(authority))
    except ReviewerEgressRefused as exc:  # pragma: no cover - the config validator admits only parseable fields
        raise _refuse("endpoint_mismatch", f"endpoint {endpoint_id!r}: {exc}") from None
    return url


def check_destinations(config: AgentSessionConfig, env, roles: list | None = None) -> None:
    """Offline destination check before any decision or send: the default
    endpoint's environment base URL (only when a role uses it) and the
    presence of each named endpoint's key variable. No key VALUE is read.
    ``roles``: only those roles' endpoints (a review-only session has one)."""
    for eid in config.used_endpoint_ids(roles):
        if eid == DEFAULT_ENDPOINT_ID:
            check_base_url(config, env.get(BASE_URL_ENV))
            continue
        _named_endpoint_base_url(config, eid)
        name = config.endpoints[eid].api_key_env
        if name is not None and name not in env:
            raise _refuse("key_env_missing", f"{name} (the key of endpoint {eid!r}) is not set")


def resolve_routes(config: AgentSessionConfig, env, roles: list | None = None) -> dict[str, Route]:
    """Every endpoint a role of this config uses, with its key (or only those
    of ``roles``: no other endpoint's key is read). Called only after every
    offline check of a run."""
    routes: dict[str, Route] = {}
    for eid in config.used_endpoint_ids(roles):
        if eid == DEFAULT_ENDPOINT_ID:
            routes[eid] = Route(eid, check_base_url(config, env.get(BASE_URL_ENV)), read_key(env), KEY_ENV)
            continue
        url = _named_endpoint_base_url(config, eid)
        name = config.endpoints[eid].api_key_env
        if name is None:
            routes[eid] = Route(eid, url, NO_API_KEY, "placeholder (keyless endpoint)")
            continue
        key = env.get(name, "")
        if not key.strip():
            raise _refuse("key_env_missing", f"{name} (the key of endpoint {eid!r}) is not set")
        routes[eid] = Route(eid, url, key, name)
    return routes


def route_secrets(routes: dict[str, Route]) -> list[str]:
    out: list[str] = []
    for r in routes.values():
        out += [s for s in (r.api_key, r.base_url) if s and s != NO_API_KEY and s not in out]
    return out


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


def destination_check_text(config: AgentSessionConfig, roles: list) -> str:
    """What ``check_destinations`` established, for the human."""
    parts = []
    ids = config.used_endpoint_ids(roles)
    if DEFAULT_ENDPOINT_ID in ids:
        parts.append(f"{BASE_URL_ENV} matches the endpoint above" if ids == [DEFAULT_ENDPOINT_ID]
                     else f"{BASE_URL_ENV} matches the default endpoint above")
    named = [i for i in ids if i != DEFAULT_ENDPOINT_ID]
    if named:
        parts.append(f"requests to {', '.join(named)} are built from the address(es) shown above")
    return "[OK] " + "; ".join(parts) + " (the key is not read here)."


def account() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "(unknown)"


def interactive_consent(
    *, ask: Ask, out: Out, what: str, models: str = "", host: str = "", tls: bool = True,
    destinations: list[dict] | None = None,
) -> dict | None:
    """approve/reject, then 'transmit' and (for http) 'plaintext', through the
    shared prompt helper. Returns the record fields, or None when cancelled or
    interrupted (nothing is recorded then). ``destinations`` (a team): every
    model with its own host, instead of one ``models`` at one ``host``."""
    if destinations is None:
        where, plain = f"{models} at {host}", [] if tls else [host]
    else:
        def at(d: dict) -> str:
            return f"{d['endpoint']['host']}:{d['endpoint']['port']}"

        where = ", ".join(f"{d['model']} at {at(d)}" for d in destinations)
        plain = sorted({at(d) for d in destinations if not d["endpoint"]["transport_tls"]})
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
            ask, out, question=f"\nSOURCE TRANSMISSION: repository source will be sent to {where}.",
            yes_word="transmit", yes_label=f"yes, send repository source to {where}",
        )
        if sent.key != "transmit":
            out(_not_recorded(sent))
            return None
        fields["transmission_confirmed"] = True
        if plain:
            sure = ix.yes_no(
                ask, out,
                question=f"\nPLAINTEXT TRANSPORT: {', '.join(plain)} {'is' if len(plain) == 1 else 'are'} http, "
                         "NOT TLS-ENCRYPTED; the source is sent unencrypted.",
                yes_word="plaintext", yes_label="yes, accept sending it over plaintext http",
            )
            if sure.key != "plaintext":
                out(_not_recorded(sure))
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
    check_destinations(config, env)
    out("\n" + destination_check_text(config, [config.implementer, *config.reviewers,
                                               *([config.tester] if config.tester is not None else [])]))
    ep = plan["provider"]["endpoint"]
    if _has_team(config):
        fields = interactive_consent(ask=ask, out=out, what="this whole agent session",
                                     destinations=session_destinations(config))
    else:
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
        record["approval_text"] = TEAM_APPROVAL_TEXT if _has_team(config) else APPROVAL_TEXT
    rd.write_json_once(run_dir / rd.APPROVAL_FILE, record)
    out(f"Recorded: {fields['decision']}.")
    return fields["decision"]


def _authorization_ref(authorization: dict) -> dict:
    """What a session approval records about the workspace authorization it
    relied on: a persistent one by file and digest; a session-only one in full
    (it exists nowhere else)."""
    from ai_dev_orchestrator.agent.workspace_mode import authorization_subject  # noqa: F401 (documented dependency)

    ref = {k: authorization.get(k) for k in ("scope", "granted_at", "expires_at", "plaintext_acknowledged")}
    ref["subject_sha256"] = rd.sha256_hex(rd.canonical_json(authorization["subject"]))
    if authorization.get("scope") == "persistent":
        ref["file"] = authorization.get("_file")
        ref["file_sha256"] = authorization.get("_sha256")
    else:
        ref["record"] = {k: v for k, v in authorization.items() if not k.startswith("_")}
    return ref


def _check_approval_authorization(approval: dict, config: AgentSessionConfig) -> None:
    """WS-1: an approval recorded under a workspace authorization is consumed
    only while that authorization still holds for this exact config (not
    revoked, not expired, same root, endpoint, models, exclusions and
    protections)."""
    from ai_dev_orchestrator.agent.workspace_mode import _read_json, check_record

    if config.workspace is None:
        raise _refuse("approval_mismatch", "a workspace authorization approval needs a Workspace Mode config")
    ref = approval.get("workspace_authorization") or {}
    if ref.get("scope") == "persistent":
        record, _data = _read_json(Path(ref.get("file") or ""))
        if record is None:
            raise _refuse("workspace_authorization_missing", "the persistent workspace authorization was revoked or is unreadable; nothing was sent")
    else:
        record = ref.get("record")
    why = check_record(record, config)
    if why != "valid":
        raise _refuse("workspace_authorization_invalid", f"the workspace authorization no longer holds ({why}); nothing was sent")


def approve_session_by_authorization(run_dir: Path, authorization: dict, *, out: Out, environ: dict | None = None) -> str:
    """WS-1: record the session approval from a valid workspace authorization,
    without a prompt. The plan is shown; the record binds the plan, task and
    config digests exactly as an interactive approval does, says it came from
    the authorization, and the run re-checks that authorization before it
    reads the credential."""
    from ai_dev_orchestrator.agent.workspace_mode import check_record

    env = os.environ if environ is None else environ
    stage = rd.derive_stage(run_dir)
    if stage != "awaiting_session_approval":
        raise _refuse("wrong_stage", f"this run is at stage {stage!r}, not awaiting_session_approval")
    shown, config = _frozen(run_dir)
    why = check_record(authorization, config)
    if config.workspace is None or why != "valid":
        raise _refuse("workspace_authorization_invalid", f"the workspace authorization does not cover this session ({why})")
    out(render_plan(shown.plan, shown.task_text))
    check_destinations(config, env)
    record = {
        "schema": APPROVAL_SCHEMA,
        "run_id": shown.plan["run_id"],
        "plan_sha256": shown.plan_sha256,
        "task_sha256": shown.task_sha256,
        "agent_config_sha256": shown.config_sha256,
        "approved_at": rd.iso(rd.utc_now()),
        "source": "workspace_authorization",
        "observed_local_account": account(),
        "decision": "approve",
        "transmission_confirmed": True,
        **({"plaintext_acknowledged": True} if authorization.get("plaintext_acknowledged") else {}),
        "approval_text": TEAM_APPROVAL_TEXT if _has_team(config) else APPROVAL_TEXT,
        "workspace_authorization": _authorization_ref(authorization),
    }
    rd.write_json_once(run_dir / rd.APPROVAL_FILE, record)
    out(f"\nAuthorized by the {authorization.get('scope')} workspace authorization granted {authorization.get('granted_at')} "
        f"(expires {authorization.get('expires_at')}); no further transmission confirmation is needed for this task.")
    return "approve"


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
    # WS-1: existing workspace directories the snapshot left out (no new file there).
    create_blocked_dirs: list[str] | None = None
    # WS-A10/A11: every endpoint a role uses; None = the single default route.
    routes: dict[str, Route] | None = None
    # WS-A14/A15 (Workspace Mode). ``prefix`` places one step attempt's records
    # under steps/s<k>/a<n>/ ("" = the released layout); ``vprefix`` keeps its
    # verification labels unique; ``verification_command`` is the step's own
    # check; ``written_base`` carries the agent-written digests of files
    # created by earlier approved steps; ``step_base_posts`` is the approved
    # candidate before this step (None = not a multi-step run); ``recovery``
    # lets the human retry a failed reviewer on the same verified candidate.
    prefix: str = ""
    vprefix: str = ""
    verification_command: str | None = None
    written_base: dict | None = None
    step_base_posts: dict | None = None
    recovery: bool = False
    # WS-A16: every test an independent Tester wrote for this task so far
    # (path -> SHA-256 of the Tester's own bytes), earlier steps included. It
    # holds for the whole task: every candidate must contain exactly these.
    tester_protected: dict[str, str] | None = None
    # WS-A14: the last step's reviewers review the COMPLETE task diff (every
    # step combined, against the original snapshot), so the final approval
    # covers the cumulative change, not only the last increment.
    final_step: bool = False

    @property
    def verify_id(self) -> str:
        return self.verification_command or self.config.verification.command

    @property
    def editable_files(self) -> list[str]:
        return list(self.editable) if self.editable is not None else list(self.config.editable_paths)

    def route_for(self, role_cfg) -> Route:
        eid = self.config.role_endpoint_id(role_cfg)
        if self.routes is not None:
            return self.routes[eid]
        return Route(DEFAULT_ENDPOINT_ID, self.base_url, self.api_key, KEY_ENV)

    def secrets(self) -> list[str]:
        if self.routes is not None:
            return route_secrets(self.routes)
        return [self.api_key, self.base_url]


def agent_written_paths(run_dir: Path, rounds_dir: str = "rounds") -> dict[str, str]:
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
    for audit in sorted(run_dir.joinpath(*rounds_dir.split("/")).glob("*/audit.jsonl")):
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


def verify_in(run_dir: Path, config: AgentSessionConfig, label: str, cwd: Path, *, cwd_kind: str,
              command_id: str | None = None, extra_targets: list[str] | None = None) -> dict:
    """Run AIDO's frozen verification command (or, for one step of a
    multi-step run, that step's frozen command) once in ``cwd`` and record it."""
    from ai_dev_orchestrator.verification.runner import (
        decode_verification_output,
        run_configured_verification,
        validate_verification_executable,
    )

    command_id = command_id or config.verification.command
    profile = config.commands[command_id]
    if _workspace_env_executable(config, profile.executable):
        # WS-1 (WS-A5): the project's own interpreter in an always-excluded
        # environment directory of the workspace. 5F2D's requirements 1-3
        # (configured, absolute, an existing regular file) are checked here;
        # requirement 4 (outside the workspace) is what WS-A5 amends, for these
        # directories in Workspace Mode only. No model can read or change them.
        exe = profile.executable
        if not os.path.isabs(exe) or not os.path.isfile(exe) or os.path.islink(exe):
            raise _refuse("verification_executable_invalid", "the verification executable is not an existing absolute regular file")
    else:
        exe = validate_verification_executable(profile.executable, workspace_root=str(cwd))
    args = list(profile.args) + list(extra_targets or [])  # WS-A16: the Tester's test files (AIDO-observed paths)
    confined = cf.enabled(config)
    if confined:
        # WS-A17: AIDO labels only its own copy Low (never the user's folder:
        # the post-apply run in the real folder may read it but write nowhere
        # except AIDO's temp directory).
        tmp = run_dir / "lowtmp" / label
        try:
            if cwd_kind == "real_repository":
                cf.label_low(tmp)
            else:
                cf.prepare(cwd, tmp)
        except cf.ConfinementError as exc:
            raise _refuse(exc.category, str(exc)) from None
        wrapped = cf.wrap([exe, *args], tmp)
        exe, args = validate_verification_executable(wrapped[0], workspace_root=str(cwd)), wrapped[1:]
    execution = run_configured_verification(
        executable=exe,
        args=args,
        cwd=str(cwd),
        timeout_seconds=profile.timeout_seconds,
        max_output_bytes=profile.max_output_bytes,
    )
    text, _ = decode_verification_output(execution.output_bytes)
    out_file = run_dir / "verification" / f"{label}.output.txt"
    rd.write_once(out_file, execution.output_bytes)
    record = {
        "label": label,
        "command_id": command_id,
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
        "child_effects": cf.CHILD_EFFECTS if confined else "not sandboxed",
        **({"confinement": cf.MODE} if confined else {}),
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
    command_id: str | None = None,
    extra_targets: list[str] | None = None,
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
    done = verify_in(run_dir, config, label, copy_dir, cwd_kind=cwd_kind, command_id=command_id,
                     extra_targets=extra_targets)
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
    role_cfg=None,
    create_paths_override: list[str] | None = None,
    create_protected_override: list[str] | None = None,
) -> ph.HarnessOutcome:
    if role_cfg is None:
        role_cfg = {"implementer": ctx.config.implementer, "planner": ctx.config.planner,
                    "tester": ctx.config.tester}.get(role, ctx.config.reviewer)
    route = ctx.route_for(role_cfg)
    ev = ctx.run_dir / label
    ev.mkdir(parents=True, exist_ok=False)
    agent_dir = ctx.agent_root / label.replace("/", "_")
    ph.prepare_agent_dir(agent_dir, base_url=route.base_url, role=role_cfg, config=ctx.config)
    audit = ev / "audit.jsonl"
    commands = role == "implementer" and ph.COMMAND_TOOL in tools
    confine_tmp = None
    if commands and cf.enabled(ctx.config):
        # WS-A17: the implementer's commands run confined in this copy.
        confine_tmp = ctx.run_dir / "lowtmp" / label.replace("/", "_")
        try:
            cf.prepare(cwd, confine_tmp)
        except cf.ConfinementError as exc:
            raise _refuse(exc.category, str(exc)) from None
    policy = ph.build_guard_policy(
        confine_tmp=confine_tmp,
        role=role,
        workspace_root=cwd,
        allowed_tools=tools,
        editable=[] if role == "tester" else ctx.editable_files,
        config=ctx.config,
        budgets=role_cfg.budgets,
        audit_log=audit,
        commands=commands,
        create_paths=create_paths_override if create_paths_override is not None else (ctx.create_paths or []),
        create_protected_paths=(create_protected_override if create_protected_override is not None
                                else sorted({*(ctx.create_protected or []), *(ctx.tester_protected or {})})),
        create_blocked_dirs=ctx.create_blocked_dirs or [],
    )
    policy_bytes = json.dumps(policy, indent=1).encode("utf-8")
    rd.write_once(ev / "guard-policy.json", policy_bytes)
    if policy.get("external_read"):
        system_append = system_append + pr.WHOLE_COMPUTER_NOTE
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
    if ctx.config.endpoints:
        rd.write_json_once(ev / "route.json", {
            "endpoint_id": route.endpoint_id, "model": role_cfg.model,
            "endpoint": _endpoint_json_of(ctx.config.endpoint_authority(route.endpoint_id)),
            "key_source": route.key_source,
        })
    wire = ph.reasoning_wire(role_cfg, ctx.identity.pi_version)
    at = f" @ {route.endpoint_id}" if ctx.config.endpoints else ""
    ctx.out(
        f"[{label}] {role} {role_cfg.model}{at}: running (wall {role_cfg.budgets.wall_clock_seconds} s, "
        f"idle {role_cfg.budgets.idle_timeout_seconds} s; thinking {wire['summary']})..."
    )
    outcome = ph.run_pi_session(
        argv=argv,
        env=ph.build_pi_env(api_key=route.api_key, policy_file=ev / "guard-policy.json"),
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
    role_cfg=None,
) -> dict:
    """The independent review: at most 2 attempts, unchanged strict parser,
    and a candidate-consistency check of the reviewed copy afterwards (R-2).

    In Workspace Mode a reply that is as a whole one Markdown JSON fence is
    unwrapped before that parser (``review_team.review_reply_text``) and the
    attempt records ``reply_envelope``; the raw reply stays in
    ``final-message.txt``. Elsewhere a fenced reply is rejected as before.

    ``review_dir`` is ``review`` for the first review of a session (as
    released) and ``review-c<N>`` for the re-review of cycle N after a
    reviewer-driven correction (AG-13), which also carries ``prior_context``."""
    from ai_dev_orchestrator.agent.review_team import review_reply_text
    from ai_dev_orchestrator.review.models import ReviewParseError, ReviewValidationError, parse_model_review_response

    rv_cfg = role_cfg if role_cfg is not None else ctx.config.reviewer
    reviewer_tools = ph.tools_for("reviewer", ctx.identity, reviewer_tools=rv_cfg.tools)
    base = dict(
        task_text=ctx.task_text,
        changed=changed,
        diff_text=diff_text,
        verification_id=ctx.verify_id,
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
            session_dir=ctx.run_dir / "pi-sessions" / (f"reviewer-{attempt}" if review_dir == "review"
                                                       else f"{review_dir.replace('/', '-')}-reviewer-{attempt}"),
            cwd=cwd,
            role_cfg=rv_cfg,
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
            reply = outcome.final_text
            if ctx.config.workspace is not None:
                reply, envelope = review_reply_text(reply)
                if envelope:
                    entry["reply_envelope"] = envelope
            try:
                result = parse_model_review_response(reply)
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
                    "model": rv_cfg.model,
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
        review = {"status": "unavailable", "model": rv_cfg.model, "attempts": attempts}
    after = check_copy(cwd, manifest, post_images)
    review["reviewed_copy"] = str(cwd.relative_to(ctx.run_dir)).replace("\\", "/")
    review["candidate_consistent_after_review"] = after["consistent"]
    review["copy_check_after_review"] = after
    if review["status"] == "valid" and not after["consistent"]:
        review["status"] = "invalidated"
        review["invalidated_reason"] = "the reviewed copy no longer matched the candidate after the review"
    return review


def run_review_team(ctx: Ctx, *, review_dir: str = "review", retained: dict | None = None, **kwargs) -> dict:
    """WS-A12: every configured reviewer reviews the same verified candidate
    independently (sequentially, same prompt, no reviewer sees another's
    conclusions about it); AIDO merges the results deterministically. With one
    reviewer this is exactly the released ``run_review``.

    ``retained`` (WS-A15): reviewer index -> that reviewer's earlier result on
    this exact verified candidate; such a reviewer is not run again."""
    from ai_dev_orchestrator.agent import review_team as rt

    config = ctx.config
    retained = retained or {}
    if not config.multi_reviewer:
        if 0 in retained:
            ctx.out(f"[{review_dir}] the earlier valid review of this exact candidate is kept (not repeated)")
            return dict(retained[0])
        one = run_review(ctx, review_dir=review_dir, **kwargs)
        if ctx.recovery:
            rd.write_json_once(ctx.run_dir.joinpath(*review_dir.split("/"), "result.json"), one)
        return one
    entries = []
    for i, rv in enumerate(config.reviewers):
        eid = config.role_endpoint_id(rv)
        label = rt.reviewer_label(i, eid, rv.model)
        if i in retained:
            one = dict(retained[i])
            ctx.out(f"[{review_dir}] {label}: kept from the earlier review of this exact candidate ({one['status']})")
        else:
            ctx.out(f"[{review_dir}] reviewer {label} ({'required' if rv.required else 'advisory'}) reviews independently...")
            one = run_review(ctx, review_dir=f"{review_dir}/reviewer-{i + 1}", role_cfg=rv, **kwargs)
            if ctx.recovery:
                rd.write_json_once(ctx.run_dir.joinpath(*review_dir.split("/"), f"reviewer-{i + 1}", "result.json"), one)
            ctx.out(f"[{review_dir}] {label}: {one['status']}"
                    + (f", {one['verdict']} with {one['findings']} finding(s)" if one["status"] == "valid" else ""))
        body = None
        if one["status"] == "valid":
            body = json.loads((ctx.run_dir / one["review_file"]).read_text(encoding="utf-8"))
        entries.append({
            "label": label, "endpoint": eid, "model": rv.model, "required": rv.required, "status": one["status"],
            "verdict": one.get("verdict"), "body": body, "review_file": one.get("review_file"),
            "review_sha256": one.get("review_sha256"), "result": one,
        })
    doc = rt.merge(entries)
    data = rt.merged_bytes(doc)
    merged_file = f"{review_dir}/merged-review.json"
    rd.write_once(ctx.run_dir.joinpath(*merged_file.split("/")), data)
    status = "incomplete" if doc["gate"] == rt.GATE_INCOMPLETE else "valid"
    ctx.out(f"[{review_dir}] merged: gate {doc['gate']} ({len(doc['findings'])} distinct finding(s))")
    return {
        "status": status,
        "model": ", ".join(e["label"] for e in entries),
        "verdict": doc["verdict"],
        "gate": doc["gate"],
        "findings": len(doc["findings"]),
        "blocking_findings": sum(1 for f in doc["findings"] if f["severity"] in ("blocker", "major")),
        "review_file": merged_file,
        "review_sha256": sha256_bytes(data),
        "reviewers": [{k: v for k, v in e.items() if k != "body"} for e in entries],
        "candidate_consistent_after_review": all(e["result"].get("candidate_consistent_after_review") for e in entries),
    }


def _scrub_pi_files(ctx: Ctx, stderr_root: Path | None = None) -> int:
    """Scrub the key/base URL from files Pi itself wrote (sessions, stderr).

    Bytes that are not UTF-8 (a process killed while writing) are kept as they
    are and do not stop the scrub. ``stderr_root`` (the planner's rounds)
    narrows where stderr files are looked for."""
    count = 0
    secrets_ = ctx.secrets()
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


def run_session(run_dir: Path, *, out: Out, environ: dict | None = None, ask: Ask | None = None,
                authorization: dict | None = None) -> dict:
    """``ask`` (agent-do only): a human at the terminal who may decide a scope
    request during the run (P1-AUTOPLAN-1), or retry a failed reviewer
    (WS-A15). Without it, nothing is asked and a blocked out-of-scope write
    stays blocked (it is reported).

    A multi-step run (WS-A14) that paused or was interrupted (stage
    ``run_incomplete``) resumes here from its records: approved steps are kept,
    a recorded verified candidate is verified again and only its missing
    reviews run. ``authorization``: a currently valid workspace authorization,
    used for a resume when the one that approved the run no longer holds."""
    env = os.environ if environ is None else environ
    try:
        with operation_lock("run", run_dir, operation="agent-run", run_dir=run_dir):
            if rd.derive_stage(run_dir) == "run_incomplete":
                return _resume_locked(run_dir, out=out, env=env, ask=ask, authorization=authorization)
            return _run_session_locked(run_dir, out=out, env=env, ask=ask)
    except AgentLockBusy as exc:
        raise _from(exc) from None


def _finish_run(ctx: Ctx, result: dict) -> dict:
    result["secret_scrubbed_files"] = _scrub_pi_files(ctx)
    if result.get("paused"):
        return result  # no result record: the run stays resumable
    rd.write_json_once(ctx.run_dir / rd.RESULT_FILE, result)
    return result


def resumable(run_dir: Path) -> bool:
    """A started Workspace Mode run without a result (paused or interrupted)."""
    if rd.derive_stage(run_dir) != "run_incomplete" or not (run_dir / RUN_CONTEXT_FILE).is_file():
        return False
    try:
        config, _ = load_agent_config(run_dir / rd.CONFIG_FILE)
    except AgentConfigError:
        return False
    return config.workspace is not None


def _resume_locked(run_dir: Path, *, out: Out, env, ask: Ask | None, authorization: dict | None) -> dict:
    from ai_dev_orchestrator.agent.workspace_mode import check_record

    inputs, config = _frozen(run_dir)
    if config.workspace is None or not (run_dir / RUN_CONTEXT_FILE).is_file():
        raise _refuse("not_resumable", "this run started but has no result; only a Workspace Mode run can be "
                                       "resumed (start a new session)")
    plan = inputs.plan
    approval = rd.read_json(run_dir / rd.APPROVAL_FILE)
    if approval.get("task_sha256") != inputs.task_sha256 or approval.get("agent_config_sha256") != inputs.config_sha256:
        raise _refuse("approval_mismatch", "the approval does not bind this task and config")
    authorized_by = "the authorization that approved this run"
    try:
        if approval.get("source") != "workspace_authorization":
            raise _refuse("workspace_authorization_invalid", "this run was not approved by a workspace authorization")
        _check_approval_authorization(approval, config)
    except AgentSessionRefused:
        if authorization is None or check_record(authorization, config) != "valid":
            raise
        authorized_by = f"the current {authorization.get('scope')} workspace authorization ({authorization.get('granted_at')})"
    try:
        identity = ph.harness_identity(config)
    except ph.HarnessSetupError as exc:
        raise _from(exc) from None
    if identity.to_json() != plan["harness"]:
        raise _refuse("harness_changed", "the Pi harness, node or AIDO guard changed since the plan; start a new session")
    _validate_commands(config)
    context = rd.read_json(run_dir / RUN_CONTEXT_FILE)
    manifest = rd.read_json(run_dir / rd.BASELINE_MANIFEST_FILE)
    baseline_root = run_dir / "baseline"
    if not check_copy(baseline_root, manifest, {})["consistent"]:
        raise _refuse("baseline_changed", "the run's baseline copy changed; this run cannot be resumed")
    guard_path = run_dir / "harness" / "pi_guard.js"
    if not guard_path.is_file() or guard_path.read_bytes() != ph.GUARD_SOURCE.read_bytes():
        raise _refuse("harness_changed", "the run's guard copy is missing or changed; start a new session")
    # Offline checks done; now, and only now, the environment.
    routes = resolve_routes(config, env)
    main_route = routes[config.role_endpoint_id(config.implementer)]
    n = 1 + len(list(run_dir.glob(f"{RESUME_PREFIX}*.json")))
    session_root = run_dir / "workspace"
    if session_root.exists():
        aside = run_dir / "interrupted" / f"workspace-before-resume-{n}"
        aside.parent.mkdir(parents=True, exist_ok=True)
        os.replace(session_root, aside)
    rd.write_json_once(run_dir / f"{RESUME_PREFIX}{n}.json", {
        "resumed_at": rd.iso(rd.utc_now()), "plan_sha256": inputs.plan_sha256, "authorized_by": authorized_by,
        "approved_steps": [k for k in range(1, len(config.task_steps or []) + 1)
                           if (run_dir / STEPS_DIR / f"s{k}" / STEP_RESULT_FILE).is_file()],
    })
    out(f"Resuming run {plan['run_id']} (resume {n}; authorized by {authorized_by}).")
    agent_root = Path(tempfile.mkdtemp(prefix="aido-agent-"))
    ctx = Ctx(
        run_dir=run_dir, config=config, plan=plan, identity=identity,
        base_url=main_route.base_url, api_key=main_route.api_key, agent_root=agent_root,
        session_root=session_root.resolve(), guard_path=guard_path, scrub=ph.make_scrubber(route_secrets(routes)),
        out=out, task_text=inputs.task_text, editable=list(plan["authority"]["editable_paths"]),
        create_paths=unprotected_create_paths(config), create_protected=list(context["create_protected"]),
        ask=ask, manifest=manifest, scope_decisions=[], unanswered=[],
        create_blocked_dirs=context.get("create_blocked_dirs"), routes=routes, recovery=True,
    )
    try:
        if config.task_steps:
            result = _run_steps(ctx, inputs, manifest, baseline_root)
        else:
            result = _resume_single(ctx, inputs, manifest, baseline_root, n)
    except AgentWorkspaceRefused as exc:
        raise _from(exc) from None
    finally:
        shutil.rmtree(agent_root, ignore_errors=True)
    return _finish_run(ctx, result)


def _resume_single(ctx: Ctx, inputs: FrozenInputs, manifest: dict, baseline_root: Path, n: int) -> dict:
    """WS-A15: resume an interrupted single-step Workspace Mode run. From its
    last recorded verified candidate when there is one (verified again; its
    completed reviews kept), otherwise a fresh implementation from the
    baseline. The resumed attempt's records go under resumed-<n>/."""
    from dataclasses import replace

    prefixes = [""] + [f"resumed-{i}/" for i in range(1, n)]
    cp = None
    for pre in reversed(prefixes):
        root = ctx.run_dir.joinpath(*pre.split("/")) / "candidates" if pre else ctx.run_dir / "candidates"
        found = sorted((int(f.stem[1:]), f) for f in root.glob("c*.json") if f.stem[1:].isdigit()) if root.is_dir() else []
        if found:
            cp = rd.read_json(found[-1][1])
            break
    seed, posts, written = None, {}, {}
    if cp is not None and cp.get("schema") == CHECKPOINT_SCHEMA:
        posts = _read_images(ctx.run_dir.joinpath(*cp["candidate_dir"].split("/")), cp["posts"], "the checkpointed candidate")
        written = {p: cp["posts"][p] for p in cp.get("created") or []}
        seed = {"rounds_used": cp["rounds_used"], "by_trigger": cp["by_trigger"], "session_file": cp.get("session_file"),
                "retained": _retained_reviews(ctx.run_dir, cp["review_dir"], ctx.config),
                "prior": {k: cp.get(k) or [] for k in ("rounds", "verifications", "cycles", "responses")},
                "tester": cp.get("tester")}
    _reset_session_copy(ctx, baseline_root, manifest, posts)
    rctx = replace(ctx, prefix=f"resumed-{n}/", vprefix=f"x{n}-", written_base=written)
    if seed is not None:
        ctx.out(f"Resuming from the recorded verified candidate ({len(seed['retained'])} valid review(s) kept).")
    else:
        ctx.out("No verified candidate was recorded; the implementation starts again from the baseline.")
    reuse = _recorded_tester(ctx.run_dir, prefixes) if seed is None else None
    return _rounds_result(rctx, inputs, _rounds_core(rctx, manifest, baseline_root, seed=seed, tester_reuse=reuse))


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
            scope = config_scope(obs, config)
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
        if approval.get("source") == "workspace_authorization":
            _check_approval_authorization(approval, config)
        # Offline checks done; now, and only now, the environment.
        routes = resolve_routes(config, env)
        main_route = routes[config.role_endpoint_id(config.implementer)]
        base_url, api_key = main_route.base_url, main_route.api_key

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
        scrub=ph.make_scrubber(route_secrets(routes)),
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
        create_blocked_dirs=_ws_blocked_dirs(config, obs),
        routes=routes,
        # WS-A15: in Workspace Mode the human may retry a failed reviewer.
        recovery=config.workspace is not None,
    )
    if config.workspace is not None:
        rd.write_json_once(run_dir / RUN_CONTEXT_FILE, {
            "create_protected": list(ctx.create_protected or []),
            "create_blocked_dirs": ctx.create_blocked_dirs,
        })
    try:
        result = (_run_steps if config.task_steps else _run_rounds)(ctx, inputs, manifest, baseline_root)
    except AgentWorkspaceRefused as exc:
        # e.g. the run's baseline copy changed under AIDO: fail closed; the
        # run stays run_incomplete and nothing is accepted from it.
        raise _from(exc) from None
    finally:
        shutil.rmtree(agent_root, ignore_errors=True)
    return _finish_run(ctx, result)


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
    if rel.casefold() in {p.casefold() for p in ctx.tester_protected or {}}:
        return {**entry, "grantable": False, "why": "a test written by the independent Tester, frozen for this task"}
    check = _ws_create_check(ctx.config, ctx.create_blocked_dirs)
    if check is not None and check(rel) is not None:
        return {**entry, "grantable": False, "why": "Git metadata or an excluded name (credentials, databases, environments)"}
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


def _ws_blocked_dirs(config: AgentSessionConfig, obs) -> list[str] | None:
    if config.workspace is None:
        return None
    from ai_dev_orchestrator.agent.workspace_mode import unsnapshotted_dirs

    return unsnapshotted_dirs(obs.root, obs.tracked)


def _ws_create_check(config: AgentSessionConfig, blocked_dirs: list[str] | None = None):
    """WS-1: the creation rule for Workspace Mode, or None."""
    if config.workspace is None:
        return None
    from ai_dev_orchestrator.agent.workspace_mode import create_violation

    extra = tuple(config.workspace.exclude)
    blocked = tuple(blocked_dirs or ())
    return lambda rel: create_violation(rel, extra, blocked)


def _post_images(session_root: Path, changes: ChangeSet) -> dict[str, bytes] | None:
    posts: dict[str, bytes] = {}
    for c in changes.changes:
        data = session_root.joinpath(*c.path.split("/")).read_bytes()
        if sha256_bytes(data) != c.post_sha256:
            return None
        posts[c.path] = data
    return posts


def _run_rounds(ctx: Ctx, inputs: FrozenInputs, manifest: dict, baseline_root: Path) -> dict:
    """The released single-step run: the rounds, then the result record."""
    return _rounds_result(ctx, inputs, _rounds_core(ctx, manifest, baseline_root))


@dataclass
class _Seed:
    """WS-A15: a resumed step attempt starts from a recorded verified candidate
    instead of a fresh implementer turn (it stands in for that turn's outcome)."""

    session_file: str | None
    outcome: str = "completed"


def _tester_tests_altered(posts: dict[str, bytes], digests: dict[str, str]) -> list[str]:
    """R-BETA-3: Tester tests a candidate no longer holds with their original bytes."""
    return sorted(rel for rel, digest in digests.items() if rel not in posts or sha256_bytes(posts[rel]) != digest)


def _require_tester_tests(posts: dict[str, bytes], digests: dict[str, str], what: str) -> None:
    altered = _tester_tests_altered(posts, digests)
    if altered:
        raise _refuse("tester_tests_changed", f"{what} does not hold the Tester's original test(s): {', '.join(altered)}")


def _rounds_core(ctx: Ctx, manifest: dict, baseline_root: Path, *, seed: dict | None = None,
                 tester_reuse: dict | None = None) -> dict:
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
    session_dir = ctx.run_dir / "pi-sessions" / (f"{ctx.vprefix}implementer" if ctx.vprefix else "implementer")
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
        label = f"{ctx.prefix}rounds/r{len(rounds) + 1}-implementer"
        o = run_harness(
            ctx, label=label, role="implementer", prompt=prompt, tools=impl_tools,
            continue_session=continue_session,
            system_append=pr.WORKSPACE_IMPLEMENTER_SYSTEM_APPEND if config.workspace is not None else pr.IMPLEMENTER_SYSTEM_APPEND,
            session_dir=session_dir, cwd=ctx.session_root,
        )
        entry = o.to_json()
        entry["trigger"] = trigger
        entry["label"] = label
        rounds.append(entry)
        return o

    retained_first: dict | None = None
    tester_files: dict[str, bytes] = {}
    tester_note = ""
    tester_info: dict | None = None
    if seed is not None and seed.get("tester"):
        for rel, digest in seed["tester"].items():
            data = ctx.session_root.joinpath(*rel.split("/")).read_bytes()
            if sha256_bytes(data) != digest:
                raise _refuse("tester_tests_changed", f"the Tester's test file {rel} is not what was recorded")
            tester_files[rel] = data
    elif seed is None and config.tester is not None:
        tester = _tester_phase(ctx, manifest, baseline_root, reuse=tester_reuse)
        tester_info = tester["record"]
        if tester.get("violation"):
            return {"status": "tester_scope_violation", "final": None, "fallback": None, "changes": ChangeSet(),
                    "rounds": [], "verifications": [], "cycles": [], "responses": [], "tester": tester_info,
                    "rounds_used": 0, "by_trigger": {"verification": 0, "review": 0}}
        tester_files = tester["files"]
        if tester_files:
            tester_note = pr.tester_note(sorted(tester_files), tester["observed"])
    if ctx.tester_protected:
        tester_note += pr.earlier_tester_note(sorted(ctx.tester_protected))
    # From here on every candidate of this task must hold all of them unchanged.
    own_tests = {rel: sha256_bytes(data) for rel, data in sorted(tester_files.items())}
    protected_tests = {**(ctx.tester_protected or {}), **own_tests}
    ctx.tester_protected = protected_tests
    if seed is not None:
        # A resumed attempt: the recorded verified candidate is already in the
        # session copy; it is verified again and reviewed (kept reviews of it
        # are not repeated), and a correction continues the same implementer
        # session. The budget already used is carried over.
        rounds_used = seed["rounds_used"]
        by_trigger = dict(seed["by_trigger"])
        retained_first = seed.get("retained") or None
        outcome = _Seed(session_file=seed.get("session_file"))
        prior = seed.get("prior") or {}
        rounds += prior.get("rounds") or []
        verifications += prior.get("verifications") or []
        cycles += prior.get("cycles") or []
        responses += prior.get("responses") or []
    else:
        outcome = implementer(
            pr.implementer_task_prompt(
                task_text=ctx.task_text + tester_note,
                editable=ctx.editable_files,
                command_ids=command_descriptions(config),
                verification_id=ctx.verify_id,
                editable_scope=list(config.editable_paths),
                create_paths=list(ctx.create_paths or []),
                protected=config.protected_paths,
                workspace_mode=config.workspace is not None,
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
    first_cycle = len(cycles) + 1
    while True:
        if (rounds and rounds[-1]["label"].startswith(ctx.prefix) and outcome.outcome in CONTINUABLE
                and outcome.session_file is not None):
            granted = scope_requests_after_round(ctx, rounds[-1]["label"])
            if granted:
                outcome = implementer(pr.scope_granted_prompt(granted), outcome.session_file, "scope")
                continue
        changes = detect_changes(
            ctx.session_root, baseline_root, manifest, ctx.editable_files,
            create_paths=list(ctx.create_paths or []),
            agent_written={**(ctx.written_base or {}), **own_tests, **agent_written_paths(ctx.run_dir, f"{ctx.prefix}rounds")},
            # A creation the human allowed during the run (P1-AUTOPLAN-1) on a
            # task without a create scope uses the released create defaults.
            max_created_files=(create.max_files if create else config.create_limits[0] if config.workspace is not None
                               else (20 if ctx.create_paths else 0)),
            max_created_file_bytes=(create.max_file_bytes if create else config.create_limits[1]
                                    if config.workspace is not None else (512 * 1024 if ctx.create_paths else 0)),
            protected=config.protected_paths,
            create_check=_ws_create_check(config, ctx.create_blocked_dirs),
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
        altered = _tester_tests_altered(posts, protected_tests)
        if altered:
            # WS-A16: the implementer changed or deleted a Tester test file,
            # of this step or of an earlier one (R-BETA-3).
            ctx.out(f"[tester] STOPPED: the Tester's original test(s) were changed or removed: {', '.join(altered)}")
            status = "tester_tests_modified"
            break
        if ctx.step_base_posts is not None and posts == ctx.step_base_posts:
            # WS-A14: this step changed nothing on top of the approved steps.
            status = "no_changes"
            break
        if best is not None and posts == best["posts"]:
            # The implementer answered the review without changing the
            # candidate: the reviewed candidate stands, with its response.
            status = "unchanged_after_review_correction"
            break
        label = f"{ctx.vprefix}r{len(verifications) + 1}"
        done = verify_candidate(
            ctx.run_dir, config, label,
            baseline_root=baseline_root, manifest=manifest, post_images=posts, cwd_kind="fresh_candidate_copy",
            command_id=ctx.verification_command, extra_targets=sorted(protected_tests),
        )
        record = done["record"]
        verifications.append(record)
        ctx.out(
            f"[verification {label}] AIDO ran {ctx.verify_id} in a fresh copy: "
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
                    verification_id=ctx.verify_id,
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
        cdir = f"{ctx.prefix}candidates/c{cycle}"
        for rel, data in sorted(posts.items()):
            rd.write_once(ctx.run_dir.joinpath(*cdir.split("/"), *rel.split("/")), data)
        rd.write_once(ctx.run_dir.joinpath(*f"{cdir}.diff".split("/")), changes.diff_text.encode("utf-8"))
        review_dir = f"{ctx.prefix}review" if cycle == 1 else f"{ctx.prefix}review-c{cycle}"
        if ctx.recovery:
            # WS-A15: a write-once checkpoint of this verified candidate, so an
            # interrupted or paused attempt resumes here instead of implementing again.
            rd.write_json_once(ctx.run_dir.joinpath(*f"{cdir}.json".split("/")), {
                "schema": CHECKPOINT_SCHEMA,
                "cycle": cycle,
                "candidate_dir": cdir,
                "posts": {p: sha256_bytes(b) for p, b in sorted(posts.items())},
                "created": sorted(c.path for c in changes.changes if c.kind == "create"),
                "verified_by": label,
                "verification_command": ctx.verify_id,
                "rounds_used": rounds_used,
                "by_trigger": dict(by_trigger),
                "session_file": outcome.session_file,
                "review_dir": review_dir,
                **({"tester": own_tests} if own_tests else {}),
                "diff_sha256": sha256_bytes(changes.diff_text.encode("utf-8")),
                # what led here, so a resumed attempt's record stays complete
                "rounds": rounds, "verifications": verifications, "cycles": cycles, "responses": responses,
            })
        prior = None
        if best is not None and responses:
            prior = pr.prior_review_context(
                cycle=cycle,
                previous_review_json=(ctx.run_dir / best["review"]["review_file"]).read_text(encoding="utf-8"),
                implementer_response=(ctx.run_dir / responses[-1]["file"]).read_text(encoding="utf-8"),
            )
        team = (", ".join(r.model for r in config.reviewers) if config.multi_reviewer else config.reviewer.model)
        ctx.out(f"[review c{cycle}] independent review of the verified candidate by {team}...")
        if ctx.step_base_posts is not None and ctx.final_step:
            step_changed, _ = _step_increment(ctx.step_base_posts, baseline_root, manifest, posts)
            changed, diff_text = [c.to_json() for c in changes.changes], changes.diff_text
            prior = (prior or "") + pr.final_step_review_note([c["path"] for c in step_changed])
        elif ctx.step_base_posts is not None:
            changed, diff_text = _step_increment(ctx.step_base_posts, baseline_root, manifest, posts)
            prior = (prior or "") + pr.STEP_REVIEW_NOTE
        else:
            changed, diff_text = [c.to_json() for c in changes.changes], changes.diff_text
        review = _review_cycle(
            ctx,
            retained=retained_first if cycle == first_cycle else None,
            changed=changed,
            diff_text=diff_text,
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
            "review": {k: review.get(k) for k in ("status", "model", "verdict", "findings", "blocking_findings", "review_file",
                                                  "review_sha256", *(("gate",) if "gate" in review else ()))},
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
                        reviewer_model=(review["model"] + " (merged by AIDO)") if config.multi_reviewer else config.reviewer.model,
                        review_json=(ctx.run_dir / review["review_file"]).read_text(encoding="utf-8"),
                        verification_id=ctx.verify_id,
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
    return {
        "status": status, "final": final, "fallback": fallback, "changes": changes, "rounds": rounds,
        "verifications": verifications, "cycles": cycles, "responses": responses, "by_trigger": by_trigger,
        "rounds_used": rounds_used, "session_file": getattr(outcome, "session_file", None),
        **({"tester": tester_info} if tester_info is not None else {}),
        **({"tester_files": own_tests} if own_tests else {}),
    }


def _rounds_result(ctx: Ctx, inputs: FrozenInputs, core: dict, *, verified_by: str | None = None,
                   extra: dict | None = None) -> dict:
    """Write the run's diff and candidate snapshot and build its result record."""
    config = ctx.config
    status, final, changes = core["status"], core["final"], core["changes"]
    max_rounds, on_review = config.correction.max_rounds, config.correction.on_review
    posts = final["posts"] if final is not None else {}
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
            "verified_by": verified_by or final["verified"]["record"]["label"],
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
        "implementer_rounds": core["rounds"],
        "correction_rounds_used": core["rounds_used"],
        "correction_rounds_by_trigger": core["by_trigger"],
        "correction_policy": {"max_rounds": max_rounds, "on_review": on_review},
        "correction_fallback": core["fallback"],
        "verifications": core["verifications"],
        "changes": changes.to_json(),
        "diff_file": rd.DIFF_FILE,
        "candidate": candidate,
        "review": review,
        "review_cycles": core["cycles"],
        "implementer_responses_to_review": core["responses"],
        "orchestrator_committed": False,
        "orchestrator_pushed": False,
        "orchestrator_branch_created": False,
        "real_repository_written": False,
        "wait_policy": ph.WAIT_POLICY,
        **({"scope_expansions": _scope_expansion_refs(ctx)} if ctx.scope_decisions else {}),
        **({"unanswered_scope_requests": ctx.unanswered} if ctx.unanswered else {}),
        **({"tester": core["tester"]} if core.get("tester") else {}),
        **({"tester_files": core["tester_files"]} if core.get("tester_files") else {}),
        **(extra or {}),
    }


# -- review recovery (WS-A15) ----------------------------------------------------

CHECKPOINT_SCHEMA = "aido-agent-candidate-checkpoint.v1"
MAX_REVIEW_RECOVERIES = 2  # human-chosen retries of the failed reviewers, per review, per invocation


def _failed_required(config: AgentSessionConfig, review: dict) -> list[dict] | None:
    """The required reviewers whose review of a verified candidate did not
    complete (failed, timed out, unusable output), or None when the review is
    not recoverable by running them again (it is complete, or a reviewed copy
    changed, which no repeat can fix)."""
    if config.multi_reviewer:
        if review.get("status") != "incomplete":
            return None
        failed = [r for r in review.get("reviewers") or [] if r.get("required") and r.get("status") != "valid"]
        if not failed or any(r.get("status") == "invalidated" for r in failed):
            return None
        return failed
    if review.get("status") != "unavailable":
        return None
    return [{"label": config.reviewer.model, "status": "unavailable", "index": 0}]


def _kept_reviewer_results(config: AgentSessionConfig, review: dict) -> dict:
    """Reviewer index -> result to keep when only the failed required
    reviewers are run again (valid reviews, and advisory reviewers as they are)."""
    if not config.multi_reviewer:
        return {}
    kept = {}
    for i, r in enumerate(review.get("reviewers") or []):
        if r.get("status") == "valid" or not r.get("required"):
            kept[i] = r["result"]
    return kept


def gate_passed(config: AgentSessionConfig, review: dict | None) -> bool:
    """Every required reviewer approved this exact candidate."""
    from ai_dev_orchestrator.agent import review_team as rt

    if not review or review.get("status") != "valid":
        return False
    if config.multi_reviewer:
        return review.get("gate") == rt.GATE_PASSED
    return review.get("verdict") == "approve"


def _review_cycle(ctx: Ctx, *, review_dir: str, retained: dict | None = None, **kwargs) -> dict:
    """One review of a verified candidate. When a required reviewer fails,
    times out or returns unusable output, the human may run ONLY those
    reviewers again on the same verified candidate (Workspace Mode, at most
    MAX_REVIEW_RECOVERIES times); valid reviews are kept, never repeated. A
    retry is the human's decision, never automatic: AIDO's wait ending does not
    mean the earlier request stopped on the model server."""
    review = run_review_team(ctx, review_dir=review_dir, retained=retained, **kwargs)
    tries = 0
    while ctx.recovery and ctx.ask is not None and tries < MAX_REVIEW_RECOVERIES:
        failed = _failed_required(ctx.config, review)
        if failed is None:
            break
        names = ", ".join(f"{f.get('label')} ({f.get('status')})" for f in failed)
        ctx.out(f"\nREVIEW INCOMPLETE: {names}. The verified candidate and every valid review are kept.")
        ctx.out("A retry sends this candidate again to those reviewers only. If a reviewer timed out, its earlier "
                "request may still be running on the model server.")
        answer = ix.choose(ctx.ask, ctx.out, question="What now?", choices=[
            ix.Choice("retry", "run the failed reviewer(s) again on this exact verified candidate", yes=True),
            ix.Choice("stop", "stop here (a multi-step run pauses and resumes later with agent-do --run-dir; "
                              "otherwise you decide on the candidate without a complete review)", no=True),
        ])
        if answer.key != "retry":
            break
        tries += 1
        review = run_review_team(ctx, review_dir=f"{review_dir}/recovery-{tries}",
                                 retained=_kept_reviewer_results(ctx.config, review), **kwargs)
        review["recovery_attempt"] = tries
    return review


TESTER_TESTS_DIR = "tester-tests"
TESTER_TESTS_FILE = "tester-tests.json"


def _recorded_tester(run_dir: Path, prefixes: list[str]) -> dict | None:
    """The Tester's own files recorded by an earlier attempt that stopped
    before it had a verified candidate (latest first). A resumed attempt keeps
    these original tests instead of asking the Tester for others."""
    for pre in reversed(prefixes):
        root = run_dir.joinpath(*pre.split("/")) if pre else run_dir
        if (root / TESTER_TESTS_FILE).is_file():
            created = rd.read_json(root / TESTER_TESTS_FILE)["created"]
            return {"from": pre or ".", "files": _read_images(root / TESTER_TESTS_DIR, created, "the Tester's recorded tests")}
    return None


def _tester_phase(ctx: Ctx, manifest: dict, baseline_root: Path, *, reuse: dict | None = None) -> dict:
    """WS-A16: the optional Tester writes NEW test files under the test
    prefixes before the implementation. AIDO then checks that it changed
    nothing else (the guard already refuses it; this is the AIDO-side proof),
    runs its tests on the state before implementation and records what it
    observed. Its test files join every later verification of the task, and no
    later candidate may change them. ``reuse``: the original tests of an
    interrupted attempt, put back without another model call."""
    config = ctx.config
    prefixes = config.tester_prefixes
    if reuse is not None:
        for rel, data in reuse["files"].items():
            target = ctx.session_root.joinpath(*rel.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        ctx.out(f"[tester] the original test(s) of the interrupted attempt are kept: {', '.join(sorted(reuse['files']))}")
        record = {"round": None, "reused_from": reuse["from"], "test_prefixes": prefixes,
                  "created": {p: sha256_bytes(b) for p, b in sorted(reuse["files"].items())}, "violations": []}
        return _observe_tester_tests(ctx, manifest, baseline_root, dict(reuse["files"]), record)
    label = f"{ctx.prefix}rounds/t1-tester"
    before = {rel: (ctx.step_base_posts or {}).get(rel) for rel in (ctx.step_base_posts or {})}
    o = run_harness(
        ctx, label=label, role="tester", prompt=pr.tester_prompt(task_text=ctx.task_text, prefixes=prefixes),
        tools=ph.tools_for("tester", ctx.identity), continue_session=None, system_append=pr.TESTER_SYSTEM_APPEND,
        session_dir=ctx.run_dir / "pi-sessions" / f"{ctx.vprefix}tester", cwd=ctx.session_root,
        create_paths_override=prefixes,
        # every existing file under the test directories: the Tester only CREATES
        create_protected_override=sorted(r for r in {*manifest, *(ctx.step_base_posts or {})}
                                         if any(r.startswith(p) for p in prefixes)),
    )
    entry = {**o.to_json(), "label": label, "trigger": "tester"}
    ctx.out(f"[tester] {config.tester.model}: {o.outcome}")
    created: dict[str, bytes] = {}
    violations: list[str] = []
    seen: set[str] = set()
    for path in sorted(ctx.session_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ctx.session_root).as_posix()
        seen.add(rel)
        data = path.read_bytes()
        if rel in before:
            expected = before[rel]
        elif rel in manifest:
            expected = baseline_root.joinpath(*rel.split("/")).read_bytes()
        else:
            if any(rel.startswith(p) for p in prefixes) and rel.endswith(".py"):
                created[rel] = data
            else:
                violations.append(f"created {rel} outside the test directories")
            continue
        if data != expected:
            violations.append(f"changed existing file {rel}")
    for rel in [*manifest, *before]:
        if rel not in seen:
            violations.append(f"deleted {rel}")
    record = {"round": entry, "test_prefixes": prefixes, "created": {p: sha256_bytes(b) for p, b in sorted(created.items())},
              "violations": violations[:50]}
    if violations or o.outcome not in CONTINUABLE:
        record["status"] = "scope_violation" if violations else f"tester_{o.outcome}"
        rd.write_json_once(ctx.run_dir.joinpath(*f"{ctx.prefix}tester.json".split("/")), record)
        if violations:
            ctx.out("[tester] STOPPED: the Tester changed files it may not change: " + "; ".join(violations[:5]))
            return {"violation": True, "files": {}, "record": record}
        return {"files": {}, "record": record, "observed": ""}
    return _observe_tester_tests(ctx, manifest, baseline_root, created, record)


def _observe_tester_tests(ctx: Ctx, manifest: dict, baseline_root: Path, created: dict[str, bytes], record: dict) -> dict:
    """Record the Tester's original bytes write-once, then run them on the
    state before the implementation."""
    config = ctx.config
    if created:
        root = ctx.run_dir.joinpath(*ctx.prefix.split("/")) if ctx.prefix else ctx.run_dir
        for rel, data in sorted(created.items()):
            rd.write_once(root.joinpath(TESTER_TESTS_DIR, *rel.split("/")), data)
        rd.write_json_once(root / TESTER_TESTS_FILE, {"created": record["created"]})
    observed = "the Tester created no test file"
    if created:
        label_v = f"{ctx.vprefix}t1"
        done = verify_candidate(
            ctx.run_dir, config, label_v, baseline_root=baseline_root, manifest=manifest,
            post_images={**(ctx.step_base_posts or {}), **created}, cwd_kind="fresh_copy_before_implementation",
            command_id=ctx.verification_command, extra_targets=sorted({*created, *(ctx.tester_protected or {})}),
        )
        rec = done["record"]
        observed = ("they FAILED before the implementation, as expected for new behaviour" if not rec["command_passed"]
                    else "they already PASS before the implementation")
        record["observed_before_implementation"] = {"label": label_v, "command_passed": rec["command_passed"],
                                                    "return_code": rec["return_code"]}
        ctx.out(f"[tester] {len(created)} test file(s): {', '.join(sorted(created))}; AIDO ran them before the "
                f"implementation: {'FAILED' if not rec['command_passed'] else 'PASSED'} (exit {rec['return_code']})")
    record["status"] = "ok"
    rd.write_json_once(ctx.run_dir.joinpath(*f"{ctx.prefix}tester.json".split("/")), record)
    return {"files": created, "record": record, "observed": observed}


def _step_increment(base_posts: dict, baseline_root: Path, manifest: dict, posts: dict) -> tuple[list[dict], str]:
    """WS-A14: what ONE step changed on top of the approved earlier steps
    (the reviewers' diff for that step)."""
    changed: list[dict] = []
    texts: list[str] = []

    def image(images: dict, rel: str) -> bytes | None:
        if rel in images:
            return images[rel]
        return baseline_root.joinpath(*rel.split("/")).read_bytes() if rel in manifest else None

    for rel in sorted(set(posts) | set(base_posts)):
        before, after = image(base_posts, rel), image(posts, rel)
        if before == after:
            continue
        kind = "create" if before is None else "modify"
        text, added, removed = file_diff(rel, before or b"", after or b"", kind=kind)
        if after is None:
            kind = "removed_created_file"
        texts.append(text)
        changed.append(FileChange(rel, sha256_bytes(before) if before is not None else None,
                                  sha256_bytes(after or b""), len(before or b""), len(after or b""),
                                  added, removed, kind).to_json())
    return changed, "".join(texts)


# -- multi-step execution (WS-A14) -----------------------------------------------

STEPS_DIR = "steps"
STEP_RESULT_FILE = "step-result.json"
STEP_RESULT_SCHEMA = "aido-agent-step-result.v1"
PAUSE_FILE = "paused.json"
RUN_CONTEXT_FILE = "11-run-context.json"
RESUME_PREFIX = "04-run-resumed-"


def _attempts(run_dir: Path, k: int) -> list[int]:
    root = run_dir / STEPS_DIR / f"s{k}"
    if not root.is_dir():
        return []
    return sorted(int(d.name[1:]) for d in root.iterdir() if d.is_dir() and d.name[:1] == "a" and d.name[1:].isdigit())


def _read_images(root: Path, digests: dict[str, str], what: str) -> dict[str, bytes]:
    images = {}
    for rel, digest in digests.items():
        try:
            data = root.joinpath(*rel.split("/")).read_bytes()
        except OSError:
            raise _refuse("record_missing", f"{what}: {rel} is missing") from None
        if sha256_bytes(data) != digest:
            raise _refuse("record_changed", f"{what}: {rel} no longer matches its recorded digest")
        images[rel] = data
    return images


def _latest_checkpoint(run_dir: Path, k: int, attempt: int) -> dict | None:
    """The last verified candidate recorded by an earlier attempt of step k."""
    root = run_dir / STEPS_DIR / f"s{k}" / f"a{attempt}" / "candidates"
    if not root.is_dir():
        return None
    found = sorted((int(f.stem[1:]), f) for f in root.glob("c*.json") if f.stem[1:].isdigit())
    if not found:
        return None
    record = rd.read_json(found[-1][1])
    if record.get("schema") != CHECKPOINT_SCHEMA:
        raise _refuse("record_unsupported", f"{found[-1][1].name} is not a candidate checkpoint")
    return record


def _retained_reviews(run_dir: Path, review_dir: str, config: AgentSessionConfig) -> dict:
    """Valid reviews of a checkpointed candidate that completed before the
    attempt stopped (the latest per reviewer, recovery retries included)."""
    root = run_dir.joinpath(*review_dir.split("/"))
    dirs = [root] + sorted((d for d in root.glob("recovery-*") if d.name[9:].isdigit()), key=lambda d: int(d.name[9:]))
    kept: dict[int, dict] = {}
    for d in dirs:
        if config.multi_reviewer:
            for i in range(len(config.reviewers)):
                f = d / f"reviewer-{i + 1}" / "result.json"
                if f.is_file():
                    one = rd.read_json(f)
                    if one.get("status") == "valid" and one.get("candidate_consistent_after_review"):
                        kept[i] = one
        else:
            f = d / "result.json"
            if f.is_file():
                one = rd.read_json(f)
                if one.get("status") == "valid" and one.get("candidate_consistent_after_review"):
                    kept[0] = one
    return kept


def _reset_session_copy(ctx: Ctx, baseline_root: Path, manifest: dict, posts: dict) -> None:
    """The implementer's working copy = baseline + the approved candidate so far
    (anything a stopped or rejected attempt left there is discarded)."""
    if ctx.session_root.exists():
        remove_tree(ctx.session_root)
    materialize_candidate(ctx.session_root, baseline_root, manifest, posts)


def _run_steps(ctx: Ctx, inputs: FrozenInputs, manifest: dict, baseline_root: Path) -> dict:
    """WS-A14: execute an approved multi-step plan.

    Each step runs the released round loop (implementation, AIDO verification
    with the step's own targets, independent review by every reviewer, bounded
    correction) and advances only when every required reviewer approved that
    step's verified candidate. Approved steps are recorded write-once and never
    repeated. After the last step AIDO verifies the whole task (integration).
    A step whose review could not complete pauses the run (no result record):
    ``agent-do --run-dir`` resumes it from its recorded verified candidate."""
    from dataclasses import replace

    config = ctx.config
    steps = [st.model_dump() for st in config.task_steps]
    n = len(steps)
    approved: dict[str, bytes] = {}
    written: dict[str, str] = {}
    history: dict[str, list] = {"rounds": [], "verifications": [], "cycles": [], "responses": []}
    step_summaries: list[dict] = []
    last: dict | None = None
    by_trigger_total = {"verification": 0, "review": 0}
    rounds_total = 0
    tester_all: dict[str, str] = {}  # WS-A16: every step's Tester files join the integration verification

    def absorb(k: int, core_or_record: dict, offset: int) -> None:
        for r in core_or_record["rounds"]:
            history["rounds"].append({**r, "step": k})
        history["verifications"] += core_or_record["verifications"]
        for c in core_or_record["cycles"]:
            history["cycles"].append({**c, "cycle": offset + c["cycle"], "step": k, "step_cycle": c["cycle"]})
        for r in core_or_record["responses"]:
            history["responses"].append({**r, "after_review_cycle": offset + r["after_review_cycle"], "step": k})

    for k, st in enumerate(steps, 1):
        sdir = f"{STEPS_DIR}/s{k}"
        done_path = ctx.run_dir.joinpath(*sdir.split("/"), STEP_RESULT_FILE)
        offset = len(history["cycles"])
        if done_path.is_file():
            rec = rd.read_json(done_path)
            if rec.get("schema") != STEP_RESULT_SCHEMA or rec.get("status") != "approved":
                raise _refuse("step_not_resumable", f"step {k} ended {rec.get('status')!r}; this run cannot continue")
            approved = _read_images(ctx.run_dir.joinpath(*sdir.split("/"), "candidate"), rec["posts"],
                                    f"the approved candidate of step {k}")
            written = dict(rec["written"])
            tester_all.update(rec.get("tester_files") or {})
            _require_tester_tests(approved, tester_all, f"the approved candidate of step {k}")
            absorb(k, rec, offset)
            rounds_total += rec["rounds_used"]
            for key in by_trigger_total:
                by_trigger_total[key] += rec["by_trigger"].get(key, 0)
            step_summaries.append({"step": k, "title": st["title"], "status": "approved", "attempt": rec["attempt"],
                                   "kept_from_earlier_invocation": True})
            last = {"record": rec, "core": None}
            ctx.out(f"[step {k}/{n}] {st['title']}: already approved (kept, not repeated)")
            continue
        earlier = _attempts(ctx.run_dir, k)
        attempt = (earlier[-1] + 1) if earlier else 1
        seed = None
        start_posts = approved
        if earlier:
            cp = _latest_checkpoint(ctx.run_dir, k, earlier[-1])
            if cp is not None:
                posts = _read_images(ctx.run_dir.joinpath(*cp["candidate_dir"].split("/")), cp["posts"],
                                     f"the checkpointed candidate of step {k}")
                seed = {
                    "rounds_used": cp["rounds_used"], "by_trigger": cp["by_trigger"],
                    "session_file": cp.get("session_file"),
                    "retained": _retained_reviews(ctx.run_dir, cp["review_dir"], config),
                    "prior": {k: cp.get(k) or [] for k in ("rounds", "verifications", "cycles", "responses")},
                    "tester": cp.get("tester"),
                }
                start_posts = posts
                written = {**written, **{p: cp["posts"][p] for p in cp.get("created") or []}}
        _reset_session_copy(ctx, baseline_root, manifest, start_posts)
        prefix = f"{sdir}/a{attempt}/"
        step_ctx = replace(
            ctx,
            task_text=pr.step_task_text(task_text=ctx.task_text, steps=steps, index=k, verification_id=st["verification"]),
            prefix=prefix, vprefix=f"s{k}-a{attempt}-", verification_command=st["verification"],
            written_base=dict(written), step_base_posts=dict(approved), final_step=(k == n),
            tester_protected=dict(tester_all),
        )
        rd.write_json_once(ctx.run_dir.joinpath(*prefix.split("/"), "attempt.json"), {
            "step": k, "attempt": attempt, "started_at": rd.iso(rd.utc_now()),
            "resumed_from_checkpoint": seed is not None,
            "kept_reviews": sorted(seed["retained"]) if seed else [],
        })
        ctx.out(f"\n[step {k}/{n}] {st['title']}" + (
            f" (attempt {attempt}: resuming from the recorded verified candidate; "
            f"{len(seed['retained'])} valid review(s) kept)" if seed else (f" (attempt {attempt})" if attempt > 1 else "")))
        reuse = _recorded_tester(ctx.run_dir, [f"{sdir}/a{a}/" for a in earlier]) if seed is None else None
        core = _rounds_core(step_ctx, manifest, baseline_root, seed=seed, tester_reuse=reuse)
        absorb(k, core, offset)
        rounds_total += core["rounds_used"]
        final = core["final"]
        review = final["review"] if final is not None else None
        if core["status"] == "verified" and gate_passed(config, review):
            posts = final["posts"]
            for rel, data in sorted(posts.items()):
                rd.write_once(ctx.run_dir.joinpath(*sdir.split("/"), "candidate", *rel.split("/")), data)
            written = {**written, **{c.path: c.post_sha256 for c in final["changes"].changes if c.kind == "create"}}
            record = {
                "schema": STEP_RESULT_SCHEMA, "run_id": ctx.plan["run_id"], "step": k, "title": st["title"],
                "attempt": attempt, "status": "approved", "finished_at": rd.iso(rd.utc_now()),
                "posts": {p: sha256_bytes(b) for p, b in sorted(posts.items())}, "written": written,
                "verified_by": final["verified"]["record"]["label"], "verification_command": st["verification"],
                "review": {key: review.get(key) for key in ("status", "model", "verdict", "gate", "findings",
                                                             "blocking_findings", "review_file", "review_sha256")},
                "final_cycle": final["cycle"], "rounds_used": core["rounds_used"], "by_trigger": core["by_trigger"],
                "rounds": core["rounds"], "verifications": core["verifications"], "cycles": core["cycles"],
                "responses": core["responses"],
                **({"tester_files": core["tester_files"]} if core.get("tester_files") else {}),
            }
            rd.write_json_once(done_path, record)
            tester_all.update(core.get("tester_files") or {})
            for key in by_trigger_total:
                by_trigger_total[key] += core["by_trigger"].get(key, 0)
            step_summaries.append({"step": k, "title": st["title"], "status": "approved", "attempt": attempt})
            approved = posts
            last = {"record": record, "core": core}
            ctx.out(f"[step {k}/{n}] APPROVED by every required reviewer; " + ("next step." if k < n else "all steps done."))
            continue
        if core["status"] == "verified" and _failed_required(config, review) is not None:
            pause = {
                "step": k, "attempt": attempt, "paused_at": rd.iso(rd.utc_now()),
                "reason": "review_incomplete",
                "failed_reviewers": [{"label": f.get("label"), "status": f.get("status")}
                                     for f in _failed_required(config, review)],
                "note": "the verified candidate and every valid review are kept; resuming runs only the missing "
                        "review(s) after AIDO verifies the candidate again",
            }
            rd.write_json_once(ctx.run_dir.joinpath(*prefix.split("/"), PAUSE_FILE), pause)
            ctx.out(f"\n[step {k}/{n}] PAUSED: the review of the verified candidate is incomplete. Nothing completed "
                    "is lost; resume with agent-do --run-dir.")
            return {"paused": True, "acceptable": False, "status": "paused_review_incomplete", "step": k,
                    "steps": step_summaries}
        reason = core["status"] if core["status"] != "verified" else (
            "changes_requested" if review and review.get("verdict") == "changes_requested" else
            f"review_{(review or {}).get('status')}_{(review or {}).get('verdict') or (review or {}).get('gate')}")
        rd.write_json_once(done_path, {
            "schema": STEP_RESULT_SCHEMA, "run_id": ctx.plan["run_id"], "step": k, "title": st["title"],
            "attempt": attempt, "status": "not_approved", "reason": reason, "finished_at": rd.iso(rd.utc_now()),
        })
        step_summaries.append({"step": k, "title": st["title"], "status": "not_approved", "reason": reason})
        ctx.out(f"\n[step {k}/{n}] NOT APPROVED ({reason}); the run stops here. Steps 1-{k - 1} were approved but are "
                "not applied on their own.")
        core_out = dict(core, status="step_not_approved", final=None, changes=core["changes"])
        core_out.update(rounds=history["rounds"], verifications=history["verifications"], cycles=history["cycles"],
                        responses=history["responses"], rounds_used=rounds_total, by_trigger=by_trigger_total,
                        tester_files={**tester_all, **(core.get("tester_files") or {})})
        return _rounds_result(ctx, inputs, core_out, extra={
            "steps": step_summaries, "stopped_at_step": k, "stop_reason": reason,
            "review": {"status": "skipped", "reason": f"step {k} was not approved ({reason}); nothing is offered "
                                                      "for acceptance"}})

    # Every step approved: AIDO verifies the whole task once (integration),
    # with every Tester's original tests.
    _require_tester_tests(approved, tester_all, "the combined candidate")
    label = f"integration-{1 + len(list((ctx.run_dir / 'verification').glob('integration-*.json')))}"
    done = verify_candidate(ctx.run_dir, config, label, baseline_root=baseline_root, manifest=manifest,
                            post_images=approved, cwd_kind="fresh_candidate_copy", extra_targets=sorted(tester_all))
    rec = done["record"]
    history["verifications"].append(rec)
    ctx.out(f"[integration] AIDO ran {config.verification.command} on the combined candidate: "
            f"{'PASSED' if rec['passed'] else 'FAILED'} (exit {rec['return_code']})")
    changes = _cumulative_changes(baseline_root, manifest, approved)
    last_rec = last["record"]
    final_cycle = len(history["cycles"]) - len(last_rec["cycles"]) + last_rec["final_cycle"]
    review = _load_step_review(ctx, last_rec)
    status = "verified" if rec["passed"] else "integration_verification_failed"
    core_out = {
        "status": status,
        "final": {"posts": approved, "changes": changes, "verified": done, "review": review,
                  "cycle": final_cycle} if rec["passed"] else None,
        "fallback": None, "changes": changes, "rounds": history["rounds"],
        "verifications": history["verifications"], "cycles": history["cycles"], "responses": history["responses"],
        "rounds_used": rounds_total, "by_trigger": by_trigger_total,
        **({"tester_files": dict(sorted(tester_all.items()))} if tester_all else {}),
    }
    return _rounds_result(ctx, inputs, core_out, verified_by=label if rec["passed"] else None,
                          extra={"steps": step_summaries, "integration_verification": label,
                                 "final_review_scope": "cumulative_task_diff"})


def _load_step_review(ctx: Ctx, step_record: dict) -> dict:
    """The final step's approving review (it reviewed exactly the final candidate)."""
    rv = dict(step_record["review"])
    data = ctx.run_dir.joinpath(*rv["review_file"].split("/")).read_bytes()
    if sha256_bytes(data) != rv["review_sha256"]:
        raise _refuse("record_changed", "the final step's review record no longer matches its digest")
    return {k: v for k, v in rv.items() if v is not None}


def _cumulative_changes(baseline_root: Path, manifest: dict, posts: dict) -> ChangeSet:
    """The whole task's candidate against the run's baseline (the diff the
    human accepts): every approved step together."""
    result = ChangeSet()
    texts = []
    for rel in sorted(posts):
        data = posts[rel]
        if rel in manifest:
            pre = baseline_root.joinpath(*rel.split("/")).read_bytes()
            if pre == data:
                continue
            text, added, removed = file_diff(rel, pre, data)
            result.changes.append(FileChange(rel, manifest[rel]["sha256"], sha256_bytes(data), manifest[rel]["size"],
                                             len(data), added, removed))
        else:
            text, added, removed = file_diff(rel, b"", data, kind="create")
            result.changes.append(FileChange(rel, None, sha256_bytes(data), 0, len(data), added, removed, "create"))
        texts.append(text)
    result.diff_text = "".join(texts)
    return result


# -- accept --------------------------------------------------------------------


def render_review(review: dict) -> list[str]:
    rv = review["body"]
    label = "INDEPENDENT REVIEW" if review["kind"] == "session_review" else f"REVIEW-ONLY SESSION {review['id']}"
    if not review.get("complete", True):
        label = "INCOMPLETE TEAM REVIEW, evidence only, not an approval"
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
        head = (f"EARLIER REVIEW (step {h['step']}, of that step's candidate; history only)" if h.get("step")
                else f"EARLIER REVIEW (cycle {h['cycle']}, of a previous version; history only)")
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
    if result.get("steps"):
        lines.append(f"  multi-step: {len(result['steps'])} step(s) run"
                     + (f"; stopped at step {result['stopped_at_step']} ({result.get('stop_reason')})"
                        if result.get("stopped_at_step") else "")
                     + (f"; integration verification {result['integration_verification']}"
                        if result.get("integration_verification") else ""))
        for st in result["steps"]:
            lines.append(f"    step {st['step']}. {st['title']}: {st['status']}" + (f" ({st['reason']})" if st.get("reason") else ""))
    for i, r in enumerate(result["implementer_rounds"], 1):
        trigger = {
            "verification": " (after failed verification)",
            "review": " (after review findings)",
            "scope": " (after your scope decision)",
        }.get(r.get("trigger"), "")
        lines.append(
            f"  round {i}{(' [step ' + str(r['step']) + ']') if r.get('step') else ''}{trigger}: {r['outcome']} — turns {r['turns']}, tool calls {sum(r['tool_executions'].values())}, "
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
            members = "; ".join(f"{r.get('label')}: {r.get('status')}" for r in review.get("reviewers") or [])
            lines.append(f"INDEPENDENT REVIEW: {review['status'].upper()}" + (f" — {members}" if members else ""))
    else:
        if review["status"] != "valid":
            lines.append(
                f"INDEPENDENT REVIEW ({review.get('model')}): {review['status'].upper()} — "
                + "; ".join(
                    [f"attempt {a['attempt']}: {a.get('classification', a['harness_outcome'])}" for a in review.get("attempts", [])]
                    or [f"{r.get('label')}: {r.get('status')}" for r in review.get("reviewers") or []]
                )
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


def _load_for_acceptance(run_dir: Path, config: AgentSessionConfig) -> tuple[Candidate, list[dict], list[str], dict, list[dict]]:
    from ai_dev_orchestrator.agent.review_team import completeness

    try:
        c = load_candidate(run_dir)
        reviews, notes = collect_reviews(c)
        history = collect_review_history(c)
    except CandidateIntegrityError as exc:
        raise _from(exc) from None
    # Workspace Mode: complete only when every REQUIRED reviewer's review of
    # this candidate exists. Controlled Mode keeps its released rule.
    done = completeness(config, c.result.get("review") or {}, reviews) if config.workspace is not None else None
    return c, reviews, notes, acceptance_subject(c, reviews, history, done), history


def missing_required_reviewers(run_dir: Path) -> list[int]:
    """Workspace Mode, a run awaiting acceptance: the indices of the required
    reviewers whose review of its exact candidate does not exist yet."""
    config = _frozen(run_dir)[1]
    done = _load_for_acceptance(run_dir, config)[3].get("review_completeness") or {"required": []}
    return [e["index"] for e in done["required"] if e["status"] != "valid"]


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
    from ai_dev_orchestrator.agent.review_team import completeness_text

    if rd.derive_stage(run_dir) != "awaiting_acceptance":
        raise _refuse("wrong_stage", "this run is no longer awaiting acceptance")
    c, reviews, notes, subject, history = _load_for_acceptance(run_dir, config)
    shown_sha = subject_sha256(subject)
    out(render_result(c.result, reviews=reviews, notes=notes + c.warnings, diff_text=c.diff_text, history=history))
    out(f"\nDecision subject SHA-256: {shown_sha}")
    done = subject.get("review_completeness")
    # R-BETA-1: incomplete team evidence is shown and bound, never counted.
    reviewed = done["complete"] if done is not None else bool(completed_reviews(reviews))
    # A review exists, but not from every required reviewer.
    partial = not reviewed and done is not None and (
        bool(completed_reviews(reviews)) or any(e["status"] == "valid" for e in done["required"] + done["advisory"])
    )
    accept_word = "accept" if reviewed else "accept-incomplete-review" if partial else "accept-without-review"
    lacking = "WITHOUT every required review" if partial else "WITHOUT an independent review"
    status_line = completeness_text(done) if done is not None else None
    if reviewed and status_line:
        out("\n" + status_line)
    if partial:
        out("\nWARNING: " + status_line)
    elif not reviewed:
        out("\nWARNING: there is NO valid independent review of this change." + (f"\n{status_line}" if status_line else ""))
    choices = [
        ix.Choice(
            accept_word,
            "apply this exact change to your repository (uncommitted; AIDO never commits or pushes)"
            + ("" if reviewed else f" {lacking} (a separate confirmation follows)"),
        )
    ]
    if not reviewed:
        choices.append(ix.Choice(
            "review",
            "first get an independent reviewer-only review of this exact candidate (nothing is applied now)"
            if done is None
            else f"run ONLY the missing required reviewer(s) on this exact candidate: {', '.join(done['missing'])} "
                 "(nothing is implemented again or applied now; valid reviews are kept)",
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
            out(f"\nDecision subject SHA-256: {shown_sha}" + (f"\n{status_line}" if status_line else ""))
            continue
        if picked.key == accept_word and not reviewed:
            # PO-AMEND-UX1: acceptance without an independent review needs a
            # separate, deliberate confirmation.
            sure = ix.yes_no(
                ask, out,
                question=(f"\nREQUIRED REVIEW MISSING: {', '.join(done['missing'])} did not review this change. Apply it anyway?"
                          if partial else
                          "\nNO INDEPENDENT REVIEW: no reviewer has checked this change. Apply it anyway?"),
                yes_word=accept_word,
                yes_label=f"yes, apply it {lacking}",
                no_label="no, go back to the decision (nothing is recorded)",
            )
            if sure.key == "cancel":
                out("Not applied. Nothing was recorded.")
                continue
            if sure.key != accept_word:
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
        c2, reviews2, _, subject2, _h = _load_for_acceptance(run_dir, config)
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
            **({"without_review_confirmed": without_review_confirmed} if without_review_confirmed and not partial else {}),
            "valid_reviews": len(completed_reviews(reviews2)),
            **({"review_completeness": done} if done is not None else {}),
            **({"incomplete_review_override": {"choice": answer, "confirmed": without_review_confirmed, "missing": done["missing"]}}
               if done is not None and without_review_confirmed and decision == "accept" else {}),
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
    drift_before = _ws_drift(run_dir, config, c) if config.workspace is not None else []
    try:
        tester_targets = sorted((rd.read_json(run_dir / rd.RESULT_FILE).get("tester_files") or {})
                                if (run_dir / rd.RESULT_FILE).is_file() else [])
        post = verify_in(run_dir, config, "post-apply", Path(config.workspace_path), cwd_kind="real_repository",
                         extra_targets=tester_targets)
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
    if config.workspace is None:
        other_rows = [r for r in status_rows if r not in expected_rows and not r.startswith("?? ")]
        post_record["repository_consistent_after_verification"] = not mismatched and not other_rows and set(status_rows) >= expected_rows
    else:
        # WS-1: the tree was not clean to begin with, so Git status alone
        # cannot say what changed. Every OTHER snapshot file must still hold
        # what it held just before the verification: a file that differed from
        # the snapshot already then is the human's own concurrent edit (kept,
        # reported); one the verification changed makes the result unverified.
        drift_after = _ws_drift(run_dir, config, c)
        caused = sorted(set(drift_after) - set(drift_before))
        post_record["workspace_files_changed_by_you_since_snapshot"] = drift_before[:200]
        post_record["workspace_files_changed_during_verification"] = caused[:200]
        other_rows = [f"(changed during verification) {rel}" for rel in caused[:20]]
        post_record["repository_consistent_after_verification"] = not mismatched and not caused
    post_record["post_images_changed_after_verification"] = mismatched
    post_record["unexpected_git_status_rows"] = other_rows
    post_record["untracked_after_verification"] = [r for r in status_rows if r.startswith("?? ")]
    # A created file Git does not list as untracked is most likely matched by
    # .gitignore: it exists with the accepted bytes, but Git will not track it.
    not_listed = sorted(r[3:] for r in created_rows - set(status_rows))
    if config.workspace is not None and config.workspace.vcs == "none":
        not_listed = []  # an ordinary folder: there is no Git status to list them
    elif created_rows:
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
    if config.workspace is not None and drift_before:
        out(f"NOTE: {len(drift_before)} other file(s) changed in your workspace since AIDO's snapshot (your own edits; "
            "left as they are): " + ", ".join(drift_before[:10]) + (" ..." if len(drift_before) > 10 else ""))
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


def _ws_drift(run_dir: Path, config: AgentSessionConfig, c: Candidate) -> list[str]:
    """WS-1: snapshot files outside the accepted change whose bytes differ from
    the snapshot now (or that are gone)."""
    changed = {ch.path for ch in c.changes}
    drift = []
    for rel, meta in rd.read_json(run_dir / rd.BASELINE_MANIFEST_FILE).items():
        if rel in changed:
            continue
        try:
            now_bytes = Path(config.workspace_path, *rel.split("/")).read_bytes()
        except OSError:
            drift.append(rel)
            continue
        if sha256_bytes(now_bytes) != meta["sha256"]:
            drift.append(rel)
    return sorted(drift)


def step_progress_lines(run_dir: Path) -> list[str]:
    """WS-A14: one line per step of a multi-step run, derived from its records."""
    try:
        config, _ = load_agent_config(run_dir / rd.CONFIG_FILE)
    except AgentConfigError:
        return []
    if not config.task_steps:
        return []
    lines = [f"steps ({len(config.task_steps)}):"]
    for k, st in enumerate(config.task_steps, 1):
        done = run_dir / STEPS_DIR / f"s{k}" / STEP_RESULT_FILE
        attempts = _attempts(run_dir, k)
        if done.is_file():
            rec = rd.read_json(done)
            state = rec.get("status") + (f" ({rec.get('reason')})" if rec.get("reason") else "")
        elif attempts and (run_dir / STEPS_DIR / f"s{k}" / f"a{attempts[-1]}" / PAUSE_FILE).is_file():
            pause = rd.read_json(run_dir / STEPS_DIR / f"s{k}" / f"a{attempts[-1]}" / PAUSE_FILE)
            state = "PAUSED: review incomplete (" + ", ".join(
                f"{f.get('label')}: {f.get('status')}" for f in pause.get("failed_reviewers") or []) + ")"
        elif attempts:
            state = "incomplete (interrupted)"
        else:
            state = "not started"
        lines.append(f"  {k}. {st.title}: {state}")
    return lines


def _workspace_run(run_dir: Path) -> bool:
    try:
        return load_agent_config(run_dir / rd.CONFIG_FILE)[0].workspace is not None
    except AgentConfigError:
        return False


def status_text(run_dir: Path) -> str:
    stage = rd.derive_stage(run_dir)
    nxt = {
        "awaiting_session_approval": f"ai-dev-orchestrator agent-approve --run-dir \"{run_dir}\"",
        "approved_ready_to_run": f"ai-dev-orchestrator agent-run --run-dir \"{run_dir}\" --transmit-approved-source --real-agent",
        "awaiting_acceptance": (
            f"ai-dev-orchestrator agent-accept --run-dir \"{run_dir}\"   (or, for a reviewer-only review first: "
            f"agent-do --run-dir \"{run_dir}\"{'' if _workspace_run(run_dir) else ' --project <project>'} "
            "--transmit-approved-source --real-agent)"
        ),
        "approval_expired": "start a new session (agent-start); the approval expired before the run started",
        "apply_interrupted": "the apply was interrupted; inspect 'git status' / 'git diff' in the repository yourself",
        "apply_partial": "some files were written; inspect 'git status' / 'git diff' in the repository yourself",
        "accepted_applied_verification_failed": "the change is applied but NOT verified; inspect it yourself",
        "accepted_applied_unverified": "the change is applied but NOT verified; inspect it yourself",
    }.get(stage, "(terminal; nothing further)")
    if stage == "run_incomplete":
        nxt = (f"resume: ai-dev-orchestrator agent-do --run-dir \"{run_dir}\" --transmit-approved-source --real-agent"
               if resumable(run_dir) else "the run was interrupted; start a new session")
    text = f"stage: {stage}\nnext:  {nxt}"
    progress = step_progress_lines(run_dir)
    if progress:
        text += "\n" + "\n".join(progress)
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
