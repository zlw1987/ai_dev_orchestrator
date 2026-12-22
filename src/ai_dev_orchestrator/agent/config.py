"""Agent-session configuration (P1-AGENT-1).

An agent session is configured by its **own** YAML file, separate from the
frozen ``ProjectConfig``: nothing here changes any accepted project-config
field, default serialization or binding digest. The file is trusted operator
configuration. It carries no credential and no base URL string; the provider
credential and base URL come only from the environment
(``AIDO_LITELLM_API_KEY`` / ``AIDO_LITELLM_BASE_URL``), and the base URL must
match the ``provider.endpoint`` authority exactly.

ROLE, HARNESS, BACKEND and MODEL stay distinct fields:

- role: ``implementer`` / ``reviewer`` (two blocks);
- harness: ``harness`` (only ``pi``: the operator's installed Pi CLI);
- backend: ``provider`` (only ``litellm``: one OpenAI-compatible endpoint);
- model: ``implementer.model`` / ``reviewer.model``.

Fail-closed: unknown keys are rejected, every executable must be absolute,
budgets are explicit (no defaults that silently decide how long a model runs),
and implementer and reviewer must be different models.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ai_dev_orchestrator.models import ControlledReviewEndpointConfig

AGENT_CONFIG_SCHEMA = "aido-agent-session-config.v1"

_COMMAND_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_THINKING = ("off", "minimal", "low", "medium", "high", "xhigh", "max")


class AgentConfigError(Exception):
    """The agent-session config file is missing, malformed or refused."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _absolute(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"{name} must be a non-empty path")
    if not os.path.isabs(value):
        raise ValueError(f"{name} must be an absolute path (no PATH search)")
    return value


_FLAG = re.compile(r"^-{1,2}[A-Za-z0-9][A-Za-z0-9-]*(=[A-Za-z0-9_.:-]+)?$")
_DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*\.?$")


def _repo_relative(item: str, what: str, *, allow_dir: bool) -> str:
    """An exact repo-relative path with '/' separators; ``dir/`` when allowed."""
    body = item[:-1] if allow_dir and item.endswith("/") else item
    if (
        not body
        or "\\" in body
        or body.startswith("/")
        or ":" in body
        or any(part in ("", ".", "..") for part in body.split("/"))
        or any(ch in body for ch in "*?[]\x00")
        or any(part.lower() == ".git" for part in body.split("/"))
    ):
        raise ValueError(
            f"{what} entry {item!r} must be an exact repo-relative path with '/' separators "
            "(no glob, no '..', no drive, no .git)" + ("; a trailing '/' names a directory" if allow_dir else "")
        )
    return item


class CommandParameters(_Strict):
    """P1-DAILY-1 (AG-12): the arguments the AGENT may append to one profile.

    Not a policy language: one of two fixed argument kinds, a prefix list, an
    argument count and an exact allow-list of flags. The executable, the fixed
    ``args``, the working directory and the bounds stay trusted configuration.
    AIDO's own verification never uses parameters (always the fixed argv).

    - ``pytest_node``: ``path[::name[::name]]`` where ``path`` is an existing
      repo-relative ``.py`` file or directory under one of ``prefixes``
      (``dir/`` = anywhere under it, otherwise exact);
    - ``python_module``: a dotted module/test id (``tests.test_x.TestY.test_z``)
      equal to, or under, one of ``prefixes`` (``tests.`` = anywhere under it).

    Any argument starting with ``-`` must be EXACTLY one of ``allowed_flags``.
    """

    kind: Literal["pytest_node", "python_module"]
    prefixes: list[str] = Field(min_length=1, max_length=20)
    max_args: int = Field(default=5, ge=1, le=20)
    # P1-AUTOPLAN-1: the smallest number of TARGET (non-flag) arguments the
    # agent must pass. 0 (the default, as released) lets the agent run the
    # profile with no argument at all -- for a test profile, the whole suite;
    # 1 or more makes the guard (v4 and later) refuse an argument-less or flags-only run
    # (the Task-01b 600 s full-suite run). AIDO-derived task configs use 1.
    min_args: int = Field(default=0, ge=0, le=20)
    allowed_flags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("allowed_flags")
    @classmethod
    def _flags(cls, value: list[str]) -> list[str]:
        for flag in value:
            if not _FLAG.fullmatch(flag):
                raise ValueError(f"allowed_flags entry {flag!r} must be one exact flag such as -x or --tb=short")
        return value

    @model_validator(mode="after")
    def _prefixes(self) -> "CommandParameters":
        if self.min_args > self.max_args:
            raise ValueError("parameters.min_args may not exceed parameters.max_args")
        for prefix in self.prefixes:
            if self.kind == "pytest_node":
                _repo_relative(prefix, "parameters.prefixes", allow_dir=True)
            elif not _DOTTED.fullmatch(prefix):
                raise ValueError(f"parameters.prefixes entry {prefix!r} must be a dotted module prefix such as tests. or tests.test_x")
        return self


class CommandProfile(_Strict):
    """One command the agent (and AIDO's verification) may run: a fixed argv.

    There is no shell, no command string and no interpolation. Without
    ``parameters`` the agent picks a profile by id and nothing else; with
    ``parameters`` (config schema v2 only) it may append a bounded list of
    arguments of one fixed kind, validated by the guard before launch.
    """

    executable: str
    args: list[str] = Field(default_factory=list)
    timeout_seconds: int = Field(gt=0, le=3600)
    max_output_bytes: int = Field(default=262_144, gt=0, le=8 * 1024 * 1024)
    description: str = Field(min_length=1, max_length=200)
    parameters: CommandParameters | None = None

    @field_validator("executable")
    @classmethod
    def _exe(cls, value: str) -> str:
        return _absolute(value, "commands.*.executable")

    @field_validator("args")
    @classmethod
    def _args(cls, value: list[str]) -> list[str]:
        for arg in value:
            if "\x00" in arg:
                raise ValueError("commands.*.args entries may not contain NUL")
        return value


class VerificationConfig(_Strict):
    """AIDO's own frozen verification: one of the command profiles, run by AIDO."""

    command: str


class HarnessConfig(_Strict):
    kind: Literal["pi"]
    node_executable: str
    pi_cli_js: str
    tools_bin_dir: str | None = Field(
        default=None,
        description="Optional directory holding rg.exe/fd.exe; when set they are "
        "copied into the session agent dir so Pi's grep/find tools work offline.",
    )

    @field_validator("node_executable", "pi_cli_js")
    @classmethod
    def _abs(cls, value: str, info) -> str:
        return _absolute(value, f"harness.{info.field_name}")

    @field_validator("tools_bin_dir")
    @classmethod
    def _abs_opt(cls, value: str | None) -> str | None:
        return None if value is None else _absolute(value, "harness.tools_bin_dir")


class ProviderConfig(_Strict):
    kind: Literal["litellm"]
    endpoint: ControlledReviewEndpointConfig
    allow_insecure_http: bool = False


DEFAULT_ENDPOINT_ID = "default"
_ENDPOINT_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class NamedEndpointConfig(_Strict):
    """WS-A10: one more OpenAI-compatible model endpoint a Workspace Mode
    profile may route a role to (``provider`` stays the endpoint ``default``).

    The endpoint authority is the connection value too: AIDO builds the base
    URL from these structured fields (no URL string, no credential here). The
    credential is a REFERENCE: ``api_key_env`` names the environment variable
    holding the key, read only when a run starts; without one AIDO sends the
    fixed non-secret placeholder ``no_api_key`` (a keyless server), which is
    never authentication."""

    kind: Literal["openai_compatible"] = "openai_compatible"
    endpoint: ControlledReviewEndpointConfig
    api_key_env: str | None = None
    allow_insecure_http: bool = False

    @field_validator("api_key_env")
    @classmethod
    def _env(cls, value: str | None) -> str | None:
        if value is not None and not _ENV_NAME.fullmatch(value):
            raise ValueError("api_key_env must be an environment variable NAME (A-Z, 0-9, _), never a key")
        return value


class Budgets(_Strict):
    """Bounds on one harness session. All explicit; none has a default."""

    wall_clock_seconds: int = Field(gt=0, le=4 * 3600)
    idle_timeout_seconds: int = Field(gt=0, le=3600)
    max_turns: int = Field(gt=0, le=500)
    max_tool_calls: int = Field(gt=0, le=2000)
    max_command_runs: int = Field(ge=0, le=200)


class ModelRole(_Strict):
    """One model in one role. The Pi model metadata mirrors the operator's own
    working Pi setup; ``max_output_tokens`` is the per-model value Pi sends as
    ``max_completion_tokens`` (Pi requires one), chosen by the operator to match
    the model's native output limit — it is not a product-wide cap."""

    model: str
    context_window: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)
    reasoning: bool = True
    thinking: Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"] = "medium"
    supports_reasoning_effort: bool = False
    supports_store: bool = False
    # Pi's ``compat.thinkingFormat``: how the thinking level reaches the wire.
    # "openai" = Pi's default for a generic endpoint (``reasoning_effort`` when
    # supported); "qwen-chat-template" = ``chat_template_kwargs.enable_thinking``
    # (on/off only), as the PO's working Pi entry for qwen3.8-27b uses. Only
    # these two are admitted; others fail closed until they are investigated.
    thinking_format: Literal["openai", "qwen-chat-template"] = "openai"
    budgets: Budgets
    # WS-A11 (Workspace Mode only): the endpoint id this role is routed to;
    # None = ``default`` (the ``provider`` block). The role's identity is the
    # pair (endpoint, model), never the bare model name.
    endpoint: str | None = None

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        if not _MODEL_ID.fullmatch(value):
            raise ValueError("model must be an exact model id (no glob, no spaces)")
        return value


class ReviewerRole(ModelRole):
    tools: Literal["read_only", "none"] = "read_only"
    # WS-A12 (additional reviewers only): an advisory reviewer is shown but
    # never gates acceptance. Every reviewer is required unless this says so.
    required: bool = True


class CorrectionConfig(_Strict):
    """``max_rounds`` is ONE total budget of implementer correction rounds.

    ``on_review`` (config schema v2 only; P1-DAILY-1, AG-13): ``off`` = only
    AIDO's failed verification triggers a correction (DEC-AGENT-1 AG-4);
    ``auto`` = a valid ``changes_requested`` review of a verified candidate may
    also trigger one, from the SAME budget. Reviewer findings reach the
    implementer as untrusted advice; the corrected candidate is verified and
    independently reviewed again; the session still ends at a human decision."""

    max_rounds: int = Field(ge=0, le=3)
    on_review: Literal["off", "auto"] = "off"


IGNORED_NAMES = ("__pycache__", ".pytest_cache")


class CreateConfig(_Strict):
    """P1-DAILY-1 (AG-11): where the implementer may CREATE new files.

    ``paths``: ``dir/`` = any new file anywhere under that directory (new
    sub-directories included); otherwise one exact new file path. A path that
    is tracked in the repository is never created over (it can only be changed
    when it is editable). Only files the implementer itself wrote through its
    write tool become candidate additions; other new files (generated by a
    command) are reported and never applied."""

    paths: list[str] = Field(min_length=1, max_length=20)
    max_files: int = Field(default=20, ge=1, le=200)
    max_file_bytes: int = Field(default=512 * 1024, ge=1, le=4 * 1024 * 1024)

    @field_validator("paths")
    @classmethod
    def _paths(cls, value: list[str]) -> list[str]:
        seen = set()
        for item in value:
            _repo_relative(item, "create.paths", allow_dir=True)
            if any(part in IGNORED_NAMES for part in item.rstrip("/").split("/")) or item.endswith(".pyc"):
                raise ValueError(f"create.paths entry {item!r} names an ignored cache location")
            if item.lower() in seen:
                raise ValueError(f"create.paths entry {item!r} is duplicated")
            seen.add(item.lower())
        return value


SCHEMA_V1 = "aido-agent-session-config.v1"
SCHEMA_V2 = "aido-agent-session-config.v2"
SCHEMA_V3 = "aido-agent-session-config.v3"


class PlannerRole(ModelRole):
    """P1-AUTOPLAN-1: the read-only repository-aware planner.

    Same model metadata as any role. Its tools are fixed by AIDO (read, ls and,
    when available, grep/find); it never receives an edit/write tool or the
    command tool, and its output is inert text that AIDO validates against the
    project profile before a human sees it. It may be the same served model as
    the implementer: ROLE and MODEL stay distinct."""


class PlanningConfig(_Strict):
    """P1-AUTOPLAN-1: the project's planning bounds (config schema v3).

    The profile's ``editable_paths``, ``create`` and ``commands`` are the
    AUTHORITY CEILING; a task's scope is derived from a validated plan and is
    never wider without an explicit, recorded human decision. Here:

    - ``verify_with``: a command profile WITH ``parameters``; AIDO's task
      verification is that profile's fixed argv plus the validated targets
      (mandatory first). Without it, AIDO verifies every task with the
      profile's own ``verification.command`` (and planner targets are advice);
    - ``mandatory_targets``: always verified; a plan or a human edit can never
      drop them;
    - ``protected_paths``: never editable or creatable by any task, not even by
      a human scope expansion (``dir/`` or exact);
    - bounds on plan size and on scope expansions during a run."""

    verify_with: str | None = None
    mandatory_targets: list[str] = Field(default_factory=list, max_length=20)
    protected_paths: list[str] = Field(default_factory=list, max_length=50)
    max_modify_files: int = Field(default=25, ge=1, le=200)
    max_create_entries: int = Field(default=10, ge=0, le=50)
    max_verification_targets: int = Field(default=10, ge=1, le=50)
    allow_scope_expansion: bool = True
    max_run_scope_expansions: int = Field(default=3, ge=0, le=10)

    @field_validator("protected_paths")
    @classmethod
    def _protected(cls, value: list[str]) -> list[str]:
        for item in value:
            _repo_relative(item, "planning.protected_paths", allow_dir=True)
        return value


class WorkspaceModeConfig(_Strict):
    """WS-1 Workspace Mode (schema v3 planning profiles only).

    When present, the whole workspace is the authority ceiling instead of
    ``editable_paths`` / ``create``: every non-excluded file of the working
    tree (tracked AND untracked, with uncommitted changes as they are) is
    copied into AIDO's disposable copy; the implementer may change any of them
    that is UTF-8 text and create new files anywhere in it, except protected
    paths, excluded names and ``.git``. The working tree need not be clean.
    Accepted changes are applied with each file pinned to the exact bytes it
    had when the copy was taken, so pre-existing uncommitted changes are kept
    and a file you changed meanwhile is never overwritten.

    ``exclude``: extra glob patterns (repo-relative, ``/`` separators; a
    pattern ending in ``/`` names a directory) whose files are never copied,
    read by a model or changed, on top of AIDO's built-in credential, database,
    environment and cache exclusions."""

    exclude: list[str] = Field(default_factory=list, max_length=200)
    # "git": the folder is a Git working tree (top level); the snapshot comes
    # from read-only Git inspection. "none": an ordinary folder; the snapshot
    # is a filesystem walk with the same exclusions (no .gitignore applies,
    # so generated directories belong in ``exclude``). Apply is per file in
    # both cases.
    vcs: Literal["git", "none"] = "git"
    # WS-A17: "low_integrity" runs every workspace command in AIDO's copies at
    # Windows Low integrity inside a kill-on-close job. Windows refuses writes
    # to Medium or higher labelled objects (ordinary files). That is not strict
    # folder isolation: Low-writable locations elsewhere stay writable, and
    # reads and network are not confined.
    confine_commands: Literal["none", "low_integrity"] = "none"
    # WS-A18: "whole_computer_read" lets the models' read and ls tools also
    # read files OUTSIDE the workspace that the current Windows user can read
    # (credential, database and environment names and Windows / browser
    # secret stores still refused). Writes stay confined to AIDO's copy.
    access: Literal["folder", "whole_computer_read"] = "folder"
    max_files: int = Field(default=20000, ge=1, le=200000)
    max_total_bytes: int = Field(default=1024 * 1024 * 1024, ge=1, le=8 * 1024 * 1024 * 1024)
    create_max_files: int = Field(default=40, ge=1, le=200)
    create_max_file_bytes: int = Field(default=1024 * 1024, ge=1, le=4 * 1024 * 1024)

    @field_validator("exclude")
    @classmethod
    def _exclude(cls, value: list[str]) -> list[str]:
        for item in value:
            if not isinstance(item, str) or not item.strip() or len(item) > 300 or "\\" in item or item.startswith("/") \
                    or any(part == ".." for part in item.split("/")) or any(ord(c) < 32 for c in item):
                raise ValueError(f"workspace.exclude entry {item!r} must be a repo-relative glob with '/' separators")
        return value


class TaskScopeBinding(_Strict):
    """Present ONLY in an AIDO-derived task config (never typed by a human):
    which planning record and approved scope this config was derived from, and
    the profile ceiling a scope-expansion decision during the run is judged
    against. The run's config digest binds it."""

    planning_id: str = Field(min_length=1, max_length=80)
    profile_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    scope_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    planned_head: str = Field(min_length=40, max_length=64)
    pairing: Literal["primary", "reverse"] = "primary"
    ceiling_editable_paths: list[str] = Field(min_length=1, max_length=50)
    ceiling_create_paths: list[str] = Field(default_factory=list, max_length=20)
    protected_paths: list[str] = Field(default_factory=list, max_length=50)


MAX_TASK_STEPS = 8


class TaskStep(_Strict):
    """WS-A14 (Workspace Mode, AIDO-derived task config only): one step of an
    approved multi-step plan. ``verification`` names the command AIDO runs to
    verify this step's candidate (the step's targets plus the mandatory ones);
    the whole task's own ``verification`` is the integration check at the end."""

    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=2000)
    files: list[str] = Field(default_factory=list, max_length=50)
    verification: str = Field(min_length=1, max_length=64)


class AgentSessionConfig(_Strict):
    """Schema v1 is exactly the released P1 contract. Schema v2 (P1-DAILY-1)
    additionally admits ``editable_paths`` directory entries, ``create``,
    command ``parameters`` and ``correction.on_review``; a v1 file using any of
    them is refused, so a v1 config always means the released behaviour."""

    schema_: Literal[
        "aido-agent-session-config.v1", "aido-agent-session-config.v2", "aido-agent-session-config.v3"
    ] = Field(alias="schema")
    workspace_path: str
    runs_root: str
    # At least one entry, except in an AIDO-derived v3 task config whose task
    # only creates files (checked in _cross).
    editable_paths: list[str] = Field(max_length=200)
    create: CreateConfig | None = None
    commands: dict[str, CommandProfile]
    verification: VerificationConfig
    harness: HarnessConfig
    provider: ProviderConfig
    implementer: ModelRole
    reviewer: ReviewerRole
    correction: CorrectionConfig
    # Schema v3 only (P1-AUTOPLAN-1).
    planner: PlannerRole | None = None
    planning: PlanningConfig | None = None
    task_scope: TaskScopeBinding | None = None
    # WS-1 (schema v3 only): Workspace Mode; see WorkspaceModeConfig.
    workspace: WorkspaceModeConfig | None = None
    # WS-A10..A12 (Workspace Mode only): more endpoints, and more reviewers who
    # each review the same verified candidate independently.
    endpoints: dict[str, NamedEndpointConfig] | None = None
    additional_reviewers: list[ReviewerRole] = Field(default_factory=list, max_length=3)
    # WS-A16 (Workspace Mode, optional): a Tester that writes NEW test files
    # under the test prefixes before each implementation; AIDO runs them and
    # adds them to every verification. Absent = no Tester and no model call.
    tester: ModelRole | None = None
    # WS-A14 (Workspace Mode, derived task config only): an approved multi-step
    # plan, executed step by step; absent means the released single-step run.
    task_steps: list[TaskStep] | None = Field(default=None, max_length=MAX_TASK_STEPS)

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @field_validator("workspace_path", "runs_root")
    @classmethod
    def _abs(cls, value: str, info) -> str:
        return _absolute(value, info.field_name)

    @field_validator("editable_paths")
    @classmethod
    def _paths(cls, value: list[str]) -> list[str]:
        seen = set()
        for item in value:
            _repo_relative(item, "editable_paths", allow_dir=True)
            if item.lower() in seen:
                raise ValueError(f"editable_paths entry {item!r} is duplicated")
            seen.add(item.lower())
        return value

    @property
    def is_v2(self) -> bool:
        """Schema v2 features are available (v2, and v3 which extends it)."""
        return self.schema_ in (SCHEMA_V2, SCHEMA_V3)

    @property
    def is_v3(self) -> bool:
        return self.schema_ == SCHEMA_V3

    @property
    def is_workspace_mode(self) -> bool:
        return self.workspace is not None

    @property
    def reviewers(self) -> list[ReviewerRole]:
        """The review team: ``reviewer`` (always required) first, then the
        additional reviewers in configured order."""
        return [self.reviewer, *self.additional_reviewers]

    @property
    def multi_reviewer(self) -> bool:
        return bool(self.additional_reviewers)

    def role_endpoint_id(self, role: ModelRole) -> str:
        return role.endpoint or DEFAULT_ENDPOINT_ID

    def endpoint_authority(self, endpoint_id: str) -> ControlledReviewEndpointConfig:
        if endpoint_id == DEFAULT_ENDPOINT_ID:
            return self.provider.endpoint
        return self.endpoints[endpoint_id].endpoint

    def used_endpoint_ids(self, roles: list[ModelRole] | None = None) -> list[str]:
        """The endpoints ``roles`` use (default: every role of this config)."""
        if roles is None:
            roles = [self.implementer, *self.reviewers] + ([self.planner] if self.planner is not None else []) \
                + ([self.tester] if self.tester is not None else [])
        return sorted({self.role_endpoint_id(r) for r in roles})

    @property
    def tester_prefixes(self) -> list[str]:
        """WS-A16: where the Tester may create test files (the verify_with
        command's pytest prefixes)."""
        if self.tester is None or self.planning is None or self.planning.verify_with is None:
            return []
        return [p for p in self.commands[self.planning.verify_with].parameters.prefixes if p.endswith("/")]

    @property
    def create_paths(self) -> list[str]:
        """In Workspace Mode the single entry ``""`` names the workspace root
        (``workspace.under`` treats it as "anywhere"); it never comes from a
        config file, whose entries must be repo-relative."""
        if self.workspace is not None:
            return [""]
        return list(self.create.paths) if self.create is not None else []

    @property
    def create_limits(self) -> tuple[int, int]:
        """(max created files, max bytes per created file)."""
        if self.workspace is not None:
            return self.workspace.create_max_files, self.workspace.create_max_file_bytes
        if self.create is not None:
            return self.create.max_files, self.create.max_file_bytes
        return 0, 0

    @property
    def protected_paths(self) -> list[str]:
        """Schema v3 only: paths no session of this project may change or
        create, whether planned, ``--no-plan`` or started directly."""
        out = list(self.planning.protected_paths) if self.planning is not None else []
        if self.task_scope is not None:
            out += [p for p in self.task_scope.protected_paths if p not in out]
        return out

    @field_validator("commands")
    @classmethod
    def _commands(cls, value: dict[str, CommandProfile]) -> dict[str, CommandProfile]:
        if not value:
            raise ValueError("commands must name at least the verification command")
        for key in value:
            if not _COMMAND_ID.fullmatch(key):
                raise ValueError(f"command id {key!r} must match {_COMMAND_ID.pattern}")
        return value

    @model_validator(mode="after")
    def _cross(self) -> "AgentSessionConfig":
        if self.workspace is not None:
            if not self.is_v3:
                raise ValueError(f"workspace (Workspace Mode) needs schema {SCHEMA_V3!r}")
            if self.editable_paths or self.create is not None:
                raise ValueError("workspace (Workspace Mode) replaces editable_paths and create: leave them empty")
        elif not self.editable_paths and (self.task_scope is None or self.create is None):
            raise ValueError("editable_paths needs at least one entry")
        if len(self.editable_paths) > 50 and self.task_scope is None:
            # As released; only an AIDO-derived task config lists more exact files.
            raise ValueError("editable_paths may list at most 50 entries")
        if self.verification.command not in self.commands:
            raise ValueError("verification.command must name one of commands")
        for i, rv in enumerate(self.reviewers):
            if self.implementer.model == rv.model:
                which = "reviewer.model" if i == 0 else f"additional_reviewers[{i - 1}].model"
                raise ValueError(
                    f"implementer.model and {which} must differ: the independent "
                    "review must come from a different model than the implementation"
                )
        self._check_team()
        if self.provider.endpoint.scheme == "http" and not self.provider.allow_insecure_http:
            raise ValueError(
                "provider.endpoint.scheme is 'http' but provider.allow_insecure_http "
                "is false; plaintext transport needs an explicit acknowledgement"
            )
        if not self.is_v2:
            v2_only = []
            if any(p.endswith("/") for p in self.editable_paths):
                v2_only.append("editable_paths directory entries")
            if self.create is not None:
                v2_only.append("create")
            if any(c.parameters is not None for c in self.commands.values()):
                v2_only.append("commands.*.parameters")
            if self.correction.on_review != "off":
                v2_only.append("correction.on_review")
            if any(c.parameters is not None and c.parameters.min_args for c in self.commands.values()):
                v2_only.append("commands.*.parameters.min_args")
            if v2_only:
                raise ValueError(
                    f"{', '.join(v2_only)} need schema {SCHEMA_V2!r}; {SCHEMA_V1!r} is exactly the released contract"
                )
        if not self.is_v3:
            if self.planner is not None or self.planning is not None or self.task_scope is not None:
                raise ValueError(f"planner, planning and task_scope need schema {SCHEMA_V3!r}")
            return self
        if self.planner is None or self.planning is None:
            raise ValueError(f"schema {SCHEMA_V3!r} (a planning project profile) needs both planner and planning")
        vw = self.planning.verify_with
        if vw is not None:
            if vw not in self.commands or self.commands[vw].parameters is None:
                raise ValueError("planning.verify_with must name a command profile that has parameters")
            check_target_syntax_all(self.commands[vw].parameters, self.planning.mandatory_targets, "planning.mandatory_targets")
        elif self.planning.mandatory_targets:
            raise ValueError("planning.mandatory_targets needs planning.verify_with")
        return self


    def _check_team(self) -> None:
        """WS-A10..A12: named endpoints, role bindings and additional reviewers
        exist only in Workspace Mode, so every released mode is unchanged."""
        roles = {"implementer": self.implementer, "reviewer": self.reviewer}
        if self.planner is not None:
            roles["planner"] = self.planner
        for i, rv in enumerate(self.additional_reviewers):
            roles[f"additional_reviewers[{i}]"] = rv
        if self.tester is not None:
            roles["tester"] = self.tester
            if self.workspace is None:
                raise ValueError("tester needs Workspace Mode (workspace:)")
            vw = self.planning.verify_with if self.planning is not None else None
            if vw is None or self.commands[vw].parameters is None or self.commands[vw].parameters.kind != "pytest_node":
                raise ValueError("tester needs planning.verify_with to be a pytest command (its test files are added to "
                                 "every verification)")
            if self.tester.model == self.implementer.model:
                raise ValueError("the tester's model must differ from the implementer's model")
        uses_team = bool(self.endpoints) or bool(self.additional_reviewers) or any(
            r.endpoint is not None for r in roles.values())
        if uses_team and self.workspace is None:
            raise ValueError("endpoints, role endpoint bindings and additional_reviewers need Workspace Mode (workspace:)")
        if not self.reviewer.required:
            raise ValueError("reviewer (the first reviewer) is always required; only additional reviewers may be advisory")
        for eid, ep in (self.endpoints or {}).items():
            if not _ENDPOINT_ID.fullmatch(eid) or eid == DEFAULT_ENDPOINT_ID:
                raise ValueError(f"endpoint id {eid!r} must match {_ENDPOINT_ID.pattern} and not be {DEFAULT_ENDPOINT_ID!r} "
                                 "(the provider block is the default endpoint)")
            if ep.endpoint.scheme == "http" and not ep.allow_insecure_http:
                raise ValueError(f"endpoints.{eid} is http but allow_insecure_http is false; plaintext transport needs "
                                 "an explicit acknowledgement")
        known = {DEFAULT_ENDPOINT_ID, *(self.endpoints or {})}
        for name, role in roles.items():
            if role.endpoint is not None and role.endpoint not in known:
                raise ValueError(f"{name}.endpoint {role.endpoint!r} is not a configured endpoint ({', '.join(sorted(known))})")
        if self.task_steps is not None:
            if self.workspace is None or self.task_scope is None:
                raise ValueError("task_steps exist only in an AIDO-derived Workspace Mode task config")
            if len(self.task_steps) < 2:
                raise ValueError("task_steps needs at least two steps (one step is the ordinary single-step run)")
            for i, st in enumerate(self.task_steps, 1):
                if st.verification not in self.commands:
                    raise ValueError(f"task_steps[{i}].verification {st.verification!r} is not a command of this config")
        seen = set()
        for i, rv in enumerate(self.reviewers):
            ident = (self.role_endpoint_id(rv), rv.model)
            if ident in seen:
                raise ValueError(f"reviewer {ident[1]!r} at endpoint {ident[0]!r} is listed twice; each reviewer must be "
                                 "a distinct (endpoint, model)")
            seen.add(ident)


_NODE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[A-Za-z0-9_.\-]+\])?$")
_NODE_PATH = re.compile(r"^[A-Za-z0-9_.\-/]+$")


def target_syntax_error(spec: CommandParameters, target: str) -> str | None:
    """Static check of one verification target against a parameter spec, as
    the guard checks an agent argument (existence is checked separately,
    against the repository). Flags are never targets."""
    if not isinstance(target, str) or not target or len(target) > 300 or any(ord(c) < 32 for c in target):
        return "must be a non-empty single-line string"
    if target.startswith("-"):
        return "a flag is not a verification target"
    if spec.kind == "pytest_node":
        parts = target.split("::")
        p, names = parts[0], parts[1:]
        if len(names) > 3 or any(not _NODE_NAME.fullmatch(n) for n in names):
            return "test names must be plain identifiers"
        p = p[:-1] if p.endswith("/") else p
        if not _NODE_PATH.fullmatch(p) or p.startswith("/") or any(s in ("", ".", "..") for s in p.split("/")):
            return "must be a plain repo-relative path"
        if names and not p.endswith(".py"):
            return "a test name needs a .py file"
        if not any((p + "/").startswith(e) if e.endswith("/") else p == e for e in spec.prefixes):
            return "is outside the authorized test paths " + ", ".join(spec.prefixes)
        return None
    if not _DOTTED.fullmatch(target) or target.endswith("."):
        return "must be a dotted module/test id"
    if not any(target.startswith(e) if e.endswith(".") else (target == e or target.startswith(e + ".")) for e in spec.prefixes):
        return "is outside the authorized module prefixes " + ", ".join(spec.prefixes)
    return None


def check_target_syntax_all(spec: CommandParameters, targets: list[str], what: str) -> None:
    for t in targets:
        err = target_syntax_error(spec, t)
        if err is not None:
            raise ValueError(f"{what} entry {t!r} {err}")


def load_agent_config(path: str | Path) -> tuple[AgentSessionConfig, bytes]:
    """Load and validate the agent-session config. Returns it and its raw bytes."""
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise AgentConfigError(f"could not read agent config {p}: {type(exc).__name__}") from None
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise AgentConfigError(f"agent config {p} is not valid UTF-8 YAML: {type(exc).__name__}") from None
    if not isinstance(data, dict):
        raise AgentConfigError(f"agent config {p} must be a YAML mapping")
    try:
        return AgentSessionConfig.model_validate(data), raw
    except ValidationError as exc:
        parts = []
        for error in exc.errors():
            loc = ".".join(str(x) for x in error["loc"]) or "(root)"
            parts.append(f"{loc}: {error['msg']}")
        raise AgentConfigError("agent config failed validation: " + "; ".join(parts)) from None


REVIEW_CONFIG_SCHEMA = "aido-agent-review-config.v1"


class AgentReviewConfig(_Strict):
    """A reviewer-only session's own config (P1-AGENT-2, F-3).

    It names the reviewer (required) and, optionally, a harness and a provider.
    An omitted harness or provider is taken from the reviewed run's frozen
    config, and the review plan shows which. Workspace, editable files and the
    verification command always come from the reviewed run: a review never
    changes what was implemented or how it is verified."""

    schema_: Literal["aido-agent-review-config.v1"] = Field(alias="schema")
    reviewer: ReviewerRole
    harness: HarnessConfig | None = None
    provider: ProviderConfig | None = None

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


def load_review_config(path: str | Path) -> tuple[AgentReviewConfig, bytes]:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise AgentConfigError(f"could not read review config {p}: {type(exc).__name__}") from None
    return parse_review_config(raw, p), raw


def parse_review_config(raw: bytes, p: str | Path = "(review config)") -> AgentReviewConfig:
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise AgentConfigError(f"review config {p} is not valid UTF-8 YAML: {type(exc).__name__}") from None
    if not isinstance(data, dict):
        raise AgentConfigError(f"review config {p} must be a YAML mapping")
    try:
        return AgentReviewConfig.model_validate(data)
    except ValidationError as exc:
        raise AgentConfigError("review config failed validation: " + _errors(exc)) from None


def effective_review_config(run_config: AgentSessionConfig, review: AgentReviewConfig) -> AgentSessionConfig:
    """The run's config with the review's reviewer (and harness/provider, when
    given) substituted, re-validated: the reviewer must still differ from the
    run's implementer, and plaintext still needs its acknowledgement.

    A review-only session runs exactly ONE reviewer, so the run's additional
    reviewers are not part of it. ``provider`` is the ``default`` endpoint only:
    giving one for a reviewer routed to a named endpoint would show a
    destination that is never used, so it is refused (R-BETA-2)."""
    if review.provider is not None and review.reviewer.endpoint is not None:
        raise AgentConfigError(
            f"the review config gives a provider, but its reviewer is routed to the run's endpoint "
            f"{review.reviewer.endpoint!r}, so that provider would not be used; remove one of the two"
        )
    data = run_config.model_dump(mode="json", by_alias=True)
    data["reviewer"] = review.reviewer.model_dump(mode="json")
    data["additional_reviewers"] = []
    if review.harness is not None:
        data["harness"] = review.harness.model_dump(mode="json")
    if review.provider is not None:
        data["provider"] = review.provider.model_dump(mode="json", by_alias=True)
    try:
        return AgentSessionConfig.model_validate(data)
    except ValidationError as exc:
        raise AgentConfigError("review config is not compatible with the reviewed run: " + _errors(exc)) from None


def _errors(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors():
        loc = ".".join(str(x) for x in error["loc"]) or "(root)"
        parts.append(f"{loc}: {error['msg']}")
    return "; ".join(parts)
