"""WS-1 Workspace Mode: a designated working tree, as it is, is the workspace.

The released agent session works on the TRACKED files of a WHOLLY CLEAN
repository inside an onboarded scope. Workspace Mode keeps every part of that
pipeline (planner, implementer, AIDO verification in fresh copies, bounded
correction, independent review, the final human decision, recovery) and
changes only what the workspace is and how the session is authorized:

* **The snapshot** (:func:`observe_workspace_mode`) is every file of the
  working tree that Git does not ignore -- tracked files with their
  uncommitted changes as they are, and untracked files -- minus AIDO's
  built-in exclusions (credentials, local databases, environments, caches,
  ``.git``) and the profile's own ``workspace.exclude`` patterns. Symbolic
  links, junctions and other reparse points are never followed: such a file,
  or a file under such a directory, is excluded. No Git write happens and no
  Git operation is added: the files come from the existing read-only
  ``ls-files --stage`` and ``status --porcelain`` operations, after the same
  configuration and index gates as before (which still refuse submodules,
  unmerged entries and execution-capable Git configuration).
* **The scope** is the whole snapshot: any UTF-8 file may be changed and a new
  file may be created anywhere, except protected paths, excluded names and
  ``.git`` (:func:`create_violation`). The plan guides the work; it is not a
  file-access contract.
* **Applying** an accepted change pins every modified file to the bytes it had
  in the snapshot and creates new files only where nothing exists, under
  directories that are part of the snapshot or new (never inside an ignored or
  excluded directory such as a virtual environment). Pre-existing uncommitted
  changes are therefore kept, and a file the human changed meanwhile is never
  overwritten. The tree does not have to be clean and HEAD does not have to be
  unchanged.
* **Authorization** (:func:`check_authorization`, :func:`prompt_authorization`)
  is ONE explicit, revocable decision per workspace -- for one session or
  persistently -- naming the workspace root, the model service endpoint, the
  model identities, what is transmitted and the transport risk. Within a valid
  authorization the planner, implementer, correction and reviewer calls of a
  task need no further transmission confirmation. Any change of root,
  endpoint, models, exclusions or protections makes it stale.

What Workspace Mode does NOT change: the guard still confines the models'
file tools to AIDO's disposable copy; the implementer still has no shell and
runs only the profile's fixed test commands; commands still run
repository-controlled code, which is controlled invocation, NOT a sandbox
(see :data:`EXECUTION_NOTE`); nothing is staged, committed or pushed.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Callable

AUTH_SCHEMA = "aido-workspace-authorization.v1"
DEFAULTS_SCHEMA = "aido-workspace-defaults.v1"
EXCLUSIONS_VERSION = "ws-1.1"
DEFAULT_AUTH_DAYS = 90
SESSION_AUTH_TTL = timedelta(hours=12)

# Directory names whose whole subtree is never part of a snapshot.
EXCLUDED_DIR_NAMES: dict[str, str] = {
    ".git": "Git metadata",
    ".venv": "virtual environment",
    "venv": "virtual environment",
    ".tox": "test environment",
    ".nox": "test environment",
    "node_modules": "installed packages",
    "__pycache__": "cache",
    ".pytest_cache": "cache",
    ".mypy_cache": "cache",
    ".ruff_cache": "cache",
    ".ssh": "credentials directory",
    ".aws": "credentials directory",
    ".azure": "credentials directory",
    ".gnupg": "credentials directory",
    ".docker": "credentials directory",
    ".kube": "credentials directory",
}
# File-name patterns (matched case-insensitively against the base name).
EXCLUDED_NAME_PATTERNS: tuple[tuple[str, str], ...] = (
    (".env", "environment / credential file"),
    (".env.*", "environment / credential file"),
    ("*.env", "environment / credential file"),
    ("*.pem", "key or certificate"),
    ("*.key", "key file"),
    ("*.pfx", "key store"),
    ("*.p12", "key store"),
    ("*.jks", "key store"),
    ("*.keystore", "key store"),
    ("*.kdbx", "password database"),
    ("*.ppk", "key file"),
    ("id_rsa*", "SSH key"),
    ("id_dsa*", "SSH key"),
    ("id_ecdsa*", "SSH key"),
    ("id_ed25519*", "SSH key"),
    (".npmrc", "credential file"),
    (".pypirc", "credential file"),
    (".netrc", "credential file"),
    ("_netrc", "credential file"),
    (".git-credentials", "credential file"),
    ("credentials", "credential file"),
    ("credentials.json", "credential file"),
    ("secrets.json", "credential file"),
    ("secrets.yaml", "credential file"),
    ("secrets.yml", "credential file"),
    ("*.sqlite", "local database (may hold business data)"),
    ("*.sqlite3", "local database (may hold business data)"),
    ("*.db", "local database (may hold business data)"),
)
# Documented templates that are safe and useful to read.
ALLOWED_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")
# Interpreter / environment directories inside the workspace from which a
# command executable may run: they are always excluded from the snapshot, so a
# model can neither read nor change them through AIDO.
EXECUTABLE_DIR_NAMES = (".venv", "venv", ".tox", ".nox")
# A folder that is not a Git working tree has no commit: this fixed marker
# stands in for HEAD (equality checks still compare it; apply never binds it).
NO_GIT_HEAD = "not-a-git-folder" + "0" * 24
# Generated / tool directories a non-Git folder's profile excludes by default
# when they exist (nothing like .gitignore applies there). Shown in the
# profile's workspace.exclude, where the human can change them.
NON_GIT_DEFAULT_EXCLUDES = ("build/", "dist/", "target/", "obj/", ".next/", ".cache/", ".gradle/", ".idea/", ".vs/",
                            ".eggs/", "htmlcov/", "coverage/")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def head_label(head: str) -> str:
    return "not a Git folder" if head == NO_GIT_HEAD else head[:12]


def is_git_top_level(root: str) -> bool:
    """Whether ``root`` itself holds Git metadata (a repository or worktree top level)."""
    return os.path.exists(os.path.join(root, ".git"))

EXECUTION_NOTE = (
    "Test commands run repository-controlled code (and test code the implementer wrote) in AIDO's copy with a "
    "minimal environment and no credentials. That is controlled invocation, NOT a sandbox: such code runs as your "
    "account and is not prevented by AIDO from reading files outside the workspace or using the network."
)


CONFINED_NOTE = (
    "Test commands run in AIDO's copy at Windows LOW INTEGRITY inside a kill-on-close job: Windows refuses them "
    "writes to ordinary (Medium integrity) files, which protects your other files by default, and every process they "
    "start ends with them. This is write protection by integrity level, NOT strict folder isolation: places that "
    "accept Low-integrity writes (AppData\\LocalLow, folders labelled Low, FAT/exFAT drives) stay writable. They are "
    "NOT read-confined and NOT network-confined. The check after you accept runs the same way in your folder: it can "
    "read it, and Windows refuses writes to it while it has the ordinary Medium label."
)


WHOLE_COMPUTER_BANNER = (
    "",
    "!!! WHOLE-COMPUTER READ ACCESS !!!",
    "  The models' read tools may also read ANY file outside this workspace that your Windows account can read,",
    "  and what they read is sent to the model destinations above. Refused even so: credential, key, database",
    "  and environment file names, .ssh/.aws/... directories, Windows credential stores, browser profiles and",
    "  AIDO's own home. Writes stay confined to AIDO's copy of this workspace; nothing outside it is changed.",
    "  This is NOT administrator access and does not change any Windows permission.",
)


def external_read_policy(config) -> dict | None:
    """WS-A18: the guard's rules for reads outside the workspace, or None."""
    if config.workspace is None or config.workspace.access != "whole_computer_read":
        return None
    env = os.environ
    denied = [p for p in (
        str(aido_home()) if aido_home() else None,
        os.path.join(env.get("APPDATA", ""), "Microsoft", "Credentials") if env.get("APPDATA") else None,
        os.path.join(env.get("APPDATA", ""), "Microsoft", "Protect") if env.get("APPDATA") else None,
        os.path.join(env.get("LOCALAPPDATA", ""), "Microsoft", "Credentials") if env.get("LOCALAPPDATA") else None,
        os.path.join(env.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data") if env.get("LOCALAPPDATA") else None,
        os.path.join(env.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data") if env.get("LOCALAPPDATA") else None,
        os.path.join(env.get("APPDATA", ""), "Mozilla", "Firefox", "Profiles") if env.get("APPDATA") else None,
    ) if p]
    return {"excluded_dir_names": sorted(EXCLUDED_DIR_NAMES),
            "excluded_name_globs": [g for g, _why in EXCLUDED_NAME_PATTERNS],
            "allowed_template_suffixes": list(ALLOWED_TEMPLATE_SUFFIXES),
            "denied_prefixes": denied}


def execution_note(config) -> str:
    ws = getattr(config, "workspace", None)
    return CONFINED_NOTE if ws is not None and ws.confine_commands == "low_integrity" else EXECUTION_NOTE


class WorkspaceModeError(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def _fold(text: str) -> str:
    return text.lower() if os.name == "nt" else text


def excluded_reason(rel: str, extra: list[str] | tuple[str, ...] = ()) -> str | None:
    """Why ``rel`` (repo-relative, ``/`` separators) is never part of a
    snapshot, or None. Applies to directories in its path and to its name."""
    parts = rel.split("/")
    for part in parts[:-1]:
        reason = EXCLUDED_DIR_NAMES.get(part.lower())
        if reason is not None:
            return f"{reason} ({part}/)"
    name = parts[-1]
    low = name.lower()
    if low in EXCLUDED_DIR_NAMES:
        return EXCLUDED_DIR_NAMES[low]
    if not low.endswith(ALLOWED_TEMPLATE_SUFFIXES):
        for pattern, reason in EXCLUDED_NAME_PATTERNS:
            if fnmatch.fnmatchcase(low, pattern):
                return reason
    for pattern in extra:
        if _matches(rel, pattern):
            return f"excluded by the profile ({pattern})"
    return None


def _matches(rel: str, pattern: str) -> bool:
    r, p = _fold(rel), _fold(pattern)
    if p.endswith("/"):
        return r.startswith(p) or fnmatch.fnmatchcase(r, p + "*")
    if fnmatch.fnmatchcase(r, p):
        return True
    return "/" not in p and fnmatch.fnmatchcase(r.rsplit("/", 1)[-1], p)


def create_violation(rel: str, extra: list[str] | tuple[str, ...] = (), blocked_dirs: list[str] | tuple[str, ...] = ()) -> str | None:
    """A NEW file the implementer may not create (its scope-violation kind).
    ``blocked_dirs``: existing workspace directories the snapshot left out
    (:func:`unsnapshotted_dirs`)."""
    if any(part.lower() == ".git" for part in rel.split("/")):
        return "created_in_git_metadata"
    if excluded_reason(rel, extra) is not None:
        return "created_excluded_name"
    folded = _fold(rel)
    if any(folded.startswith(_fold(d)) for d in blocked_dirs):
        return "created_in_unsnapshotted_dir"
    return None


def unsnapshotted_dirs(root: str, files) -> list[str]:
    """Existing directories of the real workspace (``dir/``) that hold no
    snapshot file -- ignored or excluded ones such as ``.git/``, ``.venv/`` or a
    build directory. Found by walking only snapshot directories, never
    following a link. A new file may not be created inside one."""
    known = snapshot_dirs(files)
    out: list[str] = []
    for dirpath, dirnames, _filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/") + "/"
        keep = []
        for d in dirnames:
            rel = prefix + d
            if _fold(rel) in known and not os.path.islink(os.path.join(dirpath, d)):
                keep.append(d)
            else:
                out.append(rel + "/")
        dirnames[:] = keep
    return sorted(out)


def _is_plain_path(root: str, absolute: str) -> bool:
    """True when nothing between ``root`` and ``absolute`` is a reparse point:
    the canonical spelling equals the plain one."""
    try:
        return os.path.normcase(os.path.realpath(absolute)) == os.path.normcase(os.path.abspath(absolute))
    except OSError:
        return False


def observe_workspace_mode(config):
    """The Workspace Mode observation (see the module docstring)."""
    from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused, WorkspaceObservation, is_inside
    from ai_dev_orchestrator.file_editing.writer import (
        WorkspaceWriteRefusedError,
        _prove_simple_index,
        _prove_supported_git_configuration,
        _prove_worktree_root_and_head,
    )
    from ai_dev_orchestrator.workspace import (
        GitAdapterError,
        parse_ls_files_stage,
        parse_status_porcelain,
        resolve_git_executable,
        run_fixed_git_operation,
    )

    ws = config.workspace
    configured = config.workspace_path
    try:
        root = os.path.realpath(configured)
    except OSError:
        raise AgentWorkspaceRefused("workspace_unresolvable", "the workspace path cannot be resolved") from None
    if not os.path.isdir(root):
        raise AgentWorkspaceRefused("workspace_missing", "the workspace is not a directory")
    if os.path.normcase(root) != os.path.normcase(os.path.abspath(configured)):
        raise AgentWorkspaceRefused(
            "workspace_not_canonical",
            "the workspace path is not canonical (symlink, junction or different spelling); use the canonical path",
        )
    if is_inside(config.runs_root, root) or is_inside(root, config.runs_root):
        raise AgentWorkspaceRefused("runs_root_overlaps_workspace", "runs_root must be outside the workspace")
    if ws.vcs == "none":
        return _observe_plain_folder(config, root, AgentWorkspaceRefused, WorkspaceObservation)
    try:
        git = resolve_git_executable(workspace_root=root)
        _prove_worktree_root_and_head(root, git_executable=git)
        _prove_supported_git_configuration(root, git_executable=git)
        entries = parse_ls_files_stage(
            run_fixed_git_operation("ls_files_stage", git_executable=git, workspace_root=root).stdout
        )
        probe = next((e.path for e in entries if e.mode in ("100644", "100755")), None)
        if probe is not None:
            _prove_simple_index(root, probe, git_executable=git)
        # Content-reading: only after the gates above (5F2C-FU1 order).
        status = parse_status_porcelain(
            run_fixed_git_operation("status_porcelain", git_executable=git, workspace_root=root).stdout
        )
        head = run_fixed_git_operation("rev_parse_head", git_executable=git, workspace_root=root).stdout.strip()
    except WorkspaceWriteRefusedError as exc:
        detail = str(exc).replace(" Nothing was written.", "")
        raise AgentWorkspaceRefused("workspace_git_state_untrusted", detail) from None
    except GitAdapterError as exc:
        raise AgentWorkspaceRefused(
            "workspace_git_state_untrusted", f"read-only Git inspection failed ({type(exc).__name__})"
        ) from None
    if len(head) not in (40, 64) or any(ch not in "0123456789abcdef" for ch in head):
        raise AgentWorkspaceRefused("workspace_no_head", "the workspace has no resolvable HEAD commit")

    candidates: dict[str, str] = {}  # rel -> origin (tracked | untracked)
    excluded: list[tuple[str, str]] = []
    for e in entries:
        if e.mode in ("100644", "100755"):
            candidates[e.path] = "tracked"
        else:
            excluded.append((e.path, f"tracked with mode {e.mode} (symlink or submodule)"))
    modified: list[str] = []
    untracked: list[str] = []
    for record in status:
        code, rel = record[:2], record[3:]
        if code == "??":
            if rel.endswith("/"):
                excluded.append((rel, "nested repository or unreadable directory"))
                continue
            candidates.setdefault(rel, "untracked")
            untracked.append(rel)
        elif rel in candidates:
            modified.append(rel)
    files: list[str] = []
    total = 0
    for rel in sorted(candidates):
        reason = excluded_reason(rel, ws.exclude)
        if reason is not None:
            excluded.append((rel, reason))
            continue
        absolute = os.path.join(root, *rel.split("/"))
        try:
            st = os.lstat(absolute)
        except OSError:
            if candidates[rel] == "tracked":
                excluded.append((rel, "deleted in the working tree"))
            continue
        if os.path.islink(absolute) or not os.path.isfile(absolute):
            excluded.append((rel, "symbolic link or not a regular file"))
            continue
        if not _is_plain_path(root, absolute):
            excluded.append((rel, "under a symbolic link, junction or other reparse point"))
            continue
        total += st.st_size
        files.append(rel)
    if len(files) > ws.max_files:
        raise AgentWorkspaceRefused(
            "workspace_too_large", f"the workspace has {len(files)} files to copy (limit workspace.max_files {ws.max_files}); "
            "exclude generated or data directories with workspace.exclude",
        )
    if total > ws.max_total_bytes:
        raise AgentWorkspaceRefused(
            "workspace_too_large", f"the workspace holds {total} bytes to copy (limit workspace.max_total_bytes "
            f"{ws.max_total_bytes}); exclude large data files with workspace.exclude",
        )
    return WorkspaceObservation(
        root=root,
        git_executable=git,
        head=head,
        tracked=tuple(files),
        mode="workspace",
        untracked=tuple(sorted(r for r in untracked if r in set(files))),
        modified=tuple(sorted(r for r in modified if r in set(files))),
        excluded=tuple(sorted(excluded)),
        total_bytes=total,
    )


def _is_reparse(path: str) -> bool:
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return True
    return os.path.islink(path) or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _observe_plain_folder(config, root: str, refused, observation):
    """Workspace Mode on an ordinary folder (``workspace.vcs: none``): the
    snapshot is a filesystem walk. Excluded directories are pruned, links,
    junctions and other reparse points are never followed or copied, and every
    other file goes through the same exclusions as a Git snapshot. No Git
    command runs."""
    ws = config.workspace
    if is_git_top_level(root):
        raise refused("workspace_is_git", "this folder is a Git working tree; use workspace.vcs: git (the default)")
    files: list[str] = []
    excluded: list[tuple[str, str]] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.replace(os.sep, "/").split("/")
        keep = []
        for d in sorted(dirnames):
            rel = "/".join(parts + [d])
            if _is_reparse(os.path.join(dirpath, d)):
                excluded.append((rel + "/", "symbolic link, junction or other reparse point"))
            elif d.lower() in EXCLUDED_DIR_NAMES:
                excluded.append((rel + "/", EXCLUDED_DIR_NAMES[d.lower()]))
            elif any(p.endswith("/") and _matches(rel + "/", p) for p in ws.exclude):
                excluded.append((rel + "/", "excluded by the profile"))
            else:
                keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            rel = "/".join(parts + [name])
            absolute = os.path.join(dirpath, name)
            reason = excluded_reason(rel, ws.exclude)
            if reason is not None:
                excluded.append((rel, reason))
                continue
            if _is_reparse(absolute) or not os.path.isfile(absolute):
                excluded.append((rel, "symbolic link or not a regular file"))
                continue
            if not _is_plain_path(root, absolute):
                excluded.append((rel, "under a symbolic link, junction or other reparse point"))
                continue
            total += os.lstat(absolute).st_size
            files.append(rel)
            if len(files) > ws.max_files:
                raise refused("workspace_too_large", f"the folder has more than {ws.max_files} files to copy (limit "
                              "workspace.max_files); exclude generated or data directories with workspace.exclude")
    if total > ws.max_total_bytes:
        raise refused("workspace_too_large", f"the folder holds {total} bytes to copy (limit workspace.max_total_bytes "
                      f"{ws.max_total_bytes}); exclude large data files with workspace.exclude")
    files.sort()
    return observation(root=root, git_executable="", head=NO_GIT_HEAD, tracked=tuple(files), mode="workspace",
                       untracked=tuple(files), modified=(), excluded=tuple(sorted(excluded)), total_bytes=total)


def snapshot_dirs(files) -> set[str]:
    """Every directory (repo-relative, folded) that holds a snapshot file, root included as ''."""
    dirs = {""}
    for rel in files:
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add(_fold("/".join(parts[:i])))
    return dirs


def check_create_location(root: str, rel: str, files) -> None:
    """A created file may appear only under directories that are part of the
    snapshot or do not exist yet -- never inside an existing directory that the
    snapshot left out (an ignored or excluded one such as a virtual
    environment or ``.git``)."""
    from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused

    known = snapshot_dirs(files)
    parts = rel.split("/")[:-1]
    for i in range(1, len(parts) + 1):
        sub = "/".join(parts[:i])
        if os.path.lexists(os.path.join(root, *parts[:i])) and _fold(sub) not in known:
            raise AgentWorkspaceRefused(
                "create_in_unsnapshotted_dir",
                f"{rel} would be created inside {sub}/, an existing directory that is not part of the workspace "
                "snapshot (ignored or excluded); nothing applied",
            )


# -- machine defaults and per-workspace home ------------------------------------


def aido_home() -> Path | None:
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        try:
            base = str(Path.home())
        except RuntimeError:
            return None
    return Path(base) / "AIDO"


WORKSPACES_ROOT: Path | None = (aido_home() / "workspaces") if aido_home() is not None else None
DEFAULTS_PATH: Path | None = (aido_home() / "workspace-defaults.yaml") if aido_home() is not None else None


def workspace_id(root: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", Path(root).name.lower()).strip("-")[:30] or "workspace"
    digest = hashlib.sha256(os.path.normcase(os.path.abspath(root)).encode("utf-8")).hexdigest()[:10]
    return f"{slug}-{digest}"


def workspace_dir(root: str) -> Path:
    if WORKSPACES_ROOT is None:
        raise WorkspaceModeError("aido_home_unknown", "AIDO's home directory is unknown in this environment (no LOCALAPPDATA)")
    return WORKSPACES_ROOT / workspace_id(root)


def profile_path_for(root: str) -> Path:
    return workspace_dir(root) / "workspace.yaml"


def authorization_path(profile_path: Path) -> Path:
    return profile_path.with_name("authorization.json")


# -- authorization --------------------------------------------------------------


def _endpoint(config) -> dict:
    e = config.provider.endpoint
    return {"scheme": e.scheme, "host": e.host, "port": e.port, "base_path": e.base_path}


def _authority_json(a) -> dict:
    return {"scheme": a.scheme, "host": a.host, "port": a.port, "base_path": a.base_path}


def team_destinations(config) -> list[dict]:
    """WS-A10..A12: every (endpoint, model) a role of this profile may use,
    with the endpoint authority and transport, sorted."""
    roles = [config.planner, config.implementer, *config.reviewers] + ([config.tester] if config.tester else [])
    seen = {}
    for r in roles:
        eid = config.role_endpoint_id(r)
        a = config.endpoint_authority(eid)
        seen[(eid, r.model)] = {"endpoint_id": eid, "model": r.model, "endpoint": _authority_json(a),
                                "transport_tls": a.scheme == "https"}
    return [seen[k] for k in sorted(seen)]


def uses_team(config) -> bool:
    return bool(config.endpoints) or config.multi_reviewer or any(
        r.endpoint is not None for r in (config.planner, config.implementer, *config.reviewers))


def authorization_subject(config) -> dict:
    """What one workspace authorization covers. The model identities are the
    set the profile may use in any role (the reverse pairing swaps the
    implementer and the reviewer, so the set, not the assignment, is bound).
    A profile with a team (WS-A10..A12) also binds every (endpoint, model)
    destination; a released single-endpoint profile's subject is unchanged."""
    models = sorted({config.planner.model, config.implementer.model, *(r.model for r in config.reviewers),
                     *([config.tester.model] if config.tester else [])})
    extra = {}
    if config.tester is not None:
        extra["tester"] = {"endpoint_id": config.role_endpoint_id(config.tester), "model": config.tester.model,
                           "test_prefixes": config.tester_prefixes}
    if uses_team(config):
        extra = {
            **extra,
            "destinations": team_destinations(config),
            "reviewers": [{"endpoint_id": config.role_endpoint_id(r), "model": r.model, "required": r.required}
                          for r in config.reviewers],
        }
    return {
        "workspace_root": os.path.normcase(os.path.realpath(config.workspace_path)),
        "access": "recursive" if config.workspace.access == "folder" else config.workspace.access,
        "endpoint": _endpoint(config),
        "transport_tls": config.provider.endpoint.scheme == "https",
        "models": models,
        "planner_model": config.planner.model,
        "exclusions_version": EXCLUSIONS_VERSION,
        "exclude": list(config.workspace.exclude),
        "protected_paths": list(config.planning.protected_paths),
        **({"vcs": "none"} if config.workspace.vcs == "none" else {}),
        **({"confine_commands": config.workspace.confine_commands}
           if config.workspace.confine_commands != "none" else {}),
        **extra,
    }


def disclosure_lines(config, obs=None) -> list[str]:
    e = config.provider.endpoint
    tls = "" if e.scheme == "https" else "   NOT TLS-ENCRYPTED (plaintext http)"
    if uses_team(config):
        lines = ["WORKSPACE AUTHORIZATION", f"  Workspace (recursive): {config.workspace_path}", "  Model destinations:"]
        for d in team_destinations(config):
            a = d["endpoint"]
            lines.append(f"    {d['model']} @ {d['endpoint_id']}: {a['scheme']}://{a['host']}:{a['port']}{a['base_path']}"
                         + ("" if d["transport_tls"] else "   NOT TLS-ENCRYPTED (plaintext http)"))
        rv = "; ".join(f"{r.model} @ {config.role_endpoint_id(r)}" + ("" if r.required else " (advisory)") for r in config.reviewers)
        lines += [
            f"  Roles:                 planner {config.planner.model} @ {config.role_endpoint_id(config.planner)}; "
            f"implementer {config.implementer.model} @ {config.role_endpoint_id(config.implementer)}; reviewers {rv}",
            "  What is sent to each role's destination only: your task text, the plan, the list of workspace file names, and the",
        ]
    else:
        lines = [
            "WORKSPACE AUTHORIZATION",
            f"  Workspace (recursive): {config.workspace_path}",
            f"  Model service:         {e.scheme}://{e.host}:{e.port}{e.base_path}{tls}",
            f"  Models:                planner {config.planner.model}; implementer {config.implementer.model}; "
            f"reviewer {config.reviewer.model} (a task may swap implementer and reviewer)",
            "  What is sent to that service only: your task text, the plan, the list of workspace file names, and the",
        ]
    lines += [
        "  files the models choose to read -- tracked AND untracked, with your uncommitted changes -- plus diffs and",
        "  test output. Never the whole workspace at once; never to any other destination.",
    ]
    if obs is not None:
        lines.append(f"  Snapshot now: {len(obs.tracked)} files ({len(obs.untracked)} untracked, {len(obs.modified)} with "
                     f"uncommitted changes); {len(obs.excluded)} excluded and never copied (credentials, databases, "
                     "environments, caches" + (", your exclude patterns" if config.workspace.exclude else "") + ").")
    lines += [
        "  The planner and reviewer only read. The implementer reads and writes AIDO's disposable copy and runs",
        "  only the listed test commands (no shell). Nothing reaches your workspace until you accept the result.",
        "  " + execution_note(config),
        *(["  WHOLE-COMPUTER READ ACCESS: the models' read/ls tools may also read files outside this workspace "
           "that your account can read (exclusions apply); writes stay in AIDO's copy."]
          if config.workspace.access == "whole_computer_read" else []),
        "  NOT covered: any other destination or network access, Git commits or pushes, deployment, production",
        "  systems, deleting files.",
    ]
    if config.planning.protected_paths:
        lines.append("  Protected (never changed): " + ", ".join(config.planning.protected_paths))
    return lines


def _read_json(path: Path) -> tuple[dict | None, bytes | None]:
    try:
        data = path.read_bytes()
        record = json.loads(data.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None, None
    return (record if isinstance(record, dict) else None), data


def check_record(record: dict | None, config, *, now=None) -> str:
    """'valid' or why ``record`` does not authorize this workspace now."""
    from ai_dev_orchestrator.agent import run_dir as rd

    if not isinstance(record, dict) or record.get("schema") != AUTH_SCHEMA or record.get("decision") != "grant":
        return "not a valid workspace authorization"
    if record.get("subject") != authorization_subject(config):
        return ("STALE: the workspace root, model endpoints or team, exclusions, protected paths, folder type, "
                "command confinement or access mode changed "
                "since it was granted")
    try:
        expires = rd.parse_iso(record["expires_at"])
    except (KeyError, ValueError):
        return "it has no valid expiry"
    if (now or rd.utc_now()) >= expires:
        return f"it expired at {record['expires_at']}"
    return "valid"


def check_authorization(profile_path: Path, config, *, now=None) -> tuple[dict | None, str]:
    """The persistent authorization of this workspace: (record, 'valid') or (None, why)."""
    from ai_dev_orchestrator.agent.workspace import sha256_bytes

    path = authorization_path(profile_path)
    if not path.is_file():
        return None, "no persistent workspace authorization"
    record, data = _read_json(path)
    why = check_record(record, config, now=now)
    if why != "valid":
        return None, f"the persistent workspace authorization is not usable: {why}"
    record = dict(record)
    record["_sha256"] = sha256_bytes(data)
    record["_file"] = str(path)
    return record, "valid"


def _archive(path: Path, why: str) -> Path:
    from ai_dev_orchestrator.agent import run_dir as rd

    target = path.with_name(f"{path.stem}.{why}-{rd.new_run_id()}.json")
    os.replace(path, target)
    return target


def revoke_authorization(profile_path: Path) -> Path | None:
    path = authorization_path(profile_path)
    if not path.is_file():
        return None
    return _archive(path, "revoked")


def prompt_authorization(config, *, ask: Callable[[str], str], out: Callable[[str], None], obs=None,
                         profile_path: Path, allow_session: bool = True, valid_days: int = DEFAULT_AUTH_DAYS) -> dict | None:
    """ONE explicit decision (menu), plus a separate yes for plaintext http.
    Returns the authorization record (persistent ones are also written), or
    None when cancelled (nothing recorded). The caller checks the environment
    base URL against the endpoint BEFORE asking."""
    from ai_dev_orchestrator.agent import interaction as ix
    from ai_dev_orchestrator.agent import run_dir as rd
    from ai_dev_orchestrator.agent.session import account

    for line in disclosure_lines(config, obs):
        out(line)
    choices = []
    if allow_session:
        choices.append(ix.Choice("session", "authorize this workspace for this task only (expires in 12 hours)"))
    choices += [
        ix.Choice("persistent", f"authorize this workspace for {valid_days} days, until revoked (agent-workspace --revoke)"),
        ix.Choice("cancel", "do not authorize; nothing is sent and nothing is recorded"),
    ]
    picked = ix.choose(ask, out, question="\nAUTHORIZE:", choices=choices)
    if picked.key not in ("session", "persistent"):
        out("Not authorized. Nothing was sent and nothing was recorded.")
        return None
    fields: dict = {"transmission_confirmed": True}
    if config.workspace.access == "whole_computer_read":
        # WS-A18: conspicuous, separately typed, recorded.
        for line in WHOLE_COMPUTER_BANNER:
            out(line)
        typed = ask("Type whole-computer to grant it, anything else cancels: ")
        if (typed or "").strip().lower() != "whole-computer":
            out("Not authorized. Nothing was sent and nothing was recorded.")
            return None
        fields["whole_computer_read_acknowledged"] = True
    plain_hosts = sorted({d["endpoint"]["host"] for d in team_destinations(config) if not d["transport_tls"]})
    e = config.provider.endpoint
    if plain_hosts:
        plain = ix.yes_no(
            ask, out,
            question=f"\nPLAINTEXT TRANSPORT: {', '.join(plain_hosts)} "
                     f"{'is' if len(plain_hosts) == 1 else 'are'} http, NOT TLS-ENCRYPTED; workspace content is sent unencrypted.",
            yes_word="plaintext", yes_label="yes, accept sending it over plaintext http",
        )
        if plain.key != "plaintext":
            out("Not authorized. Nothing was sent and nothing was recorded.")
            return None
        fields["plaintext_acknowledged"] = True
    now = rd.utc_now()
    persistent = picked.key == "persistent"
    record = {
        "schema": AUTH_SCHEMA,
        "decision": "grant",
        "scope": "persistent" if persistent else "session",
        "subject": authorization_subject(config),
        "disclosure": disclosure_lines(config),
        "granted_at": rd.iso(now),
        "expires_at": rd.iso(now + (timedelta(days=valid_days) if persistent else SESSION_AUTH_TTL)),
        "source": "interactive",
        "answer": picked.via,
        "observed_local_account": account(),
        **fields,
    }
    if persistent:
        path = authorization_path(profile_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            _archive(path, "superseded")
        rd.write_json_once(path, record)
        out(f"Recorded: persistent workspace authorization ({path}).")
        record = dict(record)
        record["_file"] = str(path)
        from ai_dev_orchestrator.agent.workspace import sha256_bytes

        record["_sha256"] = sha256_bytes(path.read_bytes())
    else:
        out("Recorded: workspace authorization for this task only.")
    return record


# -- discovery (a workspace profile without onboarding) ---------------------------


@dataclass
class Discovery:
    python: str
    runner: str
    prefixes: list[str]
    notes: list[str]
    instruction_files: list[str]


def _venv_python(root: Path) -> Path | None:
    for d in EXECUTABLE_DIR_NAMES[:2]:
        for rel in (("Scripts", "python.exe"), ("bin", "python")):
            p = root.joinpath(d, *rel)
            if p.is_file():
                return p
    return None


def _has_pytest(python: Path) -> bool:
    env_root = python.parent.parent
    for site in (env_root / "Lib" / "site-packages", *sorted((env_root / "lib").glob("python3*/site-packages"))):
        if (site / "pytest").is_dir() or (site / "_pytest").is_dir():
            return True
    return False


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def discover(root: str, files: list[str], *, python: str | None = None) -> Discovery:
    """Offline: the project's interpreter, test runner and test locations,
    from the files alone (nothing is executed)."""
    r = Path(root)
    notes: list[str] = []
    if python:
        exe = Path(python)
        if not exe.is_file():
            raise WorkspaceModeError("python_missing", f"--python {python!r} does not exist")
    else:
        exe = _venv_python(r)
        if exe is None:
            raise WorkspaceModeError(
                "python_not_found",
                "no project interpreter found (.venv or venv in the workspace); pass --python <absolute path to the "
                "project's python.exe> once (it is kept in the workspace profile)",
            )
    lower = {f.lower() for f in files}
    pyproject = _text(r / "pyproject.toml")
    ini_pytest = ("[tool.pytest" in pyproject or "pytest.ini" in lower or "[tool:pytest]" in _text(r / "setup.cfg")
                  or "[pytest]" in _text(r / "tox.ini") or any(f.endswith("conftest.py") for f in lower))
    tests = [f for f in files if f.endswith(".py") and (f.rsplit("/", 1)[-1].startswith("test_") or f.endswith("_test.py"))]
    if not tests:
        raise WorkspaceModeError("tests_not_found", "no Python test files (test_*.py / *_test.py) found in the workspace")
    if ini_pytest or _has_pytest(exe):
        runner = "pytest"
        if not _has_pytest(exe):
            notes.append("pytest is configured but was not found in the interpreter's site-packages")
    else:
        runner = "unittest"
    tops = sorted({t.split("/")[0] + "/" if "/" in t else t for t in tests})
    if "tests/" in tops:
        prefixes = ["tests/"] + [t for t in tops if t != "tests/"]
    else:
        prefixes = tops
    prefixes = prefixes[:10]
    if runner == "pytest" and (r / "src").is_dir() and "pythonpath" not in pyproject and "pythonpath" not in _text(r / "pytest.ini"):
        notes.append("src layout without a pytest pythonpath: AIDO adds -o pythonpath=src so tests import the copy's src/")
    instructions = [f for f in files if f.lower() in ("claude.md", "agents.md", ".github/copilot-instructions.md")]
    return Discovery(str(exe), runner, prefixes, notes, instructions)


def build_profile(root: str, defaults: dict, discovery: Discovery, *, runs_root: str) -> dict:
    """A schema v3 planning profile in Workspace Mode, from machine defaults
    (models, endpoint, harness) and the discovery."""
    from ai_dev_orchestrator.agent import projects as pj

    py = discovery.python
    timeout = 1800
    if discovery.runner == "pytest":
        base = ["-B", "-E", "-s", "-m", "pytest", "-p", "no:cacheprovider"]
        if any(n.startswith("src layout") for n in discovery.notes):
            base += ["-o", "pythonpath=src"]
        tests = {"executable": py, "args": list(base), "timeout_seconds": timeout, "max_output_bytes": 262144,
                 "description": "run the project's whole pytest suite (AIDO's verification when a task names no targets)"}
        one = {"executable": py, "args": list(base), "timeout_seconds": timeout, "max_output_bytes": 262144,
               "description": "run selected pytest files or tests, e.g. " + discovery.prefixes[0].rstrip("/") + "/test_x.py::test_y",
               "parameters": {"kind": "pytest_node", "prefixes": list(discovery.prefixes), "max_args": 10, "min_args": 1,
                              "allowed_flags": ["-x", "-v", "--tb=short"]}}
    else:
        d = discovery.prefixes[0].rstrip("/") if discovery.prefixes[0].endswith("/") else "."
        tests = {"executable": py, "args": ["-B", "-E", "-s", "-m", "unittest", "discover", "-s", d, "-t", "."],
                 "timeout_seconds": timeout, "max_output_bytes": 262144, "description": f"run the whole unittest suite under {d}/"}
        mod = [p.rstrip("/").replace("/", ".") + "." for p in discovery.prefixes if p.endswith("/")] or [d + "."]
        one = {"executable": py, "args": ["-B", "-E", "-s", "-m", "unittest"], "timeout_seconds": timeout,
               "max_output_bytes": 262144, "description": "run selected unittest modules/classes/tests",
               "parameters": {"kind": "python_module", "prefixes": mod, "max_args": 10, "min_args": 1, "allowed_flags": ["-v", "-f"]}}
    planner, implementer, reviewer = defaults["planner"], defaults["implementer"], defaults["reviewer"]
    cfg = {
        "schema": "aido-agent-session-config.v3",
        "workspace_path": root,
        "runs_root": runs_root,
        "editable_paths": [],
        "workspace": {"exclude": list(defaults.get("exclude") or [])}
        if is_git_top_level(root) else
        {"exclude": list(dict.fromkeys([*(defaults.get("exclude") or []),
                                         *(p for p in NON_GIT_DEFAULT_EXCLUDES if os.path.isdir(os.path.join(root, p)))])),
         "vcs": "none"},
        "commands": {"tests": tests, "test_one": one},
        "verification": {"command": "tests"},
        "harness": {"kind": "pi", "node_executable": defaults["harness"]["node_executable"],
                    "pi_cli_js": defaults["harness"]["pi_cli_js"]},
        "provider": {"kind": "litellm", "endpoint": dict(defaults["endpoint"])},
        "implementer": {**pj.MODEL_PRESETS[implementer], "budgets": dict(pj.IMPLEMENTER_BUDGETS)},
        "reviewer": {**pj.MODEL_PRESETS[reviewer], "tools": pj.REVIEWER_TOOLS.get(reviewer, "read_only"),
                     "budgets": dict(pj.REVIEWER_BUDGETS)},
        "planner": {**pj.MODEL_PRESETS[planner], "budgets": dict(pj.PLANNER_BUDGETS)},
        "planning": {"verify_with": "test_one", "mandatory_targets": [],
                     "protected_paths": list(dict.fromkeys(discovery.instruction_files))},
        "correction": {"max_rounds": 2, "on_review": "auto"},
    }
    if defaults["harness"].get("tools_bin_dir"):
        cfg["harness"]["tools_bin_dir"] = defaults["harness"]["tools_bin_dir"]
    if defaults["endpoint"]["scheme"] == "http":
        cfg["provider"]["allow_insecure_http"] = True
    if defaults.get("team"):
        # WS-A11: the machine default team (agent-team) routes each role to a
        # model@endpoint of the endpoint registry.
        from ai_dev_orchestrator.agent import endpoints as ep

        cfg, _notes = ep.apply_team(cfg, ep.team_from_defaults(defaults["team"]))
    return cfg


PROFILE_HEADER = """\
# AIDO workspace profile (Workspace Mode, WS-1) for {root}
# Written by AIDO from what it discovered; edit freely (validated on every use). Changing the models,
# the endpoint, workspace.exclude or planning.protected_paths makes the workspace authorization stale.
# workspace.exclude: extra glob patterns never copied, read by a model or changed (e.g. 'data/', '*.csv').
# planning.protected_paths: files/dirs no task may change. commands: the test commands AIDO may run.
# No credential and no base URL here: AIDO_LITELLM_BASE_URL / AIDO_LITELLM_API_KEY stay in the environment.
"""


def load_defaults(path: Path | None = None) -> dict:
    import yaml

    p = path or DEFAULTS_PATH
    if p is None or not p.is_file():
        raise WorkspaceModeError(
            "workspace_defaults_missing",
            "no workspace defaults yet: run once 'ai-dev-orchestrator agent-workspace --setup --from-project <project>' "
            "(copies the endpoint, models and harness of an existing project) or '--setup --endpoint scheme://host:port/base'",
        )
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise WorkspaceModeError("workspace_defaults_invalid", f"{p} is not readable YAML ({type(exc).__name__})") from None
    if not isinstance(data, dict) or data.get("schema") != DEFAULTS_SCHEMA:
        raise WorkspaceModeError("workspace_defaults_invalid", f"{p} is not an {DEFAULTS_SCHEMA} file")
    return data


def list_files_for_discovery(root: str, limit: int = 50000) -> list[str]:
    """Repo-relative files for DISCOVERY only (test layout, instruction files):
    a filesystem walk that skips excluded directories and never follows links.
    The session snapshot itself comes from Git (observe_workspace_mode)."""
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.replace(os.sep, "/").split("/")
        dirnames[:] = [d for d in dirnames if d.lower() not in EXCLUDED_DIR_NAMES
                       and not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            out.append("/".join(parts + [name]))
            if len(out) >= limit:
                return sorted(out)
    return sorted(out)


def _snapshot_files(root: str, defaults: dict, *, runs_root: str) -> list[str]:
    """The Git-visible snapshot (as a session would copy it), for discovery:
    observed with a provisional profile whose commands are never run. Falls
    back to a filesystem walk when the folder is not a usable Git workspace,
    so the human gets the real refusal from the check that follows."""
    import sys

    from ai_dev_orchestrator.agent.config import AgentSessionConfig
    from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused

    provisional = Discovery(python=sys.executable, runner="pytest", prefixes=["tests/"], notes=[], instruction_files=[])
    try:
        config = AgentSessionConfig.model_validate(build_profile(root, defaults, provisional, runs_root=runs_root))
        return list(observe_workspace_mode(config).tracked)
    except (AgentWorkspaceRefused, ValueError):
        return list_files_for_discovery(root)


def ensure_profile(root: str, *, python: str | None = None, out: Callable[[str], None] = lambda _l: None,
                   defaults_path: Path | None = None, exclude: list[str] | None = None,
                   mandatory_targets: list[str] | None = None, confine: bool = False) -> Path:
    """The workspace's profile, created from the machine defaults and an
    offline discovery when it does not exist yet (an existing one is never
    rewritten: it may carry the human's own edits)."""
    import yaml

    from ai_dev_orchestrator.agent.config import AgentSessionConfig

    path = profile_path_for(root)
    if path.is_file():
        if python or exclude or mandatory_targets or confine:
            out(f"(the workspace profile already exists; --python/--exclude/--mandatory-test are ignored: edit {path} to change it)")
        return path
    defaults = dict(load_defaults(defaults_path))
    if exclude:
        defaults["exclude"] = list(dict.fromkeys([*(defaults.get("exclude") or []), *exclude]))
    found = discover(root, _snapshot_files(root, defaults, runs_root=str(path.parent / "runs")), python=python)
    cfg = build_profile(root, defaults, found, runs_root=str(path.parent / "runs"))
    if mandatory_targets:
        cfg["planning"]["mandatory_targets"] = list(dict.fromkeys(mandatory_targets))
    if confine:
        cfg["workspace"]["confine_commands"] = "low_integrity"
    body = (PROFILE_HEADER.format(root=root) + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)).encode("utf-8")
    try:
        AgentSessionConfig.model_validate(yaml.safe_load(body.decode("utf-8")))
    except Exception as exc:  # noqa: BLE001 - report, write nothing
        raise WorkspaceModeError("profile_invalid", f"the discovered workspace profile is not valid: {exc}") from None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".workspace.yaml.new")
    tmp.write_bytes(body)
    os.replace(tmp, path)
    out(f"Workspace profile created: {path}")
    out(f"  interpreter {found.python}; {found.runner}; tests under {', '.join(found.prefixes)}")
    for note in found.notes:
        out(f"  note: {note}")
    if found.instruction_files:
        out(f"  protected by default (repository instructions): {', '.join(found.instruction_files)}")
    return path


def write_defaults(*, endpoint: dict, planner: str, implementer: str, reviewer: str, harness: dict,
                   path: Path | None = None, force: bool = False) -> Path:
    import yaml

    from ai_dev_orchestrator.agent import projects as pj

    p = path or DEFAULTS_PATH
    if p is None:
        raise WorkspaceModeError("aido_home_unknown", "AIDO's home directory is unknown in this environment")
    for label, model in (("planner", planner), ("implementer", implementer), ("reviewer", reviewer)):
        if model not in pj.MODEL_PRESETS:
            raise WorkspaceModeError("model_unknown", f"{label} must be one of {', '.join(pj.MODEL_PRESETS)}")
    if implementer == reviewer:
        raise WorkspaceModeError("models_invalid", "the implementer and the reviewer must be different models")
    for key in ("node_executable", "pi_cli_js"):
        if not harness.get(key) or not Path(harness[key]).is_file():
            raise WorkspaceModeError("harness_missing", f"harness {key} was not found; pass it explicitly")
    if p.exists() and not force:
        raise WorkspaceModeError("defaults_exist", f"{p} already exists (use --force to replace it)")
    data = {"schema": DEFAULTS_SCHEMA, "endpoint": endpoint, "planner": planner, "implementer": implementer,
            "reviewer": reviewer, "harness": {k: v for k, v in harness.items() if v}, "exclude": []}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# AIDO Workspace Mode machine defaults (models, endpoint authority, harness). No credential here.\n"
                 + yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return p
