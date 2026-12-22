"""Endpoint registry, model catalog and role team (WS-A10, WS-A11).

The operator keeps a machine-wide list of named OpenAI-compatible model
endpoints in ``%LOCALAPPDATA%\\AIDO\\endpoints.yaml``. Each one has a stable id,
a display name, a structured endpoint authority (scheme, host, explicit port,
base path) and a CREDENTIAL REFERENCE: the name of the environment variable
that holds its key. No key is ever written to any file.

``refresh`` asks one enabled endpoint for its advertised models
(``GET <base>/models``). It sends that endpoint's key to that endpoint only,
sends no project content, follows no redirect and ignores proxy environment
settings. The result, success or error, is kept per endpoint in
``model-catalog.json``; a failed refresh keeps that endpoint's last known list
(marked stale) and never touches another endpoint's.

The combined catalog names a model as ``model@endpoint``: the identity is the
pair, so two endpoints serving the same model id stay two selections, and
nothing ever switches a role to another endpoint on error.

An advertised model id is not proof of tool support, quality, physical backend
or qualification. Compatibility metadata comes, in this order, from the
operator's explicit ``model_metadata``, AIDO's known presets, the context
length the endpoint advertised, and otherwise conservative defaults (marked
unverified).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable

import yaml

from ai_dev_orchestrator.agent import projects as pj
from ai_dev_orchestrator.agent.config import DEFAULT_ENDPOINT_ID

REGISTRY_SCHEMA = "aido-endpoint-registry.v1"
CATALOG_SCHEMA = "aido-model-catalog.v1"
_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
DISCOVERY_TIMEOUT_SECONDS = 15.0
MAX_DISCOVERY_BYTES = 4 * 1024 * 1024
UNVERIFIED_DEFAULTS = {"context_window": 131072, "max_output_tokens": 32768, "reasoning": True, "thinking": "medium",
                       "supports_reasoning_effort": False, "supports_store": False}
METADATA_KEYS = ("context_window", "max_output_tokens", "reasoning", "thinking", "thinking_format",
                 "supports_reasoning_effort", "supports_store", "reviewer_tools")


class EndpointError(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def _home() -> Path | None:
    from ai_dev_orchestrator.agent.workspace_mode import aido_home

    return aido_home()


REGISTRY_PATH: Path | None = (_home() / "endpoints.yaml") if _home() is not None else None
CATALOG_PATH: Path | None = (_home() / "model-catalog.json") if _home() is not None else None


# -- registry -------------------------------------------------------------------


def load_registry(path: Path | None = None) -> dict:
    p = path or REGISTRY_PATH
    if p is None or not p.is_file():
        return {"schema": REGISTRY_SCHEMA, "endpoints": {}}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise EndpointError("registry_invalid", f"{p} is not readable YAML ({type(exc).__name__})") from None
    if not isinstance(data, dict) or data.get("schema") != REGISTRY_SCHEMA or not isinstance(data.get("endpoints"), dict):
        raise EndpointError("registry_invalid", f"{p} is not an {REGISTRY_SCHEMA} file")
    for eid, ep in data["endpoints"].items():
        _check_entry(eid, ep)
    return data


def _check_entry(eid: str, ep: dict) -> None:
    from ai_dev_orchestrator.agent.config import NamedEndpointConfig

    if not _ID.fullmatch(str(eid)) or eid == DEFAULT_ENDPOINT_ID:
        raise EndpointError("endpoint_id_invalid", f"endpoint id {eid!r} must match {_ID.pattern} and not be {DEFAULT_ENDPOINT_ID!r}")
    if not isinstance(ep, dict):
        raise EndpointError("registry_invalid", f"endpoint {eid!r} is not a mapping")
    try:
        NamedEndpointConfig.model_validate(
            {"endpoint": ep.get("endpoint"), "api_key_env": ep.get("api_key_env"),
             "allow_insecure_http": bool(ep.get("allow_insecure_http", False))})
    except Exception as exc:  # noqa: BLE001 - reported
        raise EndpointError("registry_invalid", f"endpoint {eid!r}: {exc}") from None
    if ep["endpoint"]["scheme"] == "http" and not ep.get("allow_insecure_http"):
        raise EndpointError("registry_invalid", f"endpoint {eid!r} is http: it needs allow_insecure_http (an explicit acknowledgement)")
    for m in ep.get("manual_models") or []:
        if not _MODEL.fullmatch(str(m)):
            raise EndpointError("registry_invalid", f"endpoint {eid!r}: manual model {m!r} is not an exact model id")


def save_registry(data: dict, path: Path | None = None) -> Path:
    p = path or REGISTRY_PATH
    if p is None:
        raise EndpointError("aido_home_unknown", "AIDO's home directory is unknown in this environment")
    for eid, ep in data["endpoints"].items():
        _check_entry(eid, ep)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".new")
    tmp.write_text("# AIDO model endpoints (WS-A10). No key here: api_key_env NAMES the environment variable.\n"
                   + yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    os.replace(tmp, p)
    return p


def add_endpoint(eid: str, url: str, *, name: str | None = None, key_env: str | None = None, allow_http: bool = False,
                 path: Path | None = None, replace: bool = False) -> dict:
    data = load_registry(path)
    if eid in data["endpoints"] and not replace:
        raise EndpointError("endpoint_exists", f"endpoint {eid!r} already exists (use --replace to change it)")
    if key_env is not None and not _ENV.fullmatch(key_env):
        raise EndpointError("key_env_invalid", "--key-env must be an environment variable NAME, never the key itself")
    authority = pj.parse_endpoint(url)
    entry = {
        "display_name": name or eid,
        "protocol": "openai_compatible",
        "endpoint": authority,
        "api_key_env": key_env,
        "allow_insecure_http": bool(allow_http),
        "enabled": True,
        "manual_models": list((data["endpoints"].get(eid) or {}).get("manual_models") or []),
        "model_metadata": dict((data["endpoints"].get(eid) or {}).get("model_metadata") or {}),
    }
    data["endpoints"][eid] = entry
    save_registry(data, path)
    return entry


def set_enabled(eid: str, enabled: bool, *, path: Path | None = None) -> None:
    data = load_registry(path)
    if eid not in data["endpoints"]:
        raise EndpointError("endpoint_unknown", f"no endpoint {eid!r}")
    data["endpoints"][eid]["enabled"] = enabled
    save_registry(data, path)


def remove_endpoint(eid: str, *, path: Path | None = None) -> None:
    data = load_registry(path)
    if data["endpoints"].pop(eid, None) is None:
        raise EndpointError("endpoint_unknown", f"no endpoint {eid!r}")
    save_registry(data, path)


def add_manual_model(eid: str, model: str, metadata: dict | None = None, *, path: Path | None = None) -> None:
    data = load_registry(path)
    if eid not in data["endpoints"]:
        raise EndpointError("endpoint_unknown", f"no endpoint {eid!r}")
    if not _MODEL.fullmatch(model):
        raise EndpointError("model_invalid", f"{model!r} is not an exact model id")
    ep = data["endpoints"][eid]
    ep.setdefault("manual_models", [])
    if model not in ep["manual_models"]:
        ep["manual_models"].append(model)
    if metadata:
        bad = sorted(set(metadata) - set(METADATA_KEYS))
        if bad:
            raise EndpointError("metadata_invalid", f"unknown model metadata {', '.join(bad)} (allowed: {', '.join(METADATA_KEYS)})")
        ep.setdefault("model_metadata", {})[model] = {**(ep.get("model_metadata") or {}).get(model, {}), **metadata}
    save_registry(data, path)


def base_url(ep: dict) -> str:
    a = ep["endpoint"]
    return f"{a['scheme']}://{a['host']}:{a['port']}{a['base_path']}"


# -- discovery ------------------------------------------------------------------


def load_catalog(path: Path | None = None) -> dict:
    p = path or CATALOG_PATH
    if p is None or not p.is_file():
        return {"schema": CATALOG_SCHEMA, "endpoints": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {"schema": CATALOG_SCHEMA, "endpoints": {}}
    if not isinstance(data, dict) or data.get("schema") != CATALOG_SCHEMA:
        return {"schema": CATALOG_SCHEMA, "endpoints": {}}
    return data


def _save_catalog(data: dict, path: Path | None) -> None:
    p = path or CATALOG_PATH
    if p is None:
        raise EndpointError("aido_home_unknown", "AIDO's home directory is unknown in this environment")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".new")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)


def _context_of(item: dict) -> int | None:
    for key in ("max_model_len", "context_length", "context_window", "max_input_tokens"):
        v = item.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            return v
    info = item.get("model_info")
    if isinstance(info, dict):
        return _context_of(info)
    return None


def discover_models(ep: dict, env, *, transport=None) -> list[dict]:
    """One ``GET <base>/models``. Raises EndpointError with a credential-free
    message on any failure."""
    import httpx

    from ai_dev_orchestrator.agent.session import NO_API_KEY

    key_env = ep.get("api_key_env")
    if key_env:
        key = env.get(key_env, "")
        if not key.strip():
            raise EndpointError("key_env_missing", f"{key_env} is not set")
    else:
        key = NO_API_KEY
    url = base_url(ep) + "/models"
    secrets = [key] if key != NO_API_KEY else []

    def clean(text: str) -> str:
        for s in secrets:
            text = text.replace(s, "[redacted]")
        return text[:300]

    try:
        with httpx.Client(transport=transport or httpx.HTTPTransport(retries=0), trust_env=False,
                          timeout=DISCOVERY_TIMEOUT_SECONDS, follow_redirects=False) as client:
            resp = client.get(url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise EndpointError("endpoint_unreachable", clean(f"{type(exc).__name__}: {exc}")) from None
    if resp.status_code != 200:
        raise EndpointError("endpoint_http_error", f"HTTP {resp.status_code} from GET {ep['endpoint']['host']}/models")
    if len(resp.content) > MAX_DISCOVERY_BYTES:
        raise EndpointError("endpoint_reply_too_large", "the model list is larger than 4 MiB")
    try:
        body = resp.json()
    except ValueError:
        raise EndpointError("endpoint_reply_invalid", "the model list is not JSON") from None
    items = body.get("data") if isinstance(body, dict) else None
    if not isinstance(items, list):
        raise EndpointError("endpoint_reply_invalid", "the model list has no 'data' array (not an OpenAI-compatible /models reply)")
    out = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and _MODEL.fullmatch(item["id"]):
            entry = {"model": item["id"]}
            ctx = _context_of(item)
            if ctx:
                entry["advertised_context"] = ctx
            out.append(entry)
    return out


def refresh(eid: str | None = None, *, env=None, transport=None, registry_path: Path | None = None,
            catalog_path: Path | None = None, now: Callable[[], str] | None = None) -> dict:
    """Refresh one endpoint (or every enabled one). Returns {eid: status}."""
    from ai_dev_orchestrator.agent import run_dir as rd

    env = os.environ if env is None else env
    reg = load_registry(registry_path)
    cat = load_catalog(catalog_path)
    ids = [eid] if eid else [k for k, v in reg["endpoints"].items() if v.get("enabled", True)]
    results = {}
    for i in ids:
        ep = reg["endpoints"].get(i)
        if ep is None:
            raise EndpointError("endpoint_unknown", f"no endpoint {i!r}")
        stamp = now() if now else rd.iso(rd.utc_now())
        prev = cat["endpoints"].get(i) or {}
        try:
            models = discover_models(ep, env, transport=transport)
        except EndpointError as exc:
            cat["endpoints"][i] = {**prev, "last_attempt": stamp, "status": "error", "error": f"{exc.category}: {exc}",
                                   "stale": bool(prev.get("models"))}
            results[i] = f"error ({exc.category}: {exc})" + (" -- last known models kept, marked stale" if prev.get("models") else "")
            continue
        cat["endpoints"][i] = {"last_attempt": stamp, "last_refresh": stamp, "status": "ok", "error": None,
                               "stale": False, "models": models}
        results[i] = f"ok, {len(models)} model(s)"
    _save_catalog(cat, catalog_path)
    return results


# -- combined catalog -----------------------------------------------------------


def combined_catalog(registry_path: Path | None = None, catalog_path: Path | None = None) -> list[dict]:
    reg = load_registry(registry_path)
    cat = load_catalog(catalog_path)
    rows = []
    for eid, ep in sorted(reg["endpoints"].items()):
        enabled = ep.get("enabled", True)
        c = cat["endpoints"].get(eid) or {}
        seen = set()
        for m in c.get("models") or []:
            seen.add(m["model"])
            rows.append({"endpoint": eid, "model": m["model"], "source": "discovered", "enabled": enabled,
                         "stale": bool(c.get("stale")), "advertised_context": m.get("advertised_context")})
        for m in ep.get("manual_models") or []:
            if m not in seen:
                rows.append({"endpoint": eid, "model": m, "source": "manual", "enabled": enabled, "stale": False,
                             "advertised_context": None})
    return rows


def parse_selector(text: str) -> tuple[str, str]:
    """``model@endpoint`` (model ids never contain '@')."""
    if text.count("@") != 1:
        raise EndpointError("selector_invalid", f"{text!r}: name a model as model@endpoint (e.g. minimax-m3@litellm)")
    model, eid = text.split("@")
    if not _MODEL.fullmatch(model) or not _ID.fullmatch(eid):
        raise EndpointError("selector_invalid", f"{text!r}: name a model as model@endpoint")
    return eid, model


def model_metadata(eid: str, model: str, *, registry_path: Path | None = None, catalog_path: Path | None = None) -> tuple[dict, str]:
    """(Pi role metadata without budgets, where it came from)."""
    reg = load_registry(registry_path)
    ep = reg["endpoints"].get(eid) or {}
    explicit = (ep.get("model_metadata") or {}).get(model) or {}
    if model in pj.MODEL_PRESETS:
        base, source = dict(pj.MODEL_PRESETS[model]), "AIDO preset"
    else:
        base, source = {"model": model, **UNVERIFIED_DEFAULTS}, "conservative defaults (UNVERIFIED)"
        adv = next((r["advertised_context"] for r in combined_catalog(registry_path, catalog_path)
                    if r["endpoint"] == eid and r["model"] == model and r.get("advertised_context")), None)
        if adv:
            base["context_window"] = adv
            base["max_output_tokens"] = min(base["max_output_tokens"], max(1024, adv // 4))
            source = "advertised context length + conservative defaults (UNVERIFIED)"
    if explicit:
        base.update({k: v for k, v in explicit.items() if k != "reviewer_tools"})
        source = "operator model_metadata" + (f" over {source}" if source else "")
    base["model"] = model
    return base, source


def require_selectable(eid: str, model: str, *, registry_path: Path | None = None, catalog_path: Path | None = None) -> dict:
    reg = load_registry(registry_path)
    ep = reg["endpoints"].get(eid)
    if ep is None:
        raise EndpointError("endpoint_unknown", f"no endpoint {eid!r} (agent-endpoints --add)")
    if not ep.get("enabled", True):
        raise EndpointError("endpoint_disabled", f"endpoint {eid!r} is disabled (agent-endpoints --enable {eid})")
    rows = [r for r in combined_catalog(registry_path, catalog_path) if r["endpoint"] == eid and r["model"] == model]
    if not rows:
        raise EndpointError("model_not_in_catalog",
                            f"{model}@{eid} is not in the catalog: run agent-endpoints --refresh {eid}, or add it by hand "
                            f"with agent-endpoints --add-model {eid} {model}")
    return ep


def endpoint_block(ep: dict) -> dict:
    """The profile's ``endpoints.<id>`` block for a registry entry."""
    block = {"kind": "openai_compatible", "endpoint": dict(ep["endpoint"])}
    if ep.get("api_key_env"):
        block["api_key_env"] = ep["api_key_env"]
    if ep["endpoint"]["scheme"] == "http":
        block["allow_insecure_http"] = True
    return block


# -- role team (WS-A11) ----------------------------------------------------------


def parse_team(*, planner: str, implementer: str, reviewers: list[str], advisory: list[str] | None = None,
               tester: str | None = None) -> dict:
    """Selectors to a team: {"planner": (eid, model), "implementer": ...,
    "reviewers": [(eid, model, required), ...]} (required reviewers first)."""
    if not reviewers:
        raise EndpointError("team_invalid", "name at least one (required) reviewer")
    revs = [(*parse_selector(r), True) for r in reviewers] + [(*parse_selector(r), False) for r in advisory or []]
    if len(revs) > 4:
        raise EndpointError("team_invalid", "at most 4 reviewers")
    return {"planner": parse_selector(planner), "implementer": parse_selector(implementer), "reviewers": revs,
            "tester": parse_selector(tester) if tester else None}


def team_from_defaults(team: dict) -> dict:
    return parse_team(planner=team["planner"], implementer=team["implementer"], reviewers=list(team.get("reviewers") or []),
                      advisory=list(team.get("advisory_reviewers") or []), tester=team.get("tester"))


def team_to_defaults(team: dict) -> dict:
    sel = lambda pair: f"{pair[1]}@{pair[0]}"  # noqa: E731
    return {"planner": sel(team["planner"]), "implementer": sel(team["implementer"]),
            "reviewers": [f"{m}@{e}" for e, m, req in team["reviewers"] if req],
            "advisory_reviewers": [f"{m}@{e}" for e, m, req in team["reviewers"] if not req],
            **({"tester": sel(team["tester"])} if team.get("tester") else {})}


def apply_team(cfg: dict, team: dict, *, registry_path: Path | None = None, catalog_path: Path | None = None) -> tuple[dict, list[str]]:
    """Return a copy of the Workspace Mode profile dict ``cfg`` routed to
    ``team``, plus notes on where each role's model metadata came from. Each
    role keeps its existing budgets (and a reviewer its tools setting)."""
    import copy

    out = copy.deepcopy(cfg)
    if "workspace" not in out:
        raise EndpointError("team_needs_workspace_mode", "role teams with named endpoints exist only in Workspace Mode profiles")
    notes: list[str] = []
    endpoints: dict = {}

    def role(eid: str, model: str, *, kind: str, keep: dict | None) -> dict:
        ep = require_selectable(eid, model, registry_path=registry_path, catalog_path=catalog_path)
        endpoints[eid] = endpoint_block(ep)
        meta, source = model_metadata(eid, model, registry_path=registry_path, catalog_path=catalog_path)
        budgets = dict((keep or {}).get("budgets") or {
            "planner": pj.PLANNER_BUDGETS, "implementer": pj.IMPLEMENTER_BUDGETS}.get(kind, pj.REVIEWER_BUDGETS))
        r = {**meta, "budgets": budgets, "endpoint": eid}
        if kind == "reviewer":
            explicit = ((ep.get("model_metadata") or {}).get(model) or {}).get("reviewer_tools")
            r["tools"] = explicit or pj.REVIEWER_TOOLS.get(model) or (keep or {}).get("tools") or "read_only"
        notes.append(f"{kind} {model}@{eid}: metadata from {source}")
        return r

    out["planner"] = role(*team["planner"], kind="planner", keep=cfg.get("planner"))
    out["implementer"] = role(*team["implementer"], kind="implementer", keep=cfg.get("implementer"))
    revs = team["reviewers"]
    required_first = [r for r in revs if r[2]] + [r for r in revs if not r[2]]
    first = required_first[0]
    if not first[2]:
        raise EndpointError("team_invalid", "the first reviewer must be required")
    out["reviewer"] = role(first[0], first[1], kind="reviewer", keep=cfg.get("reviewer"))
    extra = []
    old_extra = cfg.get("additional_reviewers") or []
    for i, (eid, model, req) in enumerate(required_first[1:]):
        r = role(eid, model, kind="reviewer", keep=old_extra[i] if i < len(old_extra) else cfg.get("reviewer"))
        if not req:
            r["required"] = False
        extra.append(r)
    out["additional_reviewers"] = extra
    if not extra:
        out.pop("additional_reviewers")
    # WS-A16: the optional Tester is part of the team; a team without one turns it off.
    if team.get("tester"):
        t = role(*team["tester"], kind="tester", keep=cfg.get("tester"))
        t["budgets"] = dict((cfg.get("tester") or {}).get("budgets") or {**pj.REVIEWER_BUDGETS, "max_command_runs": 0})
        out["tester"] = t
    else:
        out.pop("tester", None)
    out["endpoints"] = endpoints
    return out, notes


def team_summary(config) -> list[str]:
    """Human lines for a loaded AgentSessionConfig's role team."""
    def name(r) -> str:
        return f"{r.model} @ {config.role_endpoint_id(r)}"

    lines = []
    if config.planner is not None:
        lines.append(f"  Planner      {name(config.planner)}   (read-only)")
    lines.append(f"  Implementer  {name(config.implementer)}")
    for i, r in enumerate(config.reviewers):
        lines.append(f"  Reviewer {i + 1}   {name(r)}   ({'required' if r.required else 'advisory'}; tools {r.tools})")
    lines.append(f"  Tester       {name(config.tester)}   (optional; creates new test files only)" if config.tester
                 else "  Tester       off (optional; enable with agent-team --tester model@endpoint)")
    lines.append("  Verifier     AIDO itself (deterministic; runs the configured tests)")
    for eid in config.used_endpoint_ids():
        a = config.endpoint_authority(eid)
        key = (config.endpoints[eid].api_key_env or "no key (placeholder)") if eid != DEFAULT_ENDPOINT_ID else "AIDO_LITELLM_API_KEY"
        lines.append(f"  endpoint {eid}: {a.scheme}://{a.host}:{a.port}{a.base_path}"
                     + ("" if a.scheme == "https" else "  NOT TLS-ENCRYPTED") + f"; key {key}")
    return lines
