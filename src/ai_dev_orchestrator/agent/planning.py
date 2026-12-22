"""Repository-aware task planning (P1-AUTOPLAN-1).

After one-time project onboarding (a config schema v3 *project profile*), a
human gives only the project and a natural-language request. This module:

1. checks PLANNING AUTHORITY before anything is sent: a valid, revocable
   project-level planning consent (``agent-planning-consent``), or else one
   typed per-task planning approval. Registering a project never authorizes a
   model call by itself;
2. proves the repository (clean, HEAD pinned) and copies its tracked files to a
   disposable planning copy;
3. runs the PLANNER role through the same Pi harness and guard as every other
   role, with read-only tools only (read, ls and, when available, grep/find):
   no edit/write tool and no command tool. The copy is checked afterwards;
4. parses the planner's final message strictly: one JSON object between two
   marker lines, validated by a strict schema. Rejected, never repaired. A
   completed-but-rejected reply may be followed by ONE continuation in the same
   Pi session that states AIDO's rejection reasons; a stall is terminal;
5. validates every proposed file, creation scope, verification target and
   command against the TRUSTED profile. An invalid item makes the plan invalid;
   an item outside the profile ceiling is marked and needs an explicit human
   decision. A model can never widen its own authority;
6. shows the plan to the human, who may adjust it in the terminal (remove or
   add files and targets, approve a task-scoped expansion, add clarifications,
   switch the model pairing, or ask the planner to plan again);
7. derives the task's execution scope and writes, write-once, the approved
   scope, the task text (the ORIGINAL request verbatim, then the approved plan)
   and an AIDO-derived task config (schema v3 with ``task_scope``), and starts
   an ordinary agent session from them. The released lifecycle then applies
   unchanged: one session approval, implementer, AIDO verification in a fresh
   copy, independent review, bounded correction, the final human decision.

Nothing here writes the repository, runs a project command, stages, commits or
pushes. Planning records live under ``<runs_root>/planning/<id>/``.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ai_dev_orchestrator.agent import interaction as ix
from ai_dev_orchestrator.agent import pi_harness as ph
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.config import (
    MAX_TASK_STEPS,
    SCHEMA_V3,
    AgentConfigError,
    AgentSessionConfig,
    _repo_relative,
    load_agent_config,
    target_syntax_error,
)
from ai_dev_orchestrator.agent.locks import AgentLockBusy, operation_lock
from ai_dev_orchestrator.agent.workspace import (
    AgentWorkspaceRefused,
    check_copy,
    config_scope,
    contains_protected,
    copy_inconsistency_text,
    copy_tracked_files,
    is_protected,
    observe_workspace,
    resolve_editable,
    sha256_bytes,
    under,
)

Ask = Callable[[str], str]
Out = Callable[[str], None]

PLANNING_DIR = "planning"
REQUEST_FILE = "00-request.md"
PROFILE_FILE = "01-profile.yaml"
DISCOVERY_FILE = "02-discovery.json"
AUTHORITY_FILE = "03-planning-authority.json"
STARTED_FILE = "04-planning-started.json"
ROUNDS_DIR = "rounds"
SCOPE_FILE = "10-task-scope.json"
TASK_FILE = "11-task.md"
TASK_CONFIG_FILE = "12-task-config.yaml"
SESSION_LINK_FILE = "13-session.json"
CANCELLED_FILE = "10-cancelled.json"
RUN_PLANNING_REF = "00-planning-ref.json"

CONSENT_SCHEMA = "aido-planning-consent.v1"
APPROVAL_SCHEMA = "aido-planning-approval.v1"
ROUND_SCHEMA = "aido-planning-round.v1"
SCOPE_SCHEMA = "aido-task-scope.v1"
DISCOVERY_SCHEMA = "aido-planning-discovery.v1"

MAX_REQUEST_BYTES = 32 * 1024
MAX_LISTED_FILES = 3000
MAX_PLANNING_ROUNDS = 3
# WS-A13: Workspace Mode re-plans after each answered clarification; still finite.
MAX_WORKSPACE_PLANNING_ROUNDS = 5
PER_TASK_APPROVAL_TTL = timedelta(minutes=60)
DEFAULT_CONSENT_DAYS = 90
TASK_VERIFY_ID = "task_verify"
# AG-19: only a COMPLETED reply that was rejected may be continued. Output
# exhaustion and every other outcome is terminal for the round.
RETRY_ELIGIBLE = ("completed",)
INSTRUCTION_NAMES = ("readme", "readme.md", "readme.rst", "readme.txt", "claude.md", "agents.md", "contributing.md",
                     "contributing.rst", "contributing")
MODEL_FIELDS = ("model", "context_window", "max_output_tokens", "reasoning", "thinking", "supports_reasoning_effort",
                "supports_store", "thinking_format", "endpoint")


class PlanningRefused(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def _refuse(category: str, message: str) -> PlanningRefused:
    return PlanningRefused(category, message)


# -- the planner's reply contract ---------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


def _clean(value: str) -> str:
    # Model text is shown at a terminal: no control characters (escape
    # sequences) other than newline and tab. Rejected, never stripped.
    if any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 or 0x80 <= ord(c) < 0xA0 for c in value):
        raise ValueError("must not contain control characters")
    return value


def _nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return _clean(value)


# P1-DAILY-RELIABILITY: one narrative entry (a file's or target's reason, an
# acceptance criterion, an approach step, an uncertainty, a question). 600 was
# rejecting a complete, otherwise valid plan from the first real aido-self
# session; the bound stays (with the entry-count bounds) so a plan stays
# reviewable at the terminal. Paths, targets and command ids keep their own
# strict limits and validation.
PLAN_TEXT_MAX = pr.PLAN_ENTRY_MAX_CHARS


class PlannedFile(_Strict):
    path: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=PLAN_TEXT_MAX)

    _v = field_validator("path", "reason")(lambda cls, v: _nonblank(v))


class PlannedTarget(_Strict):
    target: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=PLAN_TEXT_MAX)

    _v = field_validator("target", "reason")(lambda cls, v: _nonblank(v))


def _texts(values: list[str]) -> list[str]:
    for v in values:
        if not v.strip() or len(v) > PLAN_TEXT_MAX:
            raise ValueError(f"entries must be non-blank strings of at most {PLAN_TEXT_MAX} characters")
        _clean(v)
    return values


class PlannedStep(_Strict):
    """WS-A14: one step of a multi-step plan (Workspace Mode). Inert text:
    ``files`` guide the implementer; ``verification_targets`` must be targets of
    the plan itself (AIDO keeps only the ones the human left in the plan)."""

    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=PLAN_TEXT_MAX)
    files: list[str] = Field(default_factory=list, max_length=50)
    verification_targets: list[str] = Field(default_factory=list, max_length=20)

    _v = field_validator("title", "goal")(lambda cls, v: _nonblank(v))
    _f = field_validator("files", "verification_targets")(lambda cls, v: _texts(v))


class ModelTaskPlan(_Strict):
    """The planner's reply: inert text, never authority until AIDO validates it
    against the profile and a human approves the resulting scope."""

    objective: str = Field(min_length=1, max_length=3000)
    acceptance_criteria: list[str] = Field(min_length=1, max_length=20)
    modify: list[PlannedFile] = Field(max_length=200)
    create: list[PlannedFile] = Field(max_length=50)
    verification_targets: list[PlannedTarget] = Field(max_length=50)
    commands: list[str] = Field(max_length=20)
    approach: list[str] = Field(max_length=20)
    uncertainties: list[str] = Field(max_length=20)
    questions: list[str] = Field(max_length=10)
    # WS-A14 (Workspace Mode only): an optional ordered breakdown; absent or
    # empty means one step.
    steps: list[PlannedStep] = Field(default_factory=list, max_length=MAX_TASK_STEPS)

    _o = field_validator("objective")(lambda cls, v: _nonblank(v))
    _t = field_validator("acceptance_criteria", "approach", "uncertainties", "questions", "commands")(lambda cls, v: _texts(v))

    @model_validator(mode="after")
    def _something(self) -> "ModelTaskPlan":
        if not self.modify and not self.create:
            raise ValueError("modify and create may not both be empty")
        return self


class PlanRejected(Exception):
    def __init__(self, kind: str, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.kind = kind
        self.reasons = reasons


def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def parse_plan_reply(text: str) -> ModelTaskPlan:
    """Exactly one marker-delimited block holding one bare JSON object that the
    strict schema accepts. Text outside the markers is ignored (it is the
    model's commentary); nothing inside is trimmed, unfenced or repaired."""
    lines = text.splitlines()
    begins = [i for i, line in enumerate(lines) if line.strip() == pr.PLAN_BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == pr.PLAN_END]
    if len(begins) != 1 or len(ends) != 1 or ends[0] <= begins[0]:
        raise PlanRejected(
            "envelope",
            [f"the reply must contain exactly one {pr.PLAN_BEGIN} line followed by exactly one {pr.PLAN_END} line "
             f"(found {len(begins)} and {len(ends)})"],
        )
    body = "\n".join(lines[begins[0] + 1:ends[0]])
    try:
        value = json.loads(body, object_pairs_hook=_no_duplicate_keys)
    except ValueError as exc:
        raise PlanRejected("json", [f"the text between the markers is not one bare JSON object ({exc})"[:300]]) from None
    if not isinstance(value, dict):
        raise PlanRejected("json", ["the text between the markers is not a JSON object"])
    try:
        return ModelTaskPlan.model_validate(value)
    except ValidationError as exc:
        reasons = []
        for error in exc.errors()[:20]:
            loc = ".".join(str(x) for x in error["loc"]) or "(root)"
            reasons.append(f"{loc}: {error['msg']}")
        raise PlanRejected("schema", reasons) from None


# -- repository facts and the profile ceiling -----------------------------------


@dataclass
class RepoFacts:
    head: str
    tracked: tuple[str, ...]
    root: Path  # the planning copy (or the repository) to read bytes from
    ceiling_editable: frozenset[str]
    ceiling_create: tuple[str, ...]
    protected: tuple[str, ...]

    def is_utf8(self, rel: str) -> bool:
        try:
            self.root.joinpath(*rel.split("/")).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        return True

    def tracked_dir(self, rel_dir: str) -> bool:
        prefix = rel_dir.rstrip("/") + "/"
        return any(p.startswith(prefix) for p in self.tracked)


def _protected(rel: str, protected: tuple[str, ...]) -> bool:
    return is_protected(rel, protected) or contains_protected(rel, protected)


def _cache_name(rel: str) -> bool:
    parts = rel.rstrip("/").split("/")
    return rel.endswith(".pyc") or any(p in ("__pycache__", ".pytest_cache") for p in parts)


@dataclass
class Item:
    """One element of a task scope, as shown to the human."""

    id: str
    kind: str  # modify | create | target | command
    value: str
    reason: str
    origin: str  # planner | human | project
    status: str  # ok | needs_expansion | invalid
    note: str = ""
    expansion_approved: bool = False
    mandatory: bool = False

    def to_json(self) -> dict:
        return dict(self.__dict__)

    @property
    def effective(self) -> bool:
        return self.status == "ok" or (self.status == "needs_expansion" and self.expansion_approved)


def check_modify(rel: str, facts: RepoFacts, profile: AgentSessionConfig) -> tuple[str, str]:
    try:
        _repo_relative(rel, "modify", allow_dir=False)
    except ValueError as exc:
        return "invalid", str(exc)
    if _protected(rel, facts.protected):
        return "invalid", "protected by the project profile"
    if rel not in facts.tracked:
        return "invalid", "not an existing tracked file (a new file belongs under create)"
    if not facts.is_utf8(rel):
        return "invalid", "not a UTF-8 text file"
    if rel in facts.ceiling_editable:
        return "ok", "inside the project profile"
    allowed = profile.planning.allow_scope_expansion
    return ("needs_expansion" if allowed else "invalid"), "OUTSIDE the project profile's editable scope" + (
        "" if allowed else " (expansion is disabled for this project)")


def check_create(rel: str, facts: RepoFacts, profile: AgentSessionConfig) -> tuple[str, str]:
    try:
        _repo_relative(rel, "create", allow_dir=True)
    except ValueError as exc:
        return "invalid", str(exc)
    if _cache_name(rel):
        return "invalid", "a cache location"
    if _protected(rel, facts.protected):
        return "invalid", "protected by the project profile"
    if not rel.endswith("/") and rel in facts.tracked:
        return "invalid", "already a tracked file (it belongs under modify)"
    if any(p.lower() == rel.lower() for p in facts.tracked) and not rel.endswith("/"):
        return "invalid", "differs only in case from a tracked file"
    inside = any(under(rel, c) for c in facts.ceiling_create)
    if inside:
        return "ok", "inside the project profile's create scope"
    allowed = profile.planning.allow_scope_expansion
    return ("needs_expansion" if allowed else "invalid"), "OUTSIDE the project profile's create scope" + (
        "" if allowed else " (expansion is disabled for this project)")


def check_target(target: str, facts: RepoFacts, profile: AgentSessionConfig, planned_creates: list[str]) -> tuple[str, str]:
    vw = profile.planning.verify_with
    if vw is None:
        return "ok", f"advice only: AIDO verifies with the project command {profile.verification.command!r}"
    spec = profile.commands[vw].parameters
    err = target_syntax_error(spec, target)
    if err is not None:
        return "invalid", err
    exact_creates = {c for c in planned_creates if not c.endswith("/")}
    dir_creates = [c for c in planned_creates if c.endswith("/")]

    def exists(rel: str, *, as_dir_ok: bool) -> bool:
        if rel in facts.tracked or rel in exact_creates:
            return True
        if any(rel.startswith(d) for d in dir_creates) and rel.endswith(".py"):
            return True
        return as_dir_ok and facts.tracked_dir(rel)

    if spec.kind == "pytest_node":
        p = target.split("::")[0]
        has_names = "::" in target
        if p.endswith("/"):
            ok = not has_names and facts.tracked_dir(p)
        else:
            ok = exists(p, as_dir_ok=not has_names)
        return ("ok", "test target") if ok else ("invalid", "no such test file or directory (and not a planned new file)")
    parts = target.split(".")
    # module[.Class[.test]]: a module file followed by at most two names, or
    # exactly a package (directory) id.
    for k in range(len(parts), max(0, len(parts) - 3), -1):
        base = "/".join(parts[:k])
        if exists(base + ".py", as_dir_ok=False):
            return "ok", "test target"
        if k == len(parts) and (exists(base + "/__init__.py", as_dir_ok=False) or facts.tracked_dir(base)):
            return "ok", "test target"
    return "invalid", "no module file for this id (and not a planned new file)"


@dataclass
class Scope:
    """The editable task scope: what the human sees, edits and approves."""

    objective: str
    acceptance_criteria: list[str]
    approach: list[str]
    uncertainties: list[str]
    questions: list[str]
    items: list[Item]
    clarifications: list[str] = field(default_factory=list)
    pairing: str = "primary"
    edit_log: list[dict] = field(default_factory=list)
    plan_round: int = 1
    # WS-A14: the planner's ordered steps (dicts: title, goal, files, targets);
    # steps_disabled = the human chose one step ("steps off").
    steps: list[dict] = field(default_factory=list)
    steps_disabled: bool = False
    # WS-A13: questions the human chose NOT to answer ("skip"). They never
    # disappear: shown in the plan, confirmed again at ok, and carried to the
    # implementer and the reviewers as unresolved.
    unresolved_questions: list[str] = field(default_factory=list)

    def active_steps(self) -> list[dict]:
        return [] if self.steps_disabled or len(self.steps) < 2 else list(self.steps)

    def of(self, kind: str) -> list[Item]:
        return [i for i in self.items if i.kind == kind]

    def effective(self, kind: str) -> list[str]:
        return [i.value for i in self.items if i.kind == kind and i.effective]

    def find(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    def next_id(self, kind: str) -> str:
        letter = {"modify": "m", "create": "c", "target": "t", "command": "x"}[kind]
        n = 1 + max([int(i.id[1:]) for i in self.items if i.id[0] == letter] or [0])
        return f"{letter}{n}"

    def planned_creates(self) -> list[str]:
        """Every create entry that is not invalid, decided or still pending (a
        scope with pending items can never be finalized)."""
        return [i.value for i in self.items if i.kind == "create" and i.status != "invalid"]

    def errors(self, profile: AgentSessionConfig) -> list[str]:
        """What makes the scope unusable. Items still waiting for the human's
        expansion decision are not errors (see :meth:`pending`): a plan made
        only of them is shown for that decision and grants nothing until then."""
        out = [f"{i.id} {i.value}: {i.note}" for i in self.items if i.status == "invalid"]
        lim = profile.planning
        if len(self.of("modify")) > lim.max_modify_files:
            out.append(f"more than {lim.max_modify_files} files to modify")
        if len(self.of("create")) > lim.max_create_entries:
            out.append(f"more than {lim.max_create_entries} create entries")
        if len([t for t in self.of("target") if not t.mandatory]) > lim.max_verification_targets:
            out.append(f"more than {lim.max_verification_targets} verification targets")
        if not any(i.effective or i.status == "needs_expansion" for i in self.of("modify") + self.of("create")):
            out.append("the scope names no file to modify or create")
        if self.steps and profile.workspace is None:
            out.append("a multi-step plan (steps) needs Workspace Mode; plan the task as one step")
        if profile.workspace is not None and lim.verify_with is not None and not any(
            i.effective for i in self.of("target")
        ):
            # WS-1: without a target AIDO would verify with the project's whole
            # suite, whose state the task does not own (it may already fail).
            out.append("name at least one verification target (a test file or test id) for this task")
        return out

    def pending(self) -> list[Item]:
        return [i for i in self.items if i.status == "needs_expansion" and not i.expansion_approved]

    def to_json(self) -> dict:
        return {
            "objective": self.objective,
            "acceptance_criteria": list(self.acceptance_criteria),
            "approach": list(self.approach),
            "uncertainties": list(self.uncertainties),
            "questions": list(self.questions),
            "clarifications": list(self.clarifications),
            "items": [i.to_json() for i in self.items],
            "pairing": self.pairing,
            "edit_log": list(self.edit_log),
            "plan_round": self.plan_round,
            **({"steps": [dict(st) for st in self.steps]} if self.steps else {}),
            **({"steps_disabled": True} if self.steps_disabled else {}),
            **({"unresolved_questions": list(self.unresolved_questions)} if self.unresolved_questions else {}),
        }


def assess_plan(plan: ModelTaskPlan, facts: RepoFacts, profile: AgentSessionConfig, *, round_number: int = 1) -> Scope:
    scope = Scope(
        objective=plan.objective,
        acceptance_criteria=list(plan.acceptance_criteria),
        approach=list(plan.approach),
        uncertainties=list(plan.uncertainties),
        questions=list(plan.questions),
        items=[],
        plan_round=round_number,
    )
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: str, reason: str, origin: str, status: str, note: str, mandatory: bool = False) -> None:
        if (kind, value) in seen:
            status, note = "invalid", "listed twice"
        seen.add((kind, value))
        scope.items.append(Item(scope.next_id(kind), kind, value, reason, origin, status, note, mandatory=mandatory))

    for f in plan.modify:
        add("modify", f.path, f.reason, "planner", *check_modify(f.path, facts, profile))
    for f in plan.create:
        add("create", f.path, f.reason, "planner", *check_create(f.path, facts, profile))
    creates = scope.planned_creates()
    for t in profile.planning.mandatory_targets:
        add("target", t, "mandatory verification of this project", "project", *check_target(t, facts, profile, creates), mandatory=True)
    for t in plan.verification_targets:
        if t.target in profile.planning.mandatory_targets:
            continue
        add("target", t.target, t.reason, "planner", *check_target(t.target, facts, profile, creates))
    for cid in plan.commands:
        if cid in profile.commands:
            add("command", cid, profile.commands[cid].description, "planner", "ok", "a profile command")
        else:
            add("command", cid, "", "planner", "invalid", "not a command of this project")
    scope.steps = [
        {"title": st.title, "goal": st.goal, "files": list(st.files), "targets": list(st.verification_targets)}
        for st in plan.steps
    ]
    return scope


# -- planning authority ---------------------------------------------------------


def consent_path(profile_path: Path) -> Path:
    return profile_path.with_name(profile_path.stem + ".planning-consent.json")


def _endpoint(profile: AgentSessionConfig) -> dict:
    e = profile.provider.endpoint
    return {"scheme": e.scheme, "host": e.host, "port": e.port, "base_path": e.base_path}


def authority_subject(profile_path: Path, profile: AgentSessionConfig, raw: bytes) -> dict:
    """What a planning consent or approval authorizes: this exact profile (by
    digest), this repository, this planner model at this endpoint."""
    return {
        "profile_path": str(profile_path.resolve()),
        "profile_sha256": sha256_bytes(raw),
        "workspace_path": profile.workspace_path,
        "planner_model": profile.planner.model,
        "endpoint": _endpoint(profile),
        "transport_tls": profile.provider.endpoint.scheme == "https",
    }


def disclosure(profile: AgentSessionConfig) -> str:
    e = profile.provider.endpoint
    tls = "" if e.scheme == "https" else "  NOT TLS-ENCRYPTED"
    return (
        f"Planning sends your request to the planner model {profile.planner.model} at "
        f"{e.scheme}://{e.host}:{e.port}{e.base_path}{tls}, and lets it READ (read-only tools, in a disposable "
        f"copy) any tracked file of {profile.workspace_path}. The planner cannot change files or run commands. "
        "Nothing is implemented until you approve the resulting session."
    )


def check_consent(profile_path: Path, profile: AgentSessionConfig, raw: bytes, *, now=None) -> tuple[dict | None, str]:
    """(consent record, "valid") or (None, reason)."""
    path = consent_path(profile_path)
    if not path.is_file():
        return None, "no project planning consent"
    try:
        data = path.read_bytes()
        record = json.loads(data.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None, "the planning consent file is unreadable"
    if not isinstance(record, dict) or record.get("schema") != CONSENT_SCHEMA or record.get("decision") != "grant":
        return None, "the planning consent file is not a valid grant"
    if record.get("subject") != authority_subject(profile_path, profile, raw):
        return None, "STALE: the project profile, repository, planner model or endpoint changed since the consent was granted"
    try:
        expires = rd.parse_iso(record["expires_at"])
    except (KeyError, ValueError):
        return None, "the planning consent has no valid expiry"
    if (now or rd.utc_now()) >= expires:
        return None, f"the planning consent expired at {record['expires_at']}"
    record["_sha256"] = sha256_bytes(data)
    return record, "valid"


def _typed_consent(*, ask: Ask, out: Out, word: str, what: str, profile: AgentSessionConfig) -> dict | None:
    """Three separate yes/no confirmations (PO-AMEND-UX1): the decision itself
    (legacy word ``word``: 'grant' or 'plan'), the source transmission
    ('transmit') and, for http, the plaintext transport ('plaintext'). None
    when cancelled, interrupted or stopped: nothing is recorded then."""
    e = profile.provider.endpoint
    steps = [
        (f"\nDECISION: {what}?", word, f"yes, {what}"),
        (f"\nSOURCE TRANSMISSION: repository source will be sent to {profile.planner.model} at {e.host}.", "transmit",
         f"yes, send repository source to {profile.planner.model} at {e.host}"),
    ]
    if e.scheme != "https":
        steps.append((
            f"\nPLAINTEXT TRANSPORT: {e.host} is http, NOT TLS-ENCRYPTED; the source is sent unencrypted.",
            "plaintext", "yes, accept sending it over plaintext http",
        ))
    fields: dict = {}
    for question, yes_word, label in steps:
        answer = ix.yes_no(ask, out, question=question, yes_word=yes_word, yes_label=label)
        if answer.key != yes_word:
            out("Interrupted. Nothing was recorded." if answer.key == ix.INTERRUPTED else "Cancelled. Nothing was recorded.")
            return None
        if yes_word == word:
            fields["typed"] = word
        elif yes_word == "transmit":
            fields["transmission_confirmed"] = True
        else:
            fields["plaintext_acknowledged"] = True
    return fields


def _load_profile(profile_path: Path) -> tuple[AgentSessionConfig, bytes]:
    try:
        profile, raw = load_agent_config(profile_path)
    except AgentConfigError as exc:
        raise _refuse("config_invalid", str(exc)) from None
    if not profile.is_v3 or profile.planner is None or profile.planning is None:
        raise _refuse(
            "planning_not_configured",
            f"this project is not a planning profile (schema {SCHEMA_V3!r} with planner and planning); "
            "use agent-do --no-plan, or re-create it with agent-init --planning",
        )
    if profile.task_scope is not None:
        raise _refuse("not_a_profile", "this is an AIDO-derived task config, not a project profile")
    return profile, raw


def grant_consent(profile_path: Path, *, ask: Ask, out: Out, valid_days: int = DEFAULT_CONSENT_DAYS,
                  environ: dict | None = None) -> str:
    """Interactive, project-level, revocable planning consent. Returns
    ``granted`` or ``cancelled``."""
    from ai_dev_orchestrator.agent.session import BASE_URL_ENV, account, check_base_url

    env = os.environ if environ is None else environ
    if not 1 <= valid_days <= 365:
        raise _refuse("usage", "--valid-days must be between 1 and 365")
    profile, raw = _load_profile(profile_path)
    existing, why = check_consent(profile_path, profile, raw)
    if existing is not None:
        raise _refuse("consent_exists", f"a valid planning consent already exists ({consent_path(profile_path)}); revoke it first")
    out("PROJECT PLANNING CONSENT")
    out("  " + disclosure(profile))
    out(f"  Applies to every task of this project for {valid_days} day(s), until revoked "
        "(agent-planning-consent --revoke), or until the project profile, repository path, planner model or "
        "endpoint changes.")
    out("  Each task still shows this disclosure, and nothing is implemented without your session approval.")
    if why != "no project planning consent":
        out(f"  (previous consent: {why})")
    check_base_url(profile, env.get(BASE_URL_ENV))
    out(f"[OK] {BASE_URL_ENV} matches the endpoint (the key is not read here).")
    fields = _typed_consent(ask=ask, out=out, word="grant", what="grant this project planning consent", profile=profile)
    if fields is None:
        return "cancelled"
    profile2, raw2 = _load_profile(profile_path)
    if raw2 != raw:
        raise _refuse("subject_changed_during_prompt", "the project profile changed during the prompt; nothing was recorded")
    path = consent_path(profile_path)
    if path.exists():
        _archive(path, "superseded")
    now = rd.utc_now()
    rd.write_json_once(path, {
        "schema": CONSENT_SCHEMA,
        "decision": "grant",
        "subject": authority_subject(profile_path, profile, raw),
        "disclosure": disclosure(profile),
        "granted_at": rd.iso(now),
        "expires_at": rd.iso(now + timedelta(days=valid_days)),
        "source": "interactive",
        "observed_local_account": account(),
        **fields,
    })
    out(f"Recorded: planning consent for this project ({path}).")
    return "granted"


def _archive(path: Path, why: str) -> Path:
    target = path.with_name(f"{path.stem}.{why}-{rd.new_run_id()}.json")
    os.replace(path, target)
    return target


def revoke_consent(profile_path: Path, *, out: Out) -> bool:
    path = consent_path(profile_path)
    if not path.is_file():
        out("There is no planning consent for this project.")
        return False
    target = _archive(path, "revoked")
    out(f"Revoked. The consent record was kept as {target.name}; planning now needs a new consent or a per-task approval.")
    return True


# -- the planning session -------------------------------------------------------


def planning_root(profile: AgentSessionConfig) -> Path:
    return Path(profile.runs_root) / PLANNING_DIR


def discover(obs, profile: AgentSessionConfig, ceiling) -> dict:
    tracked = list(obs.tracked)
    instructions = [
        p for p in tracked
        if (p.count("/") == 0 and p.lower() in INSTRUCTION_NAMES)
        or p.lower() in (".github/copilot-instructions.md", "docs/contributing.md")
    ]
    tests: list[str] = []
    vw = profile.planning.verify_with
    if vw is not None:
        spec = profile.commands[vw].parameters
        if spec.kind == "pytest_node":
            prefixes = list(spec.prefixes)
        else:
            prefixes = [p.rstrip(".").replace(".", "/") + "/" for p in spec.prefixes]
        tests = [p for p in tracked if p.endswith(".py") and any(p.startswith(x) or p == x for x in prefixes)
                 and p.rsplit("/", 1)[-1].startswith("test")]
    return {
        "schema": DISCOVERY_SCHEMA,
        "head": obs.head,
        "tracked_files": len(tracked),
        "listed_files": tracked[:MAX_LISTED_FILES],
        "listing_truncated": len(tracked) > MAX_LISTED_FILES,
        "tracked_sha256": sha256_bytes("\n".join(tracked).encode("utf-8")),
        "instruction_files": instructions,
        "test_files": tests[:500],
        "ceiling_editable_files": len(ceiling.paths),
    }


def verification_text(profile: AgentSessionConfig) -> tuple[str, str]:
    vw = profile.planning.verify_with
    if vw is None:
        p = profile.commands[profile.verification.command]
        return (f"AIDO always runs the project command {profile.verification.command!r} ({' '.join([p.executable, *p.args])})",
                "verification targets are advice to the implementer only")
    p = profile.commands[vw]
    spec = p.parameters
    form = ("pytest paths or node ids such as tests/test_x.py or tests/test_x.py::test_y, under "
            if spec.kind == "pytest_node" else "dotted unittest ids such as tests.test_x or tests.test_x.TestY, under ")
    return (f"AIDO runs {' '.join([p.executable, *p.args])} followed by the mandatory and the planned targets, "
            "in a fresh copy of the candidate", form + ", ".join(spec.prefixes))


@dataclass
class PlanningSession:
    dir: Path
    profile_path: Path
    profile: AgentSessionConfig
    profile_raw: bytes
    request_text: str
    discovery: dict
    facts: RepoFacts
    manifest: dict


def _facts(profile: AgentSessionConfig, obs, ceiling, root: Path) -> RepoFacts:
    return RepoFacts(
        head=obs.head,
        tracked=tuple(obs.tracked),
        root=root,
        ceiling_editable=frozenset(ceiling.paths),
        ceiling_create=tuple(profile.create_paths),
        protected=tuple(profile.protected_paths),
    )


def start_planning(profile_path: Path, request_bytes: bytes, *, out: Out, ask: Ask | None,
                   environ: dict | None = None, workspace_authorization: dict | None = None) -> PlanningSession | None:
    """Check authority, prove the repository, write the planning records and
    make the disposable planning copy. Returns None when the human cancels the
    per-task approval (nothing is sent then)."""
    from ai_dev_orchestrator.agent.session import BASE_URL_ENV, _validate_commands, account, check_base_url

    env = os.environ if environ is None else environ
    profile, raw = _load_profile(profile_path)
    try:
        request = request_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise _refuse("request_unreadable", "the request is not UTF-8 text") from None
    if not request.strip() or len(request_bytes) > MAX_REQUEST_BYTES:
        raise _refuse("request_invalid", f"the request must be non-empty and at most {MAX_REQUEST_BYTES} bytes")
    from ai_dev_orchestrator.agent.session import AgentSessionRefused

    try:
        with operation_lock("workspace", profile.workspace_path, operation="agent-plan"):
            obs = observe_workspace(profile)
            ceiling = config_scope(obs, profile)
            ph.harness_identity(profile)
            _validate_commands(profile)
    except (AgentWorkspaceRefused, ph.HarnessSetupError, AgentLockBusy, AgentSessionRefused) as exc:
        raise _refuse(getattr(exc, "category", type(exc).__name__), str(exc)) from None
    facts = _facts(profile, obs, ceiling, Path(obs.root))
    for t in profile.planning.mandatory_targets:
        status, note = check_target(t, facts, profile, [])
        if status != "ok":
            raise _refuse("mandatory_target_missing", f"the profile's mandatory target {t!r}: {note}")

    if profile.workspace is not None:
        # WS-1: Workspace Mode is authorized only by a workspace authorization
        # (never by a project planning consent or a per-task approval).
        from ai_dev_orchestrator.agent.session import _authorization_ref
        from ai_dev_orchestrator.agent.workspace_mode import check_record

        why = check_record(workspace_authorization, profile) if workspace_authorization is not None else "none was given"
        if why != "valid":
            raise _refuse("workspace_authorization_missing", f"this workspace is not authorized ({why})")
        consent = None
        authority = {
            "schema": APPROVAL_SCHEMA,
            "kind": "workspace_authorization",
            "subject": authority_subject(profile_path, profile, raw),
            "workspace_authorization": _authorization_ref(workspace_authorization),
        }
        out(f"Planning: {profile.planner.model} reads the workspace copy (read-only) under the "
            f"{workspace_authorization.get('scope')} workspace authorization.")
    else:
        out(disclosure(profile))
        consent, why = check_consent(profile_path, profile, raw)
    if profile.workspace is not None:
        pass  # the workspace authorization above is the planning authority
    elif consent is not None:
        authority = {
            "schema": APPROVAL_SCHEMA,
            "kind": "project_consent",
            "consent_file": str(consent_path(profile_path)),
            "consent_sha256": consent["_sha256"],
            "consent_granted_at": consent["granted_at"],
            "consent_expires_at": consent["expires_at"],
            "subject": authority_subject(profile_path, profile, raw),
        }
        out(f"Authorized by the project planning consent granted {consent['granted_at']} "
            f"(expires {consent['expires_at']}; revoke with agent-planning-consent --revoke).")
    else:
        if ask is None:
            raise _refuse("planning_authority_missing", f"{why}; grant one with agent-planning-consent, or plan at a terminal")
        out(f"({why}.) This planning run needs your approval.")
        check_base_url(profile, env.get(BASE_URL_ENV))
        fields = _typed_consent(ask=ask, out=out, word="plan", what="authorize planning for this one task", profile=profile)
        if fields is None:
            return None
        authority = {
            "schema": APPROVAL_SCHEMA,
            "kind": "per_task_approval",
            "subject": authority_subject(profile_path, profile, raw),
            "approved_at": rd.iso(rd.utc_now()),
            "source": "interactive",
            "observed_local_account": account(),
            **fields,
        }
    planning_id = rd.new_run_id()
    pdir = planning_root(profile) / planning_id
    pdir.mkdir(parents=True)
    rd.write_once(pdir / REQUEST_FILE, request_bytes)
    rd.write_once(pdir / PROFILE_FILE, raw)
    disc = discover(obs, profile, ceiling)
    rd.write_json_once(pdir / DISCOVERY_FILE, disc)
    rd.write_json_once(pdir / AUTHORITY_FILE, {**authority, "planning_id": planning_id,
                                               "request_sha256": sha256_bytes(request_bytes)})
    copy_root = pdir / "workspace"
    with operation_lock("workspace", profile.workspace_path, operation="agent-plan (copy)"):
        manifest = copy_tracked_files(obs, [copy_root])
        after = observe_workspace(profile)
        if after.head != obs.head or any(manifest[p]["sha256"] != v["sha256"] for p, v in ceiling.baseline.items()):
            raise _refuse("workspace_changed_during_copy", "the repository changed while it was copied")
    rd.write_json_once(pdir / STARTED_FILE, {
        "planning_id": planning_id,
        "started_at": rd.iso(rd.utc_now()),
        "head": obs.head,
        "profile_sha256": sha256_bytes(raw),
        "request_sha256": sha256_bytes(request_bytes),
        "manifest_sha256": rd.sha256_hex(rd.canonical_json(manifest)),
    })
    return PlanningSession(pdir, profile_path, profile, raw, request, disc, _facts(profile, obs, ceiling, copy_root), manifest)


def _require_current_profile(ps: PlanningSession) -> None:
    """The profile on disk must still be, byte for byte, the one this planning
    run was authorized for."""
    try:
        current = ps.profile_path.read_bytes()
    except OSError:
        current = None
    if current != ps.profile_raw:
        raise _refuse("profile_changed_since_planning",
                      "the project profile " + ("is missing or unreadable" if current is None else "changed since planning started")
                      + "; plan again")


def _authority_still_valid(ps: PlanningSession) -> None:
    """AG-15: checked immediately before EVERY planner invocation (first round,
    replan and automatic continuation): the current profile, then the consent
    or the per-task approval."""
    _require_current_profile(ps)
    record = rd.read_json(ps.dir / AUTHORITY_FILE)
    if record.get("kind") == "workspace_authorization":
        from ai_dev_orchestrator.agent.session import AgentSessionRefused, _check_approval_authorization

        try:
            _check_approval_authorization(record, ps.profile)
        except AgentSessionRefused as exc:
            raise _refuse("planning_authority_missing", str(exc)) from None
        return
    if record.get("kind") == "project_consent":
        consent, why = check_consent(ps.profile_path, ps.profile, ps.profile_raw)
        if consent is None or consent["_sha256"] != record.get("consent_sha256"):
            raise _refuse("planning_authority_missing", f"the project planning consent is no longer valid ({why})")
    else:
        if rd.utc_now() - rd.parse_iso(record["approved_at"]) > PER_TASK_APPROVAL_TTL:
            raise _refuse("planning_authority_expired", "the per-task planning approval is older than 60 minutes; plan again")


def run_planner(ps: PlanningSession, *, out: Out, environ: dict | None = None, feedback: str | None = None,
                previous: dict | None = None) -> dict:
    """One planning round (at most two attempts). Writes ``rounds/pN.json`` and
    returns it. ``status``: valid | invalid | planner_failed. When the
    authority no longer holds before the continuation, the record of what was
    sent is still written and the refusal is raised."""
    from ai_dev_orchestrator.agent.session import (
        Ctx, _scrub_pi_files, resolve_routes, route_secrets, run_harness,
    )

    env = os.environ if environ is None else environ
    rounds_dir = ps.dir / ROUNDS_DIR
    n = 1 + len(list(rounds_dir.glob("p*.json"))) if rounds_dir.is_dir() else 1
    limit = MAX_WORKSPACE_PLANNING_ROUNDS if ps.profile.workspace is not None else MAX_PLANNING_ROUNDS
    if n > limit:
        raise _refuse("planning_rounds_exhausted", f"at most {limit} planning rounds per task")
    _authority_still_valid(ps)
    identity = ph.harness_identity(ps.profile)
    routes = resolve_routes(ps.profile, env)
    route = routes[ps.profile.role_endpoint_id(ps.profile.planner)]
    base_url, api_key = route.base_url, route.api_key
    guard_path = ps.dir / "harness" / "pi_guard.js"
    if not guard_path.exists():
        rd.write_once(guard_path, ph.GUARD_SOURCE.read_bytes())
    agent_root = Path(tempfile.mkdtemp(prefix="aido-plan-"))
    ctx = Ctx(
        run_dir=ps.dir, config=ps.profile, plan={"run_id": ps.dir.name}, identity=identity, base_url=base_url,
        api_key=api_key, agent_root=agent_root, session_root=ps.facts.root, guard_path=guard_path,
        scrub=ph.make_scrubber(route_secrets(routes)), out=out, task_text=ps.request_text, editable=[],
        routes=routes,
    )
    tools = ph.tools_for("reviewer", identity, reviewer_tools="read_only")
    prompt = build_planner_prompt(ps, feedback=feedback, previous=previous)
    attempts: list[dict] = []
    plan: ModelTaskPlan | None = None
    scope: Scope | None = None
    errors: list[str] = []
    status = "planner_failed"
    session_file = None
    refusal: PlanningRefused | None = None
    scrubbed = 0
    copy_check = {"consistent": True}
    try:
        for attempt in (1, 2):
            try:
                _authority_still_valid(ps)
            except PlanningRefused as exc:
                if attempt == 1:
                    raise  # nothing was sent in this round
                refusal = exc
                break
            label = f"{ROUNDS_DIR}/p{n}-attempt-{attempt}"
            out(f"[planning] round {n}, attempt {attempt}: planner {ps.profile.planner.model} reads the repository (read-only)...")
            outcome = run_harness(
                ctx, label=label, role="planner",
                prompt=prompt if attempt == 1 else pr.planner_retry_prompt(errors),
                tools=tools, continue_session=session_file if attempt == 2 else None,
                system_append=pr.PLANNER_SYSTEM_APPEND,
                session_dir=ps.dir / "pi-sessions" / f"planner-p{n}", cwd=ps.facts.root,
            )
            session_file = outcome.session_file
            entry = {"attempt": attempt, "label": label, "harness_outcome": outcome.outcome, "detail": outcome.detail,
                     "turns": outcome.turns, "tool_executions": outcome.tool_executions,
                     "blocked_tool_calls": outcome.blocked_tool_calls, "failed_tool_calls": outcome.failed_tool_calls,
                     "repeated_tool_calls": outcome.repeated_tool_calls, "duration_seconds": outcome.duration_seconds,
                     "usage_input_tokens": outcome.usage_input_tokens, "usage_output_tokens": outcome.usage_output_tokens,
                     "reply_sha256": sha256_bytes(outcome.final_text.encode("utf-8"))}
            errors = []
            if outcome.outcome == "completed":
                try:
                    plan = parse_plan_reply(outcome.final_text)
                except PlanRejected as exc:
                    errors = list(exc.reasons)
                    entry["classification"] = f"rejected_{exc.kind}"
                else:
                    scope = assess_plan(plan, ps.facts, ps.profile, round_number=n)
                    errors = scope.errors(ps.profile) + task_text_size_errors(ps, scope)
                    entry["classification"] = "invalid_plan" if errors else "valid_plan"
                    if errors:
                        plan, scope = None, None
            else:
                entry["classification"] = outcome.outcome
                errors = [f"the planner session ended with {outcome.outcome}: {outcome.detail}"]
            entry["errors"] = errors
            attempts.append(entry)
            copy_check = check_copy(ps.facts.root, ps.manifest, {})
            if not copy_check["consistent"]:
                break
            if plan is not None:
                status = "valid"
                break
            status = "invalid" if outcome.outcome == "completed" else "planner_failed"
            if outcome.outcome not in RETRY_ELIGIBLE or session_file is None:
                break
            out("[planning] the plan was rejected: " + "; ".join(errors[:5]) + (" ..." if len(errors) > 5 else ""))
    finally:
        shutil.rmtree(agent_root, ignore_errors=True)
        # Whatever ended the round: what Pi itself wrote keeps no credential.
        scrubbed = _scrub_pi_files(ctx, rounds_dir)
    if not copy_check["consistent"]:
        status, plan, scope = "planner_failed", None, None
        errors = ["the planning copy changed during planning: " + copy_inconsistency_text(copy_check)]
    record = {
        "schema": ROUND_SCHEMA,
        "planning_id": ps.dir.name,
        "round": n,
        "feedback": feedback,
        "status": status,
        "attempts": attempts,
        "errors": errors if status != "valid" else [],
        "plan": plan.model_dump(mode="json") if plan is not None else None,
        "assessment": scope.to_json() if scope is not None else None,
        "planning_copy_consistent": copy_check["consistent"],
        "secret_scrubbed_files": scrubbed,
        **({"continuation_refused": refusal.category} if refusal is not None else {}),
        "finished_at": rd.iso(rd.utc_now()),
    }
    rd.write_json_once(rounds_dir / f"p{n}.json", record)
    if refusal is not None:
        raise refusal
    return record


def build_planner_prompt(ps: PlanningSession, *, feedback: str | None = None, previous: dict | None = None) -> str:
    profile = ps.profile
    from ai_dev_orchestrator.agent.session import command_descriptions

    ver, form = verification_text(profile)
    lim = profile.planning
    return pr.planner_prompt(
        request_text=ps.request_text,
        head=ps.discovery["head"],
        tracked_count=ps.discovery["tracked_files"],
        listed_files=ps.discovery["listed_files"],
        listing_truncated=ps.discovery["listing_truncated"],
        instruction_files=ps.discovery["instruction_files"],
        test_files=ps.discovery["test_files"],
        ceiling_editable=(["the whole workspace (every listed file that is UTF-8 text, except protected paths)"]
                          if profile.workspace is not None else list(profile.editable_paths)),
        ceiling_create=(["anywhere in the workspace (except protected paths, .git and credential/database files)"]
                        if profile.workspace is not None else list(profile.create_paths)),
        protected=list(profile.protected_paths),
        commands=command_descriptions(profile),
        verification_text=ver,
        mandatory_targets=list(lim.mandatory_targets),
        target_form=form,
        limits=(f"at most {lim.max_modify_files} files to modify, {lim.max_create_entries} create entries, "
                f"{lim.max_verification_targets} verification targets"),
        feedback=feedback,
        previous_plan_json=json.dumps(previous, indent=1) if previous else None,
        workspace_mode=profile.workspace is not None,
    )


# -- rendering and human adjustment ----------------------------------------------

HELP = """\
Plan commands:
  ok                     continue to the session authorization (nothing runs before you approve it there)
  remove <id>            drop a file, target or command (e.g. remove m2); mandatory targets cannot be removed
  expand <id>            allow an item OUTSIDE the project profile for THIS task only
  modify <path>          add an existing file to modify
  create <path>          add a new file (or dir/) to create
  test <target>          add a verification target
  command <id>           let the implementer use one more project command
  clarify <text>         add a clarification or answer a question (passed to the implementer)
  criterion <text>       add an acceptance criterion
  pairing primary|reverse  switch which model implements and which reviews
  steps on|off           Workspace Mode: run the planner's steps one by one, or the whole task as one step
  answer <text>          answer the planner's (unresolved) questions; the planner plans again
  replan <feedback>      ask the planner to plan again with your feedback
  cancel                 stop; nothing is implemented"""


def models_for(profile: AgentSessionConfig, pairing: str) -> tuple[str, str]:
    imp, rev = profile.implementer.model, profile.reviewer.model
    return (rev, imp) if pairing == "reverse" else (imp, rev)


def _head_label(head: str) -> str:
    from ai_dev_orchestrator.agent.workspace_mode import head_label

    return head_label(head)


def render_scope(ps: PlanningSession, scope: Scope) -> str:
    profile = ps.profile
    imp, rev = models_for(profile, scope.pairing)
    lines = [
        f"TASK PLAN  {ps.dir.name}  (planner {profile.planner.model}, round {scope.plan_round}; HEAD {_head_label(ps.facts.head)})",
        "",
        "YOUR REQUEST (authoritative):",
        *("  | " + l for l in ps.request_text.splitlines()),
        "",
        "OBJECTIVE (the planner's interpretation):",
        *("  " + l for l in scope.objective.splitlines()),
        "ACCEPTANCE CRITERIA:",
        *(f"  {n}. {c}" for n, c in enumerate(scope.acceptance_criteria, 1)),
    ]

    def block(title: str, kind: str) -> None:
        items = scope.of(kind)
        lines.append(title + ("" if items else " none"))
        for i in items:
            flag = {"ok": "", "invalid": f"   INVALID: {i.note}"}.get(i.status, "")
            if i.status == "needs_expansion":
                flag = ("   EXPANSION APPROVED for this task" if i.expansion_approved
                        else f"   NEEDS YOUR DECISION: {i.note} (expand {i.id} / remove {i.id})")
            tag = " (mandatory)" if i.mandatory else (" (added by you)" if i.origin == "human" else "")
            lines.append(f"  [{i.id}] {i.value}{tag}" + (f" - {i.reason}" if i.reason else "") + flag)

    block("FILES TO MODIFY:", "modify")
    block("FILES TO CREATE:", "create")
    ver, _form = verification_text(profile)
    block("VERIFICATION TARGETS:", "target")
    lines.append("  " + ver + ".")
    argv = task_verification_argv(profile, scope)
    if argv is not None:
        lines.append("  AIDO's verification command for this task: " + " ".join(argv))
    elif profile.planning.verify_with is not None:
        vc = profile.verification.command
        lines.append(f"  No verification target: AIDO verifies with the whole project command {vc!r} "
                     f"({' '.join([profile.commands[vc].executable, *profile.commands[vc].args])}).")
    block("COMMANDS the implementer may use (besides the test command and AIDO's verification):", "command")
    for title, values in (("APPROACH (advice for the implementer):", scope.approach),
                          (("ASSUMPTIONS the planner made (typing ok ACCEPTS them; to change one: replan <feedback> "
                            "or clarify <text>):") if ps.profile.workspace is not None else "UNCERTAINTIES:",
                           scope.uncertainties),
                          ("QUESTIONS for you (answer with: " + ("answer" if ps.profile.workspace is not None else "clarify")
                           + " <text>):", scope.questions),
                          ("YOUR CLARIFICATIONS:", scope.clarifications)):
        if values:
            lines.append(title)
            lines += [f"  - {v}" for v in values]
    if scope.unresolved_questions:
        lines.append("UNRESOLVED QUESTIONS (you chose to proceed without answering; the implementer and the reviewers "
                     "are told they are unresolved -- answer them with: answer <text>):")
        lines += [f"  ! {q}" for q in scope.unresolved_questions]
    if scope.steps:
        if scope.active_steps():
            lines.append(f"STEPS ({len(scope.steps)}; each is implemented, verified with its targets and reviewed before "
                         "the next starts; at the end AIDO verifies the whole task; 'steps off' runs it as one step):")
            effective_targets = set(effective_targets_of(scope))
            for n, st in enumerate(scope.steps, 1):
                kept = [t for t in st["targets"] if t in effective_targets]
                lines.append(f"  {n}. {st['title']}")
                lines += ["       " + l for l in st["goal"].splitlines()]
                if st["files"]:
                    lines.append("       files: " + ", ".join(st["files"]))
                lines.append("       verified with: " + (", ".join(kept) if kept else "the whole task verification"))
        else:
            lines.append("STEPS: one step" + (" (you chose 'steps off'; 'steps on' restores the planner's "
                                               f"{len(scope.steps)} steps)" if scope.steps_disabled else ""))
    if profile.multi_reviewer:
        revs = "; ".join(f"{r.model} ({'required' if r.required else 'advisory'})" for r in profile.reviewers)
        lines.append(f"MODELS: implementer {imp}, independent reviewers {revs}; every required reviewer must approve; "
                     f"correction budget {profile.correction.max_rounds}" + (" per step" if scope.active_steps() else ""))
    else:
        lines.append(f"MODELS: implementer {imp}, independent reviewer {rev} (pairing {scope.pairing}); "
                     f"correction budget {profile.correction.max_rounds}" + (" per step" if scope.active_steps() else ""))
    return "\n".join(lines)


def effective_targets_of(scope: Scope) -> list[str]:
    return [t.value for t in scope.of("target") if t.effective]


def _add_item(ps: PlanningSession, scope: Scope, kind: str, value: str) -> str:
    if any(i.kind == kind and i.value == value for i in scope.items):
        return f"{value} is already in the plan"
    creates = scope.planned_creates()
    if kind == "modify":
        status, note = check_modify(value, ps.facts, ps.profile)
    elif kind == "create":
        status, note = check_create(value, ps.facts, ps.profile)
    elif kind == "target":
        status, note = check_target(value, ps.facts, ps.profile, creates)
    else:
        status, note = ("ok", "a profile command") if value in ps.profile.commands else ("invalid", "not a command of this project")
    if status == "invalid":
        return f"not added: {value}: {note}"
    item = Item(scope.next_id(kind), kind, value, "added by the human", "human", status, note)
    scope.items.append(item)
    return f"added [{item.id}] {value}" + ("  (outside the project profile: type 'expand " + item.id + "' to allow it)"
                                           if status == "needs_expansion" else "")


def apply_edit(ps: PlanningSession, scope: Scope, line: str) -> str:
    """Apply one typed plan edit to the in-memory scope. Returns a message."""
    word, _, rest = line.strip().partition(" ")
    rest = rest.strip()
    if word == "remove":
        item = scope.find(rest)
        if item is None:
            return f"no item {rest!r}"
        if item.mandatory:
            return f"{item.id} is a mandatory project verification target; it cannot be removed"
        scope.items.remove(item)
        # A target that existed only as a planned new file is no longer valid.
        creates = scope.planned_creates()
        for t in scope.of("target"):
            t.status, t.note = check_target(t.value, ps.facts, ps.profile, creates)
        return f"removed {item.id} {item.value}"
    if word == "expand":
        item = scope.find(rest)
        if item is None or item.status != "needs_expansion":
            return f"{rest!r} is not an item that needs an expansion decision"
        item.expansion_approved = True
        return f"expansion approved for this task only: {item.value}"
    if word in ("modify", "create", "test", "command"):
        if not rest or " " in rest:
            return f"usage: {word} <one path or id>"
        return _add_item(ps, scope, {"test": "target"}.get(word, word), rest)
    if word == "clarify":
        if not rest:
            return "usage: clarify <text>"
        scope.clarifications.append(rest[:600])
        return "clarification added"
    if word == "criterion":
        if not rest:
            return "usage: criterion <text>"
        scope.acceptance_criteria.append(rest[:600])
        return "acceptance criterion added"
    if word == "steps":
        if rest not in ("on", "off"):
            return "usage: steps on|off"
        if not scope.steps or (ps.profile.workspace is None):
            return "this plan has no steps"
        if len(scope.steps) < 2:
            return "the planner proposed a single step"
        scope.steps_disabled = rest == "off"
        return ("the task runs as ONE step" if scope.steps_disabled
                else f"the task runs in {len(scope.steps)} steps")
    if word == "pairing":
        if rest not in ("primary", "reverse"):
            return "usage: pairing primary|reverse"
        scope.pairing = rest
        imp, rev = models_for(ps.profile, rest)
        return f"pairing {rest}: {imp} implements, {rev} reviews"
    return "unknown command; type 'help'"


# -- deriving the task -------------------------------------------------------------


def task_verification_argv(profile: AgentSessionConfig, scope: Scope) -> list[str] | None:
    vw = profile.planning.verify_with
    if vw is None:
        return None
    targets = [t.value for t in scope.of("target") if t.mandatory] + [
        t.value for t in scope.of("target") if not t.mandatory and t.effective
    ]
    if not targets:
        return None
    p = profile.commands[vw]
    return [p.executable, *p.args, *targets]


def derive_task_config(ps: PlanningSession, scope: Scope, scope_sha: str) -> dict:
    """The task's execution config: the profile with the APPROVED scope.

    Editable files, create entries and commands can only narrow the profile,
    except items whose task-scoped expansion the human approved. Every
    parameterized command requires at least one target argument. AIDO's
    verification is the task verification command (the verify-with profile's
    fixed argv plus the mandatory and approved targets) or, without targets,
    the profile's own verification command."""
    profile = ps.profile
    data = profile.model_dump(mode="json", by_alias=True, exclude_none=True)
    modify = scope.effective("modify")
    create = scope.effective("create")
    data["editable_paths"] = modify
    if profile.workspace is not None:
        # WS-1: the plan guides the work; the whole workspace stays the
        # session's scope (the planned files are listed in the task text).
        data["editable_paths"] = []
        data.pop("create", None)
    elif create:
        base = (profile.create.model_dump(mode="json") if profile.create is not None
                else {"max_files": 20, "max_file_bytes": 512 * 1024})
        data["create"] = {**base, "paths": create}
    else:
        data.pop("create", None)
    commands = {}
    wanted = set(scope.effective("command"))
    vw = profile.planning.verify_with
    if vw is not None:
        wanted.add(vw)
    argv = task_verification_argv(profile, scope)
    for cid in sorted(wanted):
        c = profile.commands[cid].model_dump(mode="json", exclude_none=True)
        if "parameters" in c:
            c["parameters"]["min_args"] = max(1, c["parameters"].get("min_args", 0))
        commands[cid] = c
    if argv is not None:
        verify_id = TASK_VERIFY_ID if TASK_VERIFY_ID not in profile.commands else "aido_task_verify"
        p = profile.commands[vw]
        commands[verify_id] = {
            "executable": p.executable,
            "args": [*p.args, *argv[1 + len(p.args):]],
            "timeout_seconds": p.timeout_seconds,
            "max_output_bytes": p.max_output_bytes,
            "description": "AIDO's verification for this task: the planned test targets (no arguments; AIDO runs it itself after you finish)",
        }
        data["verification"] = {"command": verify_id}
    else:
        vc = profile.verification.command
        commands[vc] = profile.commands[vc].model_dump(mode="json", exclude_none=True)
        if "parameters" in commands[vc]:
            commands[vc]["parameters"]["min_args"] = max(1, commands[vc]["parameters"].get("min_args", 0))
        data["verification"] = {"command": vc}
    steps = scope.active_steps() if profile.workspace is not None else []
    if steps:
        task_steps = []
        effective = set(effective_targets_of(scope))
        mandatory = [t.value for t in scope.of("target") if t.mandatory]
        for n, st in enumerate(steps, 1):
            targets = mandatory + [t for t in st["targets"] if t in effective and t not in mandatory]
            vid = data["verification"]["command"]
            if vw is not None and [t for t in targets if t not in mandatory]:
                vid = f"aido_step{n}_verify"
                p = profile.commands[vw]
                commands[vid] = {
                    "executable": p.executable,
                    "args": [*p.args, *targets],
                    "timeout_seconds": p.timeout_seconds,
                    "max_output_bytes": p.max_output_bytes,
                    "description": f"AIDO's verification for step {n} (its planned test targets; no arguments)",
                }
            task_steps.append({"title": st["title"], "goal": st["goal"], "files": list(st["files"])[:50],
                               "verification": vid})
        data["task_steps"] = task_steps
    data["commands"] = commands
    if scope.pairing == "reverse":
        imp, rev = data["implementer"], data["reviewer"]
        for f in MODEL_FIELDS:
            if f in imp or f in rev:
                a, b = imp.pop(f, None), rev.pop(f, None)
                if b is not None:
                    imp[f] = b
                if a is not None:
                    rev[f] = a
    data["task_scope"] = {
        "planning_id": ps.dir.name,
        "profile_sha256": sha256_bytes(ps.profile_raw),
        "scope_sha256": scope_sha,
        "request_sha256": sha256_bytes(ps.request_text.encode("utf-8")),
        "planned_head": ps.facts.head,
        "pairing": scope.pairing,
        "ceiling_editable_paths": [""] if profile.workspace is not None else list(profile.editable_paths),
        "ceiling_create_paths": list(profile.create_paths),
        "protected_paths": list(profile.planning.protected_paths),
    }
    return data


def task_text_size_errors(ps: PlanningSession, scope: Scope) -> list[str]:
    """The approved plan becomes part of the session's task text, which has a
    fixed size bound; a plan that cannot fit is rejected here (so the bounded
    repair can shorten it) rather than refused after the human approved it."""
    from ai_dev_orchestrator.agent.session import MAX_TASK_BYTES

    size = len(render_task_text(ps, scope, "0" * 64).encode("utf-8"))
    if size <= MAX_TASK_BYTES:
        return []
    return [f"the plan is too long: the request plus the plan would be {size} bytes of task text "
            f"(at most {MAX_TASK_BYTES}); keep every entry concise"]


def render_task_text(ps: PlanningSession, scope: Scope, scope_sha: str) -> str:
    """The original request verbatim first (authoritative), then the approved plan."""
    request = ps.request_text.rstrip("\n")
    lines = [
        request,
        "",
        "---",
        "## AIDO task plan (approved by the human; the request above stays authoritative)",
        "",
        "Objective: " + scope.objective,
        "",
        "Acceptance criteria:",
        *(f"- {c}" for c in scope.acceptance_criteria),
    ]
    if scope.clarifications:
        lines += ["", "Human clarifications (authoritative):", *(f"- {c}" for c in scope.clarifications)]
    if scope.approach:
        lines += ["", "Planned approach (advice):", *(f"- {a}" for a in scope.approach)]
    if scope.uncertainties:
        heading = ("Assumptions the human accepted with the plan (if one turns out wrong, say so in your final "
                   "message; do not silently decide otherwise):" if ps.profile.workspace is not None
                   else "Known uncertainties:")
        lines += ["", heading, *(f"- {u}" for u in scope.uncertainties)]
    reasons = [f"- {i.value}: {i.reason}" for i in scope.items if i.kind in ("modify", "create") and i.effective]
    if reasons:
        lines += ["", "Planned files:", *reasons]
    targets = [i.value for i in scope.items if i.kind == "target" and i.effective]
    if targets:
        lines += ["", "Verification targets: " + ", ".join(targets)]
    if scope.unresolved_questions:
        lines += ["", "UNRESOLVED questions (the human chose to proceed without answering them; do not guess silently: "
                      "choose the most conservative reasonable behaviour and state your assumption in your final message):",
                  *(f"- {q}" for q in scope.unresolved_questions)]
    steps = scope.active_steps() if ps.profile.workspace is not None else []
    if steps:
        lines += ["", f"Steps ({len(steps)}; AIDO runs them one at a time, each implemented, verified and reviewed "
                      "before the next):"]
        for n, st in enumerate(steps, 1):
            lines.append(f"{n}. {st['title']}: {st['goal']}" + (f" (files: {', '.join(st['files'])})" if st["files"] else ""))
    lines += ["", f"(planning record {ps.dir.name}; approved scope sha256 {scope_sha})", ""]
    return "\n".join(lines)


def finalize(ps: PlanningSession, scope: Scope, *, out: Out) -> Path:
    """Freeze the approved scope and start the ordinary agent session from it.
    Returns the new run directory (awaiting the one session approval)."""
    from ai_dev_orchestrator.agent.session import AgentSessionRefused, start_session_text

    errors = scope.errors(ps.profile)
    if errors or scope.pending():
        raise _refuse("scope_not_ready", "; ".join(errors + [f"{i.id} needs your decision" for i in scope.pending()]))
    _require_current_profile(ps)
    with operation_lock("workspace", ps.profile.workspace_path, operation="agent-plan (finalize)"):
        obs = observe_workspace(ps.profile)
    if obs.head != ps.facts.head:
        raise _refuse("baseline_changed_since_planning", "the repository HEAD changed since planning; plan again")
    scope_json = {
        "schema": SCOPE_SCHEMA,
        "planning_id": ps.dir.name,
        "profile_sha256": sha256_bytes(ps.profile_raw),
        "request_sha256": sha256_bytes(ps.request_text.encode("utf-8")),
        "planned_head": ps.facts.head,
        "authority_sha256": sha256_bytes((ps.dir / AUTHORITY_FILE).read_bytes()),
        "plan_round_sha256": sha256_bytes((ps.dir / ROUNDS_DIR / f"p{scope.plan_round}.json").read_bytes()),
        "scope": scope.to_json(),
        "effective": {
            "modify": scope.effective("modify"),
            "create": scope.effective("create"),
            "targets": [t.value for t in scope.of("target") if t.effective],
            "commands": scope.effective("command"),
            "expansions": [i.value for i in scope.items if i.status == "needs_expansion" and i.expansion_approved],
            **({"steps": [st["title"] for st in scope.active_steps()]}
               if ps.profile.workspace is not None and scope.active_steps() else {}),
            **({"unresolved_questions": list(scope.unresolved_questions)} if scope.unresolved_questions else {}),
        },
        "finalized_at": rd.iso(rd.utc_now()),
    }
    scope_bytes = json.dumps(scope_json, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n"
    rd.write_once(ps.dir / SCOPE_FILE, scope_bytes)
    scope_sha = sha256_bytes(scope_bytes)
    config = derive_task_config(ps, scope, scope_sha)
    try:
        AgentSessionConfig.model_validate(config)
    except ValidationError as exc:
        raise _refuse("task_config_invalid", f"the derived task config is not valid: {exc}") from None
    header = (
        f"# AIDO-derived task config (P1-AUTOPLAN-1) for planning record {ps.dir.name}.\n"
        "# Written by AIDO from the project profile and the approved task scope; do not edit.\n"
    )
    config_bytes = (header + yaml.safe_dump(config, sort_keys=False, allow_unicode=True)).encode("utf-8")
    rd.write_once(ps.dir / TASK_CONFIG_FILE, config_bytes)
    task_bytes = render_task_text(ps, scope, scope_sha).encode("utf-8")
    rd.write_once(ps.dir / TASK_FILE, task_bytes)
    shutil.rmtree(ps.facts.root, ignore_errors=True)
    try:
        run = start_session_text(ps.dir / TASK_CONFIG_FILE, task_bytes)
    except AgentSessionRefused as exc:
        raise _refuse(exc.category, str(exc)) from None
    link = {"planning_id": ps.dir.name, "planning_dir": str(ps.dir), "run_dir": str(run), "scope_sha256": scope_sha,
            "task_config_sha256": sha256_bytes(config_bytes), "task_sha256": sha256_bytes(task_bytes)}
    rd.write_json_once(ps.dir / SESSION_LINK_FILE, link)
    rd.write_json_once(run / RUN_PLANNING_REF, link)
    return run


def cancel(ps: PlanningSession, reason: str) -> None:
    rd.write_json_once(ps.dir / CANCELLED_FILE, {"planning_id": ps.dir.name, "cancelled_at": rd.iso(rd.utc_now()),
                                                 "reason": reason})
    shutil.rmtree(ps.facts.root, ignore_errors=True)


def plan_task(profile_path: Path, request_bytes: bytes, *, ask: Ask, out: Out, environ: dict | None = None,
              pairing: str = "primary", workspace_authorization: dict | None = None) -> Path | None:
    """The whole interactive planning step of the daily workflow. Returns the
    session run directory (awaiting the session approval) or None when the
    human cancelled or planning produced no usable plan."""
    ps = start_planning(profile_path, request_bytes, out=out, ask=ask, environ=environ,
                        workspace_authorization=workspace_authorization)
    if ps is None:
        return None
    record = run_planner(ps, out=out, environ=environ)
    scope: Scope | None = None
    answered_rounds: set[int] = set()
    while True:
        if record["status"] == "valid" and (scope is None or scope.plan_round != record["round"]):
            kept, kept_pairing = (scope.clarifications, scope.pairing) if scope is not None else ([], pairing)
            kept_unresolved = list(scope.unresolved_questions) if scope is not None else []
            kept_steps_off = scope.steps_disabled if scope is not None else False
            scope = _scope_from_record(record)
            scope.clarifications = list(kept)
            scope.pairing = kept_pairing
            scope.unresolved_questions = kept_unresolved
            scope.steps_disabled = kept_steps_off and len(scope.steps) >= 2
        if scope is None:
            out("\nPLANNING PRODUCED NO USABLE PLAN (round {}: {}).".format(record["round"], record["status"]))
            for e in record["errors"][:15]:
                out(f"  - {e}")
            answer = _replan_or_stop(ask, out)
            if answer is None:
                cancel(ps, "no usable plan")
                out(f"Stopped. Nothing was implemented. The planning records stay in {ps.dir}.")
                return None
            record = _replan(ps, answer, record, out=out, environ=environ)
            continue
        out("\n" + render_scope(ps, scope))
        if ps.profile.workspace is not None and scope.questions and scope.plan_round not in answered_rounds:
            # WS-A13: blocking questions are answered (or explicitly skipped)
            # before anything else; the answer goes back to the planner.
            answered_rounds.add(scope.plan_round)
            step = _clarify(ps, scope, record, ask=ask, out=out, environ=environ)
            if step is None:
                return None
            if step == "skipped":
                continue
            record = step
            if record["status"] != "valid":
                out("The planner could not produce a usable plan from your answer; the previous plan stays shown "
                    "(type replan <feedback> to try again, or cancel).")
                for e in record["errors"][:10]:
                    out(f"  - {e}")
            continue
        problems = scope.errors(ps.profile) + [f"{i.id} {i.value} needs your decision (expand or remove)" for i in scope.pending()]
        if problems:
            out("\nBefore you can continue: " + "; ".join(problems))
        raw = ix.ask_line(ask, "\nNext: ok (continue to the session authorization), help (plan commands), cancel, or a plan command: ")
        if raw is None:
            cancel(ps, "interrupted")
            out(f"Interrupted. Nothing was implemented. The planning records stay in {ps.dir}.")
            return None
        head, _, tail = raw.strip().partition(" ")
        word = ix.normalize(head)
        answer = (word + (" " + tail.strip() if tail.strip() else "")) if word else ""
        if not answer:
            out("Nothing entered. Type ok, help, cancel or a plan command (help lists them).")
            continue
        if word == "ok":
            if problems:
                scope.edit_log.append({"typed": "ok", "result": "refused: decisions pending", "at": rd.iso(rd.utc_now())})
                out("Not yet: " + "; ".join(problems))
                continue
            if scope.unresolved_questions:
                # WS-A13: an unresolved question is confirmed again, by name,
                # every time the plan is approved; it never disappears silently.
                out(f"\n{len(scope.unresolved_questions)} question(s) are still UNRESOLVED:")
                out("\n".join(f"  ! {q}" for q in scope.unresolved_questions))
                confirm = ix.yes_no(ask, out, question="Approve the plan with these questions unresolved?",
                                    yes_word="proceed", yes_label="proceed; the implementer and the reviewers are told "
                                    "they are unresolved", no_label="back to the plan")
                if confirm.key != "proceed":
                    scope.edit_log.append({"typed": "ok", "result": "not confirmed: unresolved questions",
                                           "at": rd.iso(rd.utc_now())})
                    out("Not approved. Answer them with: answer <text>, or adjust the plan.")
                    continue
                scope.edit_log.append({"typed": "ok", "confirmed_unresolved_questions": list(scope.unresolved_questions),
                                       "at": rd.iso(rd.utc_now())})
            if ps.profile.workspace is not None and scope.uncertainties:
                # Property: a material point is never dropped silently. The
                # planner's assumptions are accepted explicitly, by this ok.
                out(f"Approving accepts the planner's {len(scope.uncertainties)} stated assumption(s) listed in the plan.")
                scope.edit_log.append({"typed": "ok", "accepted_assumptions": list(scope.uncertainties),
                                       "at": rd.iso(rd.utc_now())})
            scope.edit_log.append({"typed": "ok", "at": rd.iso(rd.utc_now())})
            run = finalize(ps, scope, out=out)
            out(f"\nTask scope approved for authorization. Agent session created: {run}")
            return run
        if word == "cancel":
            cancel(ps, "cancelled by the human")
            out("Cancelled. Nothing was implemented.")
            return None
        if word == "help":
            out(HELP)
            continue
        if word == "answer" and ps.profile.workspace is not None:
            text = tail.strip()
            open_questions = scope.unresolved_questions or scope.questions
            if not text or not open_questions:
                out("usage: answer <text> (answers the planner's open questions)" if open_questions
                    else "There is no open question to answer.")
                continue
            record = _answer(ps, scope, record, open_questions, text, out=out, environ=environ)
            if record["status"] != "valid":
                out("The planner could not produce a usable plan from your answer; the previous plan stays shown.")
                for e in record["errors"][:10]:
                    out(f"  - {e}")
            continue
        if word == "replan":
            scope.edit_log.append({"typed": answer[:600], "at": rd.iso(rd.utc_now())})
            record = _replan(ps, answer, {"plan": record.get("plan")}, out=out, environ=environ)
            if record["status"] != "valid":
                out("The new planning round produced no usable plan; the previous plan stays shown.")
                for e in record["errors"][:10]:
                    out(f"  - {e}")
            continue
        message = apply_edit(ps, scope, answer)
        scope.edit_log.append({"typed": answer[:600], "result": message[:300], "at": rd.iso(rd.utc_now())})
        out(message)


def _clarify(ps: PlanningSession, scope: Scope, record: dict, *, ask: Ask, out: Out, environ: dict | None):
    """NEEDS CLARIFICATION (WS-A13). Returns the new planning round record
    (the planner re-planned with the human's answer), "skipped" (the human
    skipped; the questions stay UNRESOLVED and are confirmed again at ok), or
    None (cancelled; nothing was implemented)."""
    out("\nNEEDS CLARIFICATION -- the planner asks (nothing is implemented until this is settled):")
    for i, q in enumerate(scope.questions, 1):
        out(f"  {i}. {q}")
    while True:
        raw = ix.ask_line(ask, "\nYour answer, in your own words (or 'skip': the questions stay UNRESOLVED and you confirm them by name at ok, "
                               "or 'cancel'): ")
        if raw is None or ix.normalize(raw) == "cancel":
            cancel(ps, "cancelled at clarification")
            out("Cancelled. Nothing was implemented.")
            return None
        if not raw.strip():
            out("Nothing entered. Answer the question(s), or type skip or cancel.")
            continue
        break
    stamp = rd.iso(rd.utc_now())
    if ix.normalize(raw) == "skip":
        # Not silent: the questions stay UNRESOLVED, are shown in the plan,
        # must be confirmed again by name at ok, and reach the implementer and
        # the reviewers as unresolved (WS-A13).
        for q in scope.questions:
            if q not in scope.unresolved_questions:
                scope.unresolved_questions.append(q)
        scope.edit_log.append({"typed": "skip (clarification)", "unresolved": list(scope.questions), "at": stamp})
        out("Recorded as UNRESOLVED. They stay in the plan, you confirm them again when you approve it, and the "
            "implementer and the reviewers are told they are unresolved. Answer later with: answer <text>.")
        return "skipped"
    return _answer(ps, scope, record, list(scope.questions), raw.strip(), out=out, environ=environ)


def _answer(ps: PlanningSession, scope: Scope, record: dict, questions: list[str], text: str, *, out: Out,
            environ: dict | None) -> dict:
    """The human answered the planner's questions: record the answer, resolve
    those questions, and let the planner plan again with it."""
    answer = text[:2000]
    scope.clarifications.append(("Answer to the planner's questions (" + " | ".join(questions))[:400] + "): " + answer)
    scope.edit_log.append({"typed": "clarification answer", "answer": answer, "questions": list(questions),
                           "at": rd.iso(rd.utc_now())})
    scope.unresolved_questions = [q for q in scope.unresolved_questions if q not in questions]
    out("Recorded. The planner re-plans with your answer...")
    feedback = ("The human answered your questions. Questions:\n" + "\n".join(f"- {q}" for q in questions)
                + "\nThe human's answer (authoritative):\n" + answer
                + "\nRe-check the whole plan against this answer; ask again only if something material is still unclear.")
    return run_planner(ps, out=out, environ=environ, feedback=feedback, previous=record.get("plan"))


def _replan_or_stop(ask: Ask, out: Out) -> str | None:
    """'replan [feedback]' -> that line; 'stop' or an interruption -> None.
    Anything else is asked again."""
    while True:
        raw = ix.ask_line(ask, "\nType 'replan <feedback>' (or just replan) to try again, or 'stop': ")
        if raw is None:
            return None
        head, _, tail = raw.strip().partition(" ")
        word = ix.normalize(head)
        if word == "replan":
            return "replan" + (" " + tail.strip() if tail.strip() else "")
        if word in ("stop", "cancel", "n", "no"):
            return None
        out(("Nothing entered." if not raw.strip() else f"'{raw.strip()}' is not a choice.") + " Type replan <feedback> or stop.")


def _scope_from_record(record: dict) -> Scope:
    a = record["assessment"]
    scope = Scope(
        objective=a["objective"], acceptance_criteria=list(a["acceptance_criteria"]), approach=list(a["approach"]),
        uncertainties=list(a["uncertainties"]), questions=list(a["questions"]),
        items=[Item(**i) for i in a["items"]], plan_round=record["round"],
        steps=[dict(st) for st in a.get("steps") or []],
    )
    return scope


def _replan(ps: PlanningSession, answer: str, previous: dict, *, out: Out, environ: dict | None) -> dict:
    feedback = answer[len("replan"):].strip()
    if not feedback:
        feedback = "Please plan again."
    return run_planner(ps, out=out, environ=environ, feedback=feedback, previous=previous.get("plan"))
