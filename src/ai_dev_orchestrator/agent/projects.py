"""Reusable agent projects (P1-DAILY-1).

A *project* is an ordinary agent-session config file (schema v2) kept under a
name in AIDO's project directory, so a daily task needs only the project name
and the task text. ``agent-init`` writes one from a few explicit answers and
validates it; ``agent-projects`` lists them; ``agent-check`` validates one
against the repository, the harness and the environment without reading any
credential value. Advanced users keep writing the YAML by hand and pass its
path anywhere a project name is accepted.

Nothing here contacts a model, writes the repository or reads a key: the key
and the base URL stay environment-only (``AIDO_LITELLM_API_KEY`` /
``AIDO_LITELLM_BASE_URL``), and the endpoint written here is the AUTHORITY the
environment's URL must match, typed explicitly by the operator (never derived
from the environment).

The model presets mirror the accepted Pi entries of the P1 pilots: exact served
model ids, context, output token value Pi requires, and the Pi compatibility
(``thinking_format``, ``supports_reasoning_effort``). They introduce no token
cap of their own and send no reasoning parameter the pilots did not.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from ai_dev_orchestrator.agent.config import SCHEMA_V2, SCHEMA_V3, AgentConfigError, AgentSessionConfig, load_agent_config


def _safe_home() -> Path | None:
    """Return the user's home directory, or ``None`` if it cannot be determined.

    ``Path.home()`` raises ``RuntimeError`` when none of the platform's usual
    names (``USERPROFILE`` / ``HOMEDRIVE`` + ``HOMEPATH`` on Windows, ``HOME``
    elsewhere) is set. That is exactly the situation AIDO's verification
    environment has, so importing this module must not depend on it.
    """
    try:
        return Path.home()
    except RuntimeError:
        return None


def _default_root() -> Path | None:
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        home = _safe_home()
        if home is None:
            return None
        base = str(home)
    return Path(base) / "AIDO" / "agent-projects"


PROJECTS_ROOT: Path | None = _default_root()
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

MODEL_PRESETS: dict[str, dict] = {
    # As the PO's working Pi entry: no reasoning parameter is sent.
    "minimax-m3": {"model": "minimax-m3", "context_window": 1048576, "max_output_tokens": 65536, "reasoning": True,
                   "thinking": "medium", "supports_reasoning_effort": False, "supports_store": False},
    # As the PO's working Pi entry: chat_template_kwargs.enable_thinking (on/off).
    "qwen3.8-27b": {"model": "qwen3.8-27b", "context_window": 1000000, "max_output_tokens": 65536, "reasoning": True,
                    "thinking": "medium", "thinking_format": "qwen-chat-template", "supports_reasoning_effort": True,
                    "supports_store": False},
    # Optional; reviewer with tools: none (P1-AGENT-1 F-2), no reasoning_effort (AMAX 400).
    "gpt-oss-20b": {"model": "gpt-oss-20b", "context_window": 131072, "max_output_tokens": 32768, "reasoning": True,
                    "thinking": "medium", "supports_reasoning_effort": False, "supports_store": False},
}
REVIEWER_TOOLS = {"gpt-oss-20b": "none"}
RECOMMENDED_PAIRING = ("minimax-m3", "qwen3.8-27b")
# Per-role defaults written into a NEW project profile (every profile keeps its
# own explicit budgets; edit them per role in the YAML). P1-DAILY-RELIABILITY:
# the first real aido-self session showed a fast model spending one turn per
# tool call, so turn budgets of 40 (planner) and 20 (reviewer) ended productive
# read-only investigations after 50 s and 18 s. The wall-clock deadline and the
# idle timeout stay the bounds on time; the turn and tool-call budgets bound
# activity, with room for about two tool calls per turn. Correction rounds run
# under the implementer's per-round budget (each round is a new Pi launch).
IMPLEMENTER_BUDGETS = {"wall_clock_seconds": 3600, "idle_timeout_seconds": 600, "max_turns": 100,
                       "max_tool_calls": 250, "max_command_runs": 20}
REVIEWER_BUDGETS = {"wall_clock_seconds": 1800, "idle_timeout_seconds": 600, "max_turns": 80,
                    "max_tool_calls": 160, "max_command_runs": 0}
# P1-AUTOPLAN-1: the read-only planner reads, it never runs a command.
PLANNER_BUDGETS = {"wall_clock_seconds": 1800, "idle_timeout_seconds": 600, "max_turns": 80,
                   "max_tool_calls": 200, "max_command_runs": 0}
PLANNING_PAIRING = ("qwen3.8-27b", "qwen3.8-27b", "minimax-m3")  # planner, implementer, reviewer
TEST_RUNNERS = ("unittest", "pytest")
DEFAULT_PI_CLI = Path(os.environ.get("APPDATA") or "", "npm", "node_modules", "@earendil-works", "pi-coding-agent", "dist", "bundle", "cli.js")


def _default_tools_bin() -> Path | None:
    home = _safe_home()
    return None if home is None else home / ".pi" / "agent" / "bin"


DEFAULT_TOOLS_BIN: Path | None = _default_tools_bin()


class ProjectError(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def project_path(name_or_path: str) -> Path:
    """A project name (under :data:`PROJECTS_ROOT`) or a path to a config file."""
    candidate = Path(name_or_path)
    if candidate.suffix.lower() in (".yaml", ".yml") or candidate.is_file():
        if not candidate.is_file():
            raise ProjectError("project_missing", f"config file {name_or_path!r} does not exist")
        return candidate
    if not NAME.fullmatch(name_or_path):
        raise ProjectError("project_name_invalid", f"project name {name_or_path!r} must match {NAME.pattern}")
    if PROJECTS_ROOT is None:
        raise ProjectError("projects_root_unknown", f"project root is unknown in this environment; pass a config path instead of project name {name_or_path!r}")
    path = PROJECTS_ROOT / f"{name_or_path}.yaml"
    if not path.is_file():
        raise ProjectError("project_missing", f"no project named {name_or_path!r} (see agent-projects; create one with agent-init)")
    return path


def list_projects() -> list[dict]:
    rows = []
    if PROJECTS_ROOT is None or not PROJECTS_ROOT.is_dir():
        return rows
    for path in sorted(PROJECTS_ROOT.glob("*.yaml")):
        if path.name.startswith("."):
            continue
        try:
            config, _ = load_agent_config(path)
            rows.append({"name": path.stem, "path": str(path), "workspace": config.workspace_path,
                         "implementer": config.implementer.model, "reviewer": config.reviewer.model,
                         "planner": config.planner.model if config.planner is not None else None, "valid": True})
        except AgentConfigError as exc:
            rows.append({"name": path.stem, "path": str(path), "valid": False, "error": str(exc)[:200]})
    return rows


def parse_endpoint(text: str) -> dict:
    """``scheme://host:port[/base]`` typed by the operator; the port is explicit."""
    parts = urlsplit(text.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment or parts.username:
        raise ProjectError("endpoint_invalid", "--endpoint must be scheme://host:port[/base_path] (http or https)")
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is None:
        raise ProjectError("endpoint_invalid", "--endpoint needs an explicit port (it is never inferred from the scheme)")
    return {"scheme": parts.scheme, "host": parts.hostname, "port": port, "base_path": parts.path.rstrip("/")}


def _commands(runner: str, python: str, tests_dir: str, timeout: int) -> tuple[dict, str]:
    d = tests_dir.strip("/")
    if runner == "unittest":
        full = {"executable": python, "args": ["-B", "-E", "-s", "-m", "unittest", "discover", "-s", d, "-t", "."],
                "timeout_seconds": timeout, "max_output_bytes": 262144,
                "description": f"run the whole unittest suite under {d}/ (AIDO's verification)"}
        one = {"executable": python, "args": ["-B", "-E", "-s", "-m", "unittest"],
               "timeout_seconds": timeout, "max_output_bytes": 262144,
               "description": "run selected unittest modules/classes/tests, e.g. " + d.replace("/", ".") + ".test_x.TestY",
               "parameters": {"kind": "python_module", "prefixes": [d.replace("/", ".") + "."], "max_args": 5,
                              "allowed_flags": ["-v", "-f"]}}
    elif runner == "pytest":
        base = ["-B", "-E", "-s", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        full = {"executable": python, "args": [*base, d], "timeout_seconds": timeout, "max_output_bytes": 262144,
                "description": f"run the whole pytest suite under {d}/ (AIDO's verification)"}
        one = {"executable": python, "args": base, "timeout_seconds": timeout, "max_output_bytes": 262144,
               "description": f"run selected pytest files or tests, e.g. {d}/test_x.py::test_y",
               "parameters": {"kind": "pytest_node", "prefixes": [d + "/"], "max_args": 5,
                              "allowed_flags": ["-x", "-v", "--tb=short"]}}
    else:
        raise ProjectError("test_runner_invalid", f"--test-runner must be one of {', '.join(TEST_RUNNERS)}")
    return {"tests": full, "test_one": one}, "tests"


def build_project_config(
    *,
    workspace: str,
    python: str,
    test_runner: str,
    tests_dir: str,
    editable: list[str],
    create: list[str],
    implementer: str,
    reviewer: str,
    endpoint: str,
    allow_insecure_http: bool,
    node: str,
    pi_cli_js: str,
    tools_bin_dir: str | None,
    runs_root: str,
    max_rounds: int,
    on_review: str,
    test_timeout_seconds: int = 600,
    planner: str | None = None,
    mandatory_targets: list[str] | None = None,
    protected_paths: list[str] | None = None,
) -> dict:
    """``planner`` set (P1-AUTOPLAN-1): a schema v3 planning PROFILE. Its
    editable and create entries are the authority ceiling; each task's scope is
    planned. ``test_one`` then requires at least one test target, and AIDO's
    task verification is ``test_one``'s fixed argv plus the planned targets."""
    for label, model in (("implementer", implementer), ("reviewer", reviewer), *((("planner", planner),) if planner else ())):
        if model not in MODEL_PRESETS:
            raise ProjectError("model_unknown", f"--{label} must be one of {', '.join(MODEL_PRESETS)} (edit the YAML for others)")
    commands, verification = _commands(test_runner, python, tests_dir, test_timeout_seconds)
    reviewer_role = {**MODEL_PRESETS[reviewer], "tools": REVIEWER_TOOLS.get(reviewer, "read_only"), "budgets": dict(REVIEWER_BUDGETS)}
    cfg = {
        "schema": SCHEMA_V2,
        "workspace_path": workspace,
        "runs_root": runs_root,
        "editable_paths": editable,
        "commands": commands,
        "verification": {"command": verification},
        "harness": {"kind": "pi", "node_executable": node, "pi_cli_js": pi_cli_js},
        "provider": {"kind": "litellm", "endpoint": parse_endpoint(endpoint)},
        "implementer": {**MODEL_PRESETS[implementer], "budgets": dict(IMPLEMENTER_BUDGETS)},
        "reviewer": reviewer_role,
        "correction": {"max_rounds": max_rounds, "on_review": on_review},
    }
    if create:
        cfg["create"] = {"paths": create}
    if planner:
        cfg["schema"] = SCHEMA_V3
        cfg["commands"]["test_one"]["parameters"]["min_args"] = 1
        cfg["planner"] = {**MODEL_PRESETS[planner], "budgets": dict(PLANNER_BUDGETS)}
        cfg["planning"] = {
            "verify_with": "test_one",
            "mandatory_targets": list(mandatory_targets or []),
            "protected_paths": list(protected_paths or []),
        }
    elif mandatory_targets or protected_paths:
        raise ProjectError("usage", "mandatory targets and protected paths need a planning project")
    if tools_bin_dir:
        cfg["harness"]["tools_bin_dir"] = tools_bin_dir
    if allow_insecure_http:
        cfg["provider"]["allow_insecure_http"] = True
    return cfg


HEADER = """\
# AIDO agent project '{name}' (written by agent-init; edit freely, it is validated on every use).
# No credential and no base URL here: AIDO_LITELLM_BASE_URL / AIDO_LITELLM_API_KEY come from the
# environment, and the base URL must match provider.endpoint exactly.
# editable_paths: 'dir/' = every tracked file under it; create.paths: where NEW files may be added.
# commands.test_one: the agent may append the listed kind of arguments; AIDO's verification is 'tests'.
# correction: one total budget; on_review: auto = a valid changes_requested review may trigger a round.
# Schema v3 (planning profile): editable_paths/create are the CEILING; the planner derives each task's
# scope; planning.mandatory_targets are always verified; planning.protected_paths are never changed.
"""


def write_project(name: str, cfg: dict, *, force: bool = False) -> Path:
    if not NAME.fullmatch(name):
        raise ProjectError("project_name_invalid", f"project name {name!r} must match {NAME.pattern}")
    if PROJECTS_ROOT is None:
        raise ProjectError("projects_root_unknown", f"project root is unknown in this environment; cannot write project {name!r}")
    body = (HEADER.format(name=name) + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)).encode("utf-8")
    PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    path = PROJECTS_ROOT / f"{name}.yaml"
    tmp = PROJECTS_ROOT / f".{name}.yaml.new"
    tmp.write_bytes(body)
    try:
        try:
            AgentSessionConfig.model_validate(yaml.safe_load(body.decode("utf-8")))
        except Exception as exc:  # noqa: BLE001 - report the validation error, write nothing
            raise ProjectError("config_invalid", f"the generated config is not valid: {exc}") from None
        if path.exists() and not force:
            raise ProjectError("project_exists", f"project {name!r} already exists at {path} (use --force to replace it)")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return path


def default_node() -> str | None:
    found = shutil.which("node")
    return os.path.realpath(found) if found else None


def default_pi_cli() -> str | None:
    return str(DEFAULT_PI_CLI) if DEFAULT_PI_CLI.is_file() else None


def default_tools_bin() -> str | None:
    if DEFAULT_TOOLS_BIN is None:
        return None
    return str(DEFAULT_TOOLS_BIN) if all((DEFAULT_TOOLS_BIN / n).is_file() for n in ("rg.exe", "fd.exe")) else None


def check_project(path: Path, environ: dict) -> tuple[bool, list[str]]:
    """Read-only readiness check. Never reads a credential VALUE (presence only)."""
    from ai_dev_orchestrator.agent import pi_harness as ph
    from ai_dev_orchestrator.agent.session import (
        BASE_URL_ENV,
        KEY_ENV,
        AgentSessionRefused,
        _validate_commands,
        check_base_url,
        command_parameters_text,
        command_requirement_text,
    )
    from ai_dev_orchestrator.agent.workspace import (
        AgentWorkspaceRefused,
        config_scope,
        observe_workspace,
        tracked_in_create_scope,
        unprotected_create_paths,
    )

    lines: list[str] = []
    ok = True

    def bad(msg: str) -> None:
        nonlocal ok
        ok = False
        lines.append("[FAIL] " + msg)

    try:
        config, _raw = load_agent_config(path)
    except AgentConfigError as exc:
        return False, [f"[FAIL] {exc}"]
    lines.append(f"[OK]   config {path} ({config.schema_})")
    if config.planner is not None and config.multi_reviewer:
        lines.append(f"       planner {config.planner.model} (read-only), implementer {config.implementer.model} -> "
                     f"reviewers {', '.join(r.model for r in config.reviewers)} (every required reviewer must approve)")
    elif config.planner is not None:
        lines.append(f"       planner {config.planner.model} (read-only), implementer {config.implementer.model} -> "
                     f"reviewer {config.reviewer.model}"
                     + ("  (PO primary pairing)" if (config.planner.model, config.implementer.model, config.reviewer.model) == PLANNING_PAIRING else "")
                     + "; reverse pairing selectable per task (--pairing reverse)")
    else:
        lines.append(f"       implementer {config.implementer.model} -> reviewer {config.reviewer.model}"
                     + ("  (recommended pairing)" if (config.implementer.model, config.reviewer.model) == RECOMMENDED_PAIRING else ""))
    try:
        obs = observe_workspace(config)
        scope = config_scope(obs, config)
        if config.workspace is not None:
            from ai_dev_orchestrator.agent.workspace_mode import head_label

            lines.append(f"[OK]   workspace {obs.root} at {head_label(obs.head)} (Workspace Mode): {len(obs.tracked)} files in the "
                         f"snapshot ({len(obs.untracked)} untracked, {len(obs.modified)} with uncommitted changes), "
                         f"{len(obs.excluded)} excluded, {obs.total_bytes} bytes")
            by_reason: dict[str, int] = {}
            for _rel, why in obs.excluded:
                key = why.split(" (")[0]
                by_reason[key] = by_reason.get(key, 0) + 1
            if by_reason:
                lines.append("       excluded: " + ", ".join(f"{n} {k}" for k, n in sorted(by_reason.items(), key=lambda x: -x[1])))
        else:
            lines.append(f"[OK]   repository {obs.root} clean at {obs.head[:12]}, {len(obs.tracked)} tracked files")
        lines.append(f"[OK]   editable: {len(scope.paths)} file(s) from "
                     + ("the whole workspace" if config.workspace is not None else ", ".join(config.editable_paths))
                     + (f"; {len(scope.excluded_not_utf8)} non-UTF-8 excluded" if scope.excluded_not_utf8 else "")
                     + (f"; {len(scope.excluded_protected)} protected excluded" if scope.excluded_protected else ""))
        create_paths = unprotected_create_paths(config)
        if config.create is not None:
            lines.append(f"[OK]   create scope: {', '.join(create_paths) or 'none'} "
                         f"({len(tracked_in_create_scope(obs.tracked, create_paths))} tracked file(s) there are protected)")
        if config.planning is not None:
            from ai_dev_orchestrator.agent import planning as pl

            facts = pl._facts(config, obs, scope, Path(obs.root))
            pc = config.planning
            lines.append(f"[OK]   planning: ceiling {len(scope.paths)} editable file(s); verify with "
                         f"{pc.verify_with or config.verification.command}; protected: {', '.join(pc.protected_paths) or 'none'}")
            for t in pc.mandatory_targets:
                status, note = pl.check_target(t, facts, config, [])
                if status == "ok":
                    lines.append(f"[OK]   mandatory verification target {t}")
                else:
                    bad(f"mandatory verification target {t}: {note}")
    except AgentWorkspaceRefused as exc:
        bad(f"repository: {exc} [{exc.category}]")
    try:
        _validate_commands(config)
        for cid, p in config.commands.items():
            extra = command_parameters_text(p)
            required = command_requirement_text(p)
            if extra and required:
                note = f"  (agent must append {extra}; {required})"
            elif extra:
                note = f"  (agent may append {extra})"
            else:
                note = ""
            lines.append(f"[OK]   command {cid}: {p.executable}" + note)
    except AgentSessionRefused as exc:
        bad(f"commands: {exc}")
    try:
        identity = ph.harness_identity(config)
        lines.append(f"[OK]   harness: Pi {identity.pi_version} via {identity.node_executable}"
                     + ("" if identity.search_tools else " (no rg/fd: the agent has no grep/find tools)"))
    except ph.HarnessSetupError as exc:
        bad(f"harness: {exc}")
    team_ids = config.used_endpoint_ids()
    if config.endpoints or config.multi_reviewer:
        from ai_dev_orchestrator.agent.endpoints import team_summary

        lines.append("[OK]   role team:")
        lines += ["     " + line for line in team_summary(config)]
        for eid in team_ids:
            if eid == "default":
                continue
            name = config.endpoints[eid].api_key_env
            if name is None:
                lines.append(f"[OK]   endpoint {eid}: keyless (a fixed non-secret placeholder is sent)")
            elif name in environ:
                lines.append(f"[OK]   endpoint {eid}: {name} is set (value not read)")
            else:
                bad(f"endpoint {eid}: {name} is not set in this environment")
    ep = config.provider.endpoint
    if "default" not in team_ids:
        lines.append("       (no role uses the default provider endpoint; AIDO_LITELLM_* are not needed)")
        base = "unused"
    else:
        lines.append(f"       endpoint authority {ep.scheme}://{ep.host}:{ep.port}{ep.base_path}"
                     + ("" if ep.scheme == "https" else "  NOT TLS-ENCRYPTED"))
        base = environ.get(BASE_URL_ENV)
    if base == "unused":
        pass
    elif not base:
        bad(f"{BASE_URL_ENV} is not set in this environment")
    else:
        try:
            check_base_url(config, base)
            lines.append(f"[OK]   {BASE_URL_ENV} matches the endpoint authority")
        except AgentSessionRefused as exc:
            bad(str(exc))
    if base == "unused":
        pass
    elif KEY_ENV in environ:
        lines.append(f"[OK]   {KEY_ENV} is set (value not read)")
    else:
        bad(f"{KEY_ENV} is not set in this environment")
    if config.workspace is not None and config.task_scope is None:
        from ai_dev_orchestrator.agent import workspace_mode as wm

        record, why = wm.check_authorization(path, config)
        if record is not None:
            lines.append(f"[OK]   workspace authorization ({record['scope']}) valid until {record['expires_at']}")
        else:
            lines.append(f"[INFO] {why} (agent-do asks for one: this task only or persistent)")
        if config.workspace.confine_commands != "none" and os.name != "nt":
            ok = False
            lines.append("[FAIL] workspace.confine_commands needs Windows")
        lines.append("[INFO] " + wm.execution_note(config))
        return ok, lines
    if config.planning is not None and config.task_scope is None:
        from ai_dev_orchestrator.agent import planning as pl

        record, why = pl.check_consent(path, config, _raw)
        if record is not None:
            lines.append(f"[OK]   planning consent valid until {record['expires_at']}")
        else:
            lines.append(f"[INFO] planning consent: {why} (each task will ask for a planning approval; "
                         "grant one with agent-planning-consent)")
    return ok, lines
