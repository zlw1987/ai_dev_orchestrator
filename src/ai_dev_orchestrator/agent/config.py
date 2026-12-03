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


class CommandProfile(_Strict):
    """One command the agent (and AIDO's verification) may run: a fixed argv.

    There is no shell, no command string, no interpolation, and no argument the
    model can add: the agent picks a profile by id and nothing else.
    """

    executable: str
    args: list[str] = Field(default_factory=list)
    timeout_seconds: int = Field(gt=0, le=3600)
    max_output_bytes: int = Field(default=262_144, gt=0, le=8 * 1024 * 1024)
    description: str = Field(min_length=1, max_length=200)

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

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        if not _MODEL_ID.fullmatch(value):
            raise ValueError("model must be an exact model id (no glob, no spaces)")
        return value


class ReviewerRole(ModelRole):
    tools: Literal["read_only", "none"] = "read_only"


class CorrectionConfig(_Strict):
    max_rounds: int = Field(ge=0, le=3)


class AgentSessionConfig(_Strict):
    schema_: Literal["aido-agent-session-config.v1"] = Field(alias="schema")
    workspace_path: str
    runs_root: str
    editable_paths: list[str] = Field(min_length=1, max_length=50)
    commands: dict[str, CommandProfile]
    verification: VerificationConfig
    harness: HarnessConfig
    provider: ProviderConfig
    implementer: ModelRole
    reviewer: ReviewerRole
    correction: CorrectionConfig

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
            if (
                not item
                or "\\" in item
                or item.startswith("/")
                or ":" in item
                or any(part in ("", ".", "..") for part in item.split("/"))
                or any(ch in item for ch in "*?[]")
            ):
                raise ValueError(
                    f"editable_paths entry {item!r} must be an exact repo-relative "
                    "path with '/' separators (no glob, no '..', no drive)"
                )
            if item.lower() in seen:
                raise ValueError(f"editable_paths entry {item!r} is duplicated")
            seen.add(item.lower())
        return value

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
        if self.verification.command not in self.commands:
            raise ValueError("verification.command must name one of commands")
        if self.implementer.model == self.reviewer.model:
            raise ValueError(
                "implementer.model and reviewer.model must differ: the independent "
                "review must come from a different model than the implementation"
            )
        if self.provider.endpoint.scheme == "http" and not self.provider.allow_insecure_http:
            raise ValueError(
                "provider.endpoint.scheme is 'http' but provider.allow_insecure_http "
                "is false; plaintext transport needs an explicit acknowledgement"
            )
        return self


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
    try:
        data = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise AgentConfigError(f"review config {p} is not valid UTF-8 YAML: {type(exc).__name__}") from None
    if not isinstance(data, dict):
        raise AgentConfigError(f"review config {p} must be a YAML mapping")
    try:
        return AgentReviewConfig.model_validate(data), raw
    except ValidationError as exc:
        raise AgentConfigError("review config failed validation: " + _errors(exc)) from None


def effective_review_config(run_config: AgentSessionConfig, review: AgentReviewConfig) -> AgentSessionConfig:
    """The run's config with the review's reviewer (and harness/provider, when
    given) substituted, re-validated: the reviewer must still differ from the
    run's implementer, and plaintext still needs its acknowledgement."""
    data = run_config.model_dump(mode="json", by_alias=True)
    data["reviewer"] = review.reviewer.model_dump(mode="json")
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
