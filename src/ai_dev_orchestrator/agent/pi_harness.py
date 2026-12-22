"""Run one bounded Pi harness session under AIDO supervision (P1-AGENT-1).

AIDO does not implement an agent loop. It launches the operator's installed
Pi coding-agent CLI (``node <pi cli.js> --mode json``) as ONE child process
with:

- an AIDO-generated, per-session agent directory (``--agent-dir``) holding a
  ``models.json`` for exactly the configured provider endpoint and model, whose
  key is the environment reference ``$AIDO_LITELLM_API_KEY`` (no credential is
  written to disk), and a ``settings.json`` that disables Pi's own automatic
  retry, cache warming and compaction and never trusts project-local files;
- every discovery source off (``--no-extensions --no-skills
  --no-prompt-templates --no-themes --no-context-files --no-mcp --offline -na``)
  and exactly one extension: AIDO's guard (:mod:`pi_guard.js`);
- an explicit tool allow-list (``--tools``);
- a minimal environment (never ``os.environ``);
- the prompt on stdin.

AIDO reads the JSONL event stream continuously and owns three bounds: a
monotonic wall-clock deadline, an idle (no event) timeout and a turn budget.
When one expires AIDO kills the direct Pi process. **That ends AIDO's wait and
Pi's client; it is not a claim that backend inference stopped** — the request
may still be running server-side, and a command the guard launched may outlive
Pi. A stall is terminal: AIDO never re-sends after a stall.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from ai_dev_orchestrator.agent.config import AgentSessionConfig, Budgets, ModelRole
from ai_dev_orchestrator.agent.workspace import is_inside, sha256_bytes

GUARD_SOURCE = Path(__file__).with_name("pi_guard.js")
POLICY_SCHEMA = "aido-agent-guard-policy.v2"
PROVIDER_ID = "aido"
KEY_ENV_NAME = "AIDO_LITELLM_API_KEY"

# Names the Pi process itself may inherit (values never inspected). Never the
# whole environment; the provider key is added explicitly by name.
PI_ENV_NAMES = (
    "SYSTEMROOT", "SystemRoot", "SystemDrive", "windir", "WINDIR", "COMSPEC", "ComSpec",
    "PATH", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE", "OS", "USERNAME", "COMPUTERNAME",
)

IMPLEMENTER_TOOLS_BASE = ("read", "ls", "edit", "write")
READ_ONLY_TOOLS_BASE = ("read", "ls")
SEARCH_TOOLS = ("grep", "find")
COMMAND_TOOL = "aido_run_command"

OUTCOMES = (
    "completed",
    "provider_output_exhausted",
    "provider_error",
    "aborted",
    "stalled",
    "deadline_exceeded",
    "turn_budget_exhausted",
    "tool_budget_exhausted",
    "harness_failed",
)
WAIT_POLICY = (
    "AIDO's wait is bounded by its own monotonic wall-clock deadline, idle "
    "timeout and turn budget; on expiry AIDO kills the direct Pi process. AIDO's "
    "wait ending is not a claim that the backend request or inference stopped, "
    "and a command launched by the guard may outlive Pi. A stall is terminal."
)


class HarnessSetupError(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class HarnessIdentity:
    kind: str
    node_executable: str
    node_sha256: str
    pi_cli_js: str
    pi_cli_sha256: str
    pi_version: str | None
    guard_sha256: str
    search_tools: bool
    search_tool_sha256: dict | None = None

    def to_json(self) -> dict:
        return asdict(self)


def harness_identity(config: AgentSessionConfig) -> HarnessIdentity:
    """Pin the harness by content: node, Pi's cli.js and AIDO's guard."""
    h = config.harness
    for name, value in (("node_executable", h.node_executable), ("pi_cli_js", h.pi_cli_js)):
        if not os.path.isfile(value):
            raise HarnessSetupError("harness_missing", f"harness.{name} is not an existing file")
        if is_inside(value, config.workspace_path):
            raise HarnessSetupError("harness_inside_workspace", f"harness.{name} must be outside the workspace")
    version = None
    package = Path(h.pi_cli_js).resolve().parents[2] / "package.json"
    try:
        version = json.loads(package.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        version = None
    search = False
    if h.tools_bin_dir:
        if is_inside(h.tools_bin_dir, config.workspace_path):
            raise HarnessSetupError("harness_inside_workspace", "harness.tools_bin_dir must be outside the workspace")
        search = all(Path(h.tools_bin_dir, n).is_file() for n in ("rg.exe", "fd.exe"))
        if not search:
            raise HarnessSetupError("tools_bin_incomplete", "harness.tools_bin_dir must hold rg.exe and fd.exe")
    return HarnessIdentity(
        kind="pi",
        node_executable=h.node_executable,
        node_sha256=file_sha256(h.node_executable),
        pi_cli_js=h.pi_cli_js,
        pi_cli_sha256=file_sha256(h.pi_cli_js),
        pi_version=version,
        guard_sha256=file_sha256(GUARD_SOURCE),
        search_tools=search,
        search_tool_sha256=(
            {n: file_sha256(Path(h.tools_bin_dir, n)) for n in ("rg.exe", "fd.exe")} if search else None
        ),
    )


def tools_for(role: str, identity: HarnessIdentity, *, reviewer_tools: str = "read_only", commands: bool = True) -> list[str]:
    if role == "implementer":
        tools = list(IMPLEMENTER_TOOLS_BASE)
        if identity.search_tools:
            tools += list(SEARCH_TOOLS)
        if commands:
            tools.append(COMMAND_TOOL)
        return tools
    if role == "tester":
        # WS-A16: read the code, create new test files (the guard allows writes
        # only of NEW files under the test prefixes); no edit, no commands.
        return list(READ_ONLY_TOOLS_BASE) + (list(SEARCH_TOOLS) if identity.search_tools else []) + ["write"]
    if reviewer_tools == "none":
        return []
    tools = list(READ_ONLY_TOOLS_BASE)
    if identity.search_tools:
        tools += list(SEARCH_TOOLS)
    return tools


def pi_model_entry(role: ModelRole) -> dict:
    compat = {"supportsReasoningEffort": role.supports_reasoning_effort}
    if not role.supports_store:
        compat["supportsStore"] = False
    if role.thinking_format != "openai":
        compat["thinkingFormat"] = role.thinking_format
    return {
        "id": role.model,
        "name": role.model,
        "reasoning": role.reasoning,
        "input": ["text"],
        "contextWindow": role.context_window,
        "maxTokens": role.max_output_tokens,
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        "compat": compat,
    }


# The Pi versions whose openai-completions request builder AIDO's reasoning
# derivation below was read against. For any other version the derivation is
# reported as unverified rather than asserted.
REASONING_DERIVATION_PI_VERSIONS = ("1.7.0",)
_PI_BASE_LEVELS = ("off", "minimal", "low", "medium", "high")


def reasoning_wire(role: ModelRole, pi_version: str | None) -> dict:
    """What the configured thinking level actually becomes on the wire (F-5).

    Derived from Pi's request builder for ``api: openai-completions``:

    - Pi passes ``--thinking`` through ``clampThinkingLevel``: without a
      ``thinkingLevelMap`` (AIDO writes none) ``xhigh``/``max`` clamp to
      ``high``; a non-reasoning model is always ``off``;
    - ``thinkingFormat: qwen-chat-template`` sends
      ``chat_template_kwargs = {enable_thinking: level != off,
      preserve_thinking: true}`` and never ``reasoning_effort``, whatever
      ``supportsReasoningEffort`` says;
    - the default ("openai") format sends ``reasoning_effort: <level>`` only
      when ``supportsReasoningEffort`` is true and the level is not ``off``;
      otherwise no reasoning parameter is sent at all.

    This is what AIDO *requests* through Pi, never a claim about what the
    server honours."""
    configured = role.thinking
    if not role.reasoning:
        level = "off"
    elif configured in _PI_BASE_LEVELS:
        level = configured
    else:
        level = "high"
    wire: dict = {}
    if role.reasoning and role.thinking_format == "qwen-chat-template":
        wire = {"chat_template_kwargs": {"enable_thinking": level != "off", "preserve_thinking": True}}
        effect = "on_off_only"
        summary = (
            f"thinking {'ON' if level != 'off' else 'OFF'} via chat_template_kwargs.enable_thinking; "
            "the level itself is NOT transmitted"
        )
    elif role.reasoning and role.supports_reasoning_effort and level != "off":
        wire = {"reasoning_effort": level}
        effect = "sent"
        summary = f"sent as reasoning_effort={level}"
    else:
        effect = "not_sent"
        why = (
            "model declared non-reasoning"
            if not role.reasoning
            else ("supports_reasoning_effort is false" if not role.supports_reasoning_effort else "level is off")
        )
        summary = f"NOT SENT ({why}); the served model's own default applies"
    return {
        "configured_thinking": configured,
        "pi_thinking_level": level,
        "clamped": level != configured,
        "thinking_format": role.thinking_format,
        "supports_reasoning_effort": role.supports_reasoning_effort,
        "wire_parameters": wire,
        "effect": effect,
        "summary": summary,
        "derived_for_pi_version": pi_version,
        "derivation_verified_for_this_pi_version": pi_version in REASONING_DERIVATION_PI_VERSIONS,
        "scope": "what AIDO requests through Pi; not a claim about what the server honours",
    }


def prepare_agent_dir(agent_dir: Path, *, base_url: str, role: ModelRole, config: AgentSessionConfig) -> None:
    """Write the isolated Pi agent directory. The key is an env reference only."""
    agent_dir.mkdir(parents=True, exist_ok=True)
    models = {
        "providers": {
            PROVIDER_ID: {
                "baseUrl": base_url,
                "api": "openai-completions",
                "apiKey": f"${KEY_ENV_NAME}",
                "authHeader": True,
                "models": [pi_model_entry(role)],
            }
        }
    }
    settings = {
        "retry": {"enabled": False, "provider": {"maxRetries": 0}},
        "cacheWarming": "off",
        "compaction": {"enabled": False},
        "defaultProjectTrust": "never",
        "quietStartup": True,
        "defaultThinkingLevel": role.thinking,
        "httpIdleTimeoutMs": role.budgets.idle_timeout_seconds * 1000,
    }
    (agent_dir / "models.json").write_text(json.dumps(models, indent=1), encoding="utf-8")
    (agent_dir / "settings.json").write_text(json.dumps(settings, indent=1), encoding="utf-8")
    if config.harness.tools_bin_dir:
        bin_dir = agent_dir / "bin"
        bin_dir.mkdir(exist_ok=True)
        for name in ("rg.exe", "fd.exe"):
            shutil.copy2(Path(config.harness.tools_bin_dir, name), bin_dir / name)


def _workspace_create_rules(config: AgentSessionConfig, blocked_dirs: list[str] | None = None) -> dict:
    """WS-1 (guard v6): what the guard refuses to create in Workspace Mode. The
    authority stays AIDO's own scope check (workspace_mode.create_violation);
    the profile's own exclude patterns are enforced there, the built-in names
    here as well, so the agent learns at once."""
    from ai_dev_orchestrator.agent.workspace_mode import (
        ALLOWED_TEMPLATE_SUFFIXES,
        EXCLUDED_DIR_NAMES,
        EXCLUDED_NAME_PATTERNS,
    )

    return {
        "create_excluded_dir_names": sorted(EXCLUDED_DIR_NAMES),
        "create_excluded_name_globs": [p for p, _ in EXCLUDED_NAME_PATTERNS],
        "create_allowed_template_suffixes": list(ALLOWED_TEMPLATE_SUFFIXES),
        "create_excluded_dir_prefixes": list(blocked_dirs or []),
    }


def _external_read(config) -> dict | None:
    from ai_dev_orchestrator.agent.workspace_mode import external_read_policy

    return external_read_policy(config)


def build_guard_policy(
    *,
    role: str,
    workspace_root: Path,
    allowed_tools: list[str],
    editable: list[str],
    config: AgentSessionConfig,
    budgets: Budgets,
    audit_log: Path,
    commands: bool,
    create_paths: list[str] | None = None,
    create_protected_paths: list[str] | None = None,
    create_blocked_dirs: list[str] | None = None,
    confine_tmp: Path | None = None,
) -> dict:
    from ai_dev_orchestrator.verification.runner import (
        FORBIDDEN_ENV_NAME_FRAGMENTS,
        INHERITED_ENV_NAMES,
    )

    child_env_names = [
        n for n in INHERITED_ENV_NAMES if not any(f in n.upper() for f in FORBIDDEN_ENV_NAME_FRAGMENTS)
    ]
    profiles = {}
    if commands:
        for cid, p in config.commands.items():
            argv = [p.executable, *p.args]
            if confine_tmp is not None:
                from ai_dev_orchestrator.agent import confine as cf

                argv = cf.wrap(argv, confine_tmp)  # WS-A17: agent arguments still go after the project's own
            profiles[cid] = {
                "argv": argv,
                "timeout_seconds": p.timeout_seconds,
                "max_output_bytes": p.max_output_bytes,
                "description": p.description,
            }
            if p.parameters is not None:
                profiles[cid]["parameters"] = p.parameters.model_dump(mode="json")
    implementer = role == "implementer"
    writer = implementer or role == "tester"  # WS-A16: the tester only creates (editable_paths stays empty)
    return {
        "schema": POLICY_SCHEMA,
        "role": role,
        "workspace_root": str(workspace_root),
        "allowed_tools": allowed_tools,
        "editable_paths": editable if implementer else [],
        "create_paths": list(create_paths or []) if writer else [],
        "create_protected_paths": list(create_protected_paths or []) if writer else [],
        **(_workspace_create_rules(config, create_blocked_dirs) if writer and config.workspace is not None else {}),
        "commands": profiles,
        **({"external_read": _external_read(config)} if _external_read(config) else {}),
        "child_env_names": child_env_names,
        "max_tool_calls": budgets.max_tool_calls,
        "max_command_runs": budgets.max_command_runs if commands else 0,
        "audit_log_path": str(audit_log),
    }


def build_pi_argv(
    identity: HarnessIdentity,
    *,
    agent_dir: Path,
    session_dir: Path,
    guard_path: Path,
    model: str,
    thinking: str,
    tools: list[str],
    continue_session: str | None,
    system_append: Path | None,
) -> list[str]:
    argv = [
        identity.node_executable,
        identity.pi_cli_js,
        "--mode", "json",
        "--agent-dir", str(agent_dir),
        "--session-dir", str(session_dir),
        "--no-extensions", "-e", str(guard_path),
        "--no-skills", "--no-prompt-templates", "--no-themes",
        "--no-context-files", "--no-mcp", "--offline", "-na",
        "--model", f"{PROVIDER_ID}/{model}",
        "--thinking", thinking,
    ]
    if tools:
        argv += ["--tools", ",".join(tools)]
    else:
        argv += ["--no-tools"]
    if system_append is not None:
        argv += ["--append-system-prompt", str(system_append)]
    if continue_session is not None:
        argv += ["--session", continue_session]
    argv += ["Proceed with the task above."]
    return argv


def build_pi_env(*, api_key: str, policy_file: Path) -> dict[str, str]:
    env = {n: os.environ[n] for n in PI_ENV_NAMES if n in os.environ}
    env["PI_OFFLINE"] = "1"
    env["AIDO_AGENT_POLICY_FILE"] = str(policy_file)
    env[KEY_ENV_NAME] = api_key
    return env


@dataclass
class HarnessOutcome:
    outcome: str
    detail: str
    exit_code: int | None
    killed_by_aido: bool
    duration_seconds: float
    events: int
    turns: int
    assistant_messages: int
    tool_executions: dict[str, int] = field(default_factory=dict)
    tool_errors: int = 0
    blocked_tool_calls: int = 0
    command_runs: int = 0
    # P1-DAILY-RELIABILITY: tool results Pi marked as errors that were NOT the
    # guard's policy refusals (e.g. an invalid grep pattern, a missing file), and
    # tool starts identical (tool + arguments) to an earlier start in this
    # session. Observations only; neither ends a session.
    failed_tool_calls: int = 0
    repeated_tool_calls: int = 0
    last_stop_reason: str | None = None
    error_message: str | None = None
    usage_input_tokens: int | None = None
    usage_output_tokens: int | None = None
    auto_retry_events: int = 0
    compaction_events: int = 0
    session_id: str | None = None
    session_file: str | None = None
    final_text: str = ""
    guard_loaded: bool = False
    events_sha256: str | None = None

    def to_json(self) -> dict:
        data = asdict(self)
        data["final_text_sha256"] = sha256_bytes(self.final_text.encode("utf-8"))
        data["final_text_chars"] = len(self.final_text)
        data.pop("final_text")
        data["wait_policy"] = WAIT_POLICY
        return data


_URL_RE = re.compile(r"https?://\S+")


def make_scrubber(secrets: list[str]) -> Callable[[str], str]:
    present = [s for s in secrets if s and len(s) >= 4]

    def scrub(text: str) -> str:
        for s in present:
            text = text.replace(s, "<redacted>")
        return text

    return scrub


def _assistant_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return "".join(parts)


def run_pi_session(
    *,
    argv: list[str],
    env: dict[str, str],
    cwd: Path,
    stdin_text: str,
    evidence_dir: Path,
    budgets: Budgets,
    audit_log: Path,
    policy_sha256: str,
    session_dir: Path,
    scrub: Callable[[str], str],
    progress: Callable[[str], None] | None = None,
    progress_interval_seconds: float = 60.0,
) -> HarnessOutcome:
    """Launch Pi once and supervise it to a terminal outcome.

    ``progress`` (optional) receives one line per observed tool start, tool
    result worth reporting (a command's exit code, a blocked or failed tool)
    and finished model reply (P1-DAILY-1), plus a heartbeat every
    ``progress_interval_seconds``: elapsed time, turns, tool executions,
    seconds since the last event and since the last tool activity. Observable
    facts only: no model text or reasoning is printed, and arriving stream
    events are never described as progress."""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    events_path = evidence_dir / "events.jsonl"
    stderr_path = evidence_dir / "stderr.txt"
    started = time.monotonic()
    deadline = started + budgets.wall_clock_seconds
    lines: "queue.Queue[bytes | None]" = queue.Queue()

    with open(stderr_path, "wb") as stderr_handle:
        try:
            process = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_handle,
                shell=False,
            )
        except OSError as exc:
            return HarnessOutcome(
                "harness_failed", f"launch failed: {type(exc).__name__}", None, False, 0.0, 0, 0, 0
            )

        def feed() -> None:
            try:
                process.stdin.write(stdin_text.encode("utf-8"))
                process.stdin.close()
            except OSError:
                pass

        def read() -> None:
            try:
                for raw in iter(process.stdout.readline, b""):
                    lines.put(raw)
            finally:
                lines.put(None)

        threading.Thread(target=feed, daemon=True).start()
        threading.Thread(target=read, daemon=True).start()

        state = {
            "events": 0, "turns": 0, "assistant": 0, "tools": {}, "tool_errors": 0, "refusals": 0, "blocked": 0,
            "calls_seen": {}, "repeats": 0,
            "stop": None, "error": None, "in": 0, "out": 0, "usage_seen": False,
            "retries": 0, "compactions": 0, "session_id": None, "settled": False, "final_text": "",
            "last_tool": started,
        }
        killed_reason: str | None = None
        last_event = time.monotonic()
        last_progress = last_event
        stream_closed = False
        with open(events_path, "wb") as events_handle:
            while True:
                now = time.monotonic()
                if progress is not None and now - last_progress >= progress_interval_seconds:
                    last_progress = now
                    try:
                        progress(
                            f"still running: {now - started:.0f} s elapsed, turns {state['turns']}, "
                            f"tool executions {sum(state['tools'].values())}, last event {now - last_event:.0f} s ago, "
                            f"last tool activity {now - state['last_tool']:.0f} s ago"
                        )
                    except Exception:  # noqa: BLE001 - reporting must never break supervision
                        pass
                if now >= deadline:
                    killed_reason = "deadline_exceeded"
                    break
                if now - last_event >= budgets.idle_timeout_seconds:
                    killed_reason = "stalled"
                    break
                if state["turns"] > budgets.max_turns:
                    killed_reason = "turn_budget_exhausted"
                    break
                try:
                    raw = lines.get(timeout=min(1.0, max(0.05, deadline - now)))
                except queue.Empty:
                    continue
                if raw is None:
                    stream_closed = True
                    break
                last_event = time.monotonic()
                text = scrub(raw.decode("utf-8", errors="replace"))
                events_handle.write(text.encode("utf-8"))
                try:
                    event = json.loads(text)
                except ValueError:
                    continue
                _absorb(event, state)
                if progress is not None:
                    try:
                        line = describe_event(event, state)
                        if line:
                            progress(f"+{time.monotonic() - started:.0f}s {line}")
                    except Exception:  # noqa: BLE001 - reporting must never break supervision
                        pass

        killed = False
        if killed_reason is not None:
            try:
                process.kill()
                killed = True
            except OSError:
                pass
        try:
            exit_code = process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            exit_code = None
        if not stream_closed and killed_reason is None:
            killed_reason = "harness_failed"

    duration = time.monotonic() - started
    audit = _read_audit(audit_log)
    guard_loaded = bool(audit) and audit[0].get("event") == "guard_loaded" and audit[0].get("policy_sha256") == policy_sha256
    blocked = sum(1 for r in audit if r.get("event") == "tool_call" and r.get("decision") == "blocked")
    terminated = any(r.get("terminate") for r in audit if r.get("decision") == "blocked")
    command_runs = sum(1 for r in audit if r.get("event") == "command_result")

    if killed_reason is not None:
        outcome, detail = killed_reason, {
            "deadline_exceeded": f"wall clock {budgets.wall_clock_seconds} s reached",
            "stalled": f"no harness event for {budgets.idle_timeout_seconds} s",
            "turn_budget_exhausted": f"more than {budgets.max_turns} turns",
            "harness_failed": "the event stream did not close normally",
        }[killed_reason]
    elif not guard_loaded:
        outcome, detail = "harness_failed", "AIDO's guard extension was not proven loaded with this policy"
    elif state["stop"] == "error":
        outcome, detail = "provider_error", "the provider stream ended with an error"
    elif terminated:
        outcome, detail = "tool_budget_exhausted", "the guard terminated the session on a budget"
    elif not state["settled"] or exit_code != 0:
        outcome, detail = "harness_failed", f"Pi exited {exit_code} without settling"
    elif state["stop"] == "stop":
        outcome, detail = "completed", "the agent settled with a final answer"
    elif state["stop"] == "length":
        outcome, detail = "provider_output_exhausted", "the provider reported a length finish (native output limit)"
    elif state["stop"] == "aborted":
        outcome, detail = "aborted", "the provider stream was aborted"
    else:
        outcome, detail = "harness_failed", f"unexpected final stop reason {state['stop']!r}"

    session_file = None
    if state["session_id"]:
        matches = sorted(p for p in session_dir.glob("*.jsonl") if state["session_id"] in p.name)
        session_file = str(matches[-1]) if matches else None
    return HarnessOutcome(
        outcome=outcome,
        detail=detail,
        exit_code=exit_code,
        killed_by_aido=killed,
        duration_seconds=round(duration, 3),
        events=state["events"],
        turns=state["turns"],
        assistant_messages=state["assistant"],
        tool_executions=state["tools"],
        tool_errors=state["tool_errors"],
        blocked_tool_calls=blocked,
        command_runs=command_runs,
        failed_tool_calls=max(0, state["tool_errors"] - state["refusals"]),
        repeated_tool_calls=state["repeats"],
        last_stop_reason=state["stop"],
        error_message=(state["error"][:500] if state["error"] else None),
        usage_input_tokens=state["in"] if state["usage_seen"] else None,
        usage_output_tokens=state["out"] if state["usage_seen"] else None,
        auto_retry_events=state["retries"],
        compaction_events=state["compactions"],
        session_id=state["session_id"],
        session_file=session_file,
        final_text=state["final_text"],
        guard_loaded=guard_loaded,
        events_sha256=file_sha256(events_path),
    )


def _absorb(event: dict, state: dict) -> None:
    state["events"] += 1
    kind = event.get("type")
    if kind == "session":
        state["session_id"] = event.get("id")
    elif kind == "turn_start":
        state["turns"] += 1
    elif kind == "message_end":
        message = event.get("message") or {}
        if message.get("role") == "assistant":
            state["assistant"] += 1
            state["stop"] = message.get("stopReason")
            if message.get("errorMessage"):
                state["error"] = _URL_RE.sub("<url>", str(message.get("errorMessage")))
            usage = message.get("usage") or {}
            # Pi always carries a usage object; all-zero means the provider did
            # not report usage, which is recorded as unknown, never as zero.
            if (usage.get("input") or 0) > 0 or (usage.get("output") or 0) > 0:
                state["usage_seen"] = True
                state["in"] += int(usage.get("input") or 0)
                state["out"] += int(usage.get("output") or 0)
            # Only the LAST assistant message counts as the final answer.
            state["final_text"] = _assistant_text(message)
    elif kind == "tool_execution_start":
        state["last_tool"] = time.monotonic()
        seen = state.setdefault("calls_seen", {})
        signature = _call_signature(event)
        seen[signature] = seen.get(signature, 0) + 1
        if seen[signature] > 1:
            state["repeats"] = state.get("repeats", 0) + 1
    elif kind == "tool_execution_end":
        state["last_tool"] = time.monotonic()
        name = str(event.get("toolName"))
        state["tools"][name] = state["tools"].get(name, 0) + 1
        if event.get("isError"):
            state["tool_errors"] += 1
            if is_policy_refusal(event):
                state["refusals"] = state.get("refusals", 0) + 1
    elif kind == "auto_retry_start":
        state["retries"] += 1
    elif kind == "compaction_start":
        state["compactions"] += 1
    elif kind == "agent_settled":
        state["settled"] = True


def _result_text(result) -> str:
    if not isinstance(result, dict):
        return ""
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            return str(block.get("text", ""))
    return ""


POLICY_PREFIX = "AIDO policy:"


def _call_signature(event: dict) -> str:
    args = event.get("args") if isinstance(event.get("args"), dict) else {}
    try:
        encoded = json.dumps(args, sort_keys=True, ensure_ascii=True)
    except (TypeError, ValueError):
        encoded = repr(args)
    return f"{event.get('toolName')}\u0000{encoded}"


def is_policy_refusal(event: dict) -> bool:
    """Whether a ``tool_execution_end`` is the GUARD's refusal of the call.

    Pi turns a guard ``block`` into an error result whose text IS the guard's
    reason (``createErrorToolResult(reason)``), and the command tool's own
    argument re-check returns ``details.refused``. So a refusal is an error (or
    refused) result whose text STARTS with the guard's prefix. A successful
    tool result that merely contains the prefix somewhere — reading
    ``pi_guard.js`` or a test that quotes a refusal — is file content, never a
    refusal (P1-DAILY-RELIABILITY: the first aido-self planner session reported
    two such reads as BLOCKED)."""
    if event.get("type") != "tool_execution_end":
        return False
    result = event.get("result")
    if not _result_text(result).lstrip().startswith(POLICY_PREFIX):
        return False
    if event.get("isError"):
        return True
    details = result.get("details") if isinstance(result, dict) else None
    return str(event.get("toolName")) == COMMAND_TOOL and isinstance(details, dict) and details.get("refused") is True


def _error_reason(text: str, limit: int = 240) -> str:
    """A one-line summary of a tool's own error text (never model text)."""
    parts = [" ".join(line.split()) for line in text.splitlines()]
    joined = " / ".join(p for p in parts if p)
    return joined if len(joined) <= limit else joined[: limit - 3] + "..."


def describe_event(event: dict, state: dict) -> str | None:
    """One concise, observable progress line for a Pi event, or None.

    Facts only: which tool ran on what, a command's exit code, a blocked or
    failed tool, a finished model reply with its stop reason and reported
    output tokens. Never model text, never reasoning. A tool's ordinary output
    is never inspected for policy text: only a refusal-shaped result
    (:func:`is_policy_refusal`) is reported as BLOCKED."""
    kind = event.get("type")
    if kind == "tool_execution_start":
        name = str(event.get("toolName"))
        args = event.get("args") if isinstance(event.get("args"), dict) else {}
        if name == COMMAND_TOOL:
            target = str(args.get("command_id", ""))
            extra = args.get("args")
            if isinstance(extra, list) and extra:
                target += " " + " ".join(str(a) for a in extra[:6])
        elif isinstance(args.get("path"), str):
            target = args["path"]
        elif isinstance(args.get("pattern"), str):
            target = "pattern " + repr(args["pattern"][:60])
        else:
            target = ""
        line = f"tool {name} {target[:200]}".rstrip()
        seen = (state.get("calls_seen") or {}).get(_call_signature(event), 0)
        if seen > 1:
            line += f"  (identical to an earlier call; #{seen})"
        return line
    if kind == "tool_execution_end":
        name = str(event.get("toolName"))
        result = event.get("result")
        text = _result_text(result)
        if is_policy_refusal(event):
            return f"tool {name} BLOCKED: {text.lstrip().splitlines()[0][:200]}"
        if name == COMMAND_TOOL:
            details = result.get("details") if isinstance(result, dict) else None
            if isinstance(details, dict):
                if details.get("timedOut"):
                    return "command result: TIMED OUT (observed)"
                if "exitCode" in details:
                    return f"command result: exit {details.get('exitCode')} (observed)"
        if event.get("isError"):
            reason = _error_reason(text)
            return f"tool {name} FAILED: {reason}" if reason else f"tool {name} FAILED (the tool reported no reason)"
        return None
    if kind == "message_end":
        message = event.get("message") or {}
        if message.get("role") != "assistant":
            return None
        usage = message.get("usage") or {}
        tokens = usage.get("output") or 0
        return (
            f"turn {state['turns']}: model reply ended (stop reason {message.get('stopReason')}"
            + (f", output tokens {tokens}" if tokens else ", output tokens not reported")
            + ")"
        )
    if kind == "auto_retry_start":
        return "Pi reported an automatic retry (AIDO disables these; recorded)"
    if kind == "compaction_start":
        return "Pi reported a context compaction (AIDO disables these; recorded)"
    return None


def _read_audit(path: Path) -> list[dict]:
    records = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return records
