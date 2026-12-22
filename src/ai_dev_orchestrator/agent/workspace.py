"""Workspace state for an agent session (P1-AGENT-1).

The agent never works in the operator's repository. AIDO:

1. proves the configured repository is a wholly clean, supported Git workspace
   at a bound HEAD, with the accepted 5F2C **read-only** Git gates (no Git
   operation is added to the fixed set);
2. copies every tracked file twice into the run directory: ``baseline/``
   (AIDO's pristine reference, never given to the agent) and ``workspace/``
   (the session copy the agent edits and the commands run in);
3. after the agent, compares ``workspace/`` with the baseline manifest: changes
   to editable files form the proposed change; a change, deletion or mode
   difference of any other tracked file is a **scope violation** that fails the
   session closed; new untracked files in the session copy are reported and
   never applied (the candidate is the editable post-images only). In a
   verification or review copy, any new file outside the ignored test caches
   makes the copy inconsistent (:func:`check_copy`);
4. only after an explicit human acceptance, applies the exact post-images to
   the real repository, each one bound to its pre-image SHA-256 and to the
   unchanged HEAD of a still wholly clean tree. Nothing is staged, committed or
   pushed.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from ai_dev_orchestrator.agent.config import AgentSessionConfig


class AgentWorkspaceRefused(Exception):
    """The workspace is not in a state an agent session may start from or apply to."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_inside(candidate: str, root: str) -> bool:
    """Whether ``candidate`` is at or under ``root`` (canonical, case-folded).

    An error while resolving returns True ("cannot prove separation")."""
    try:
        c = os.path.normcase(os.path.realpath(candidate))
        r = os.path.normcase(os.path.realpath(root))
    except OSError:
        return True
    return c == r or c.startswith(r.rstrip("\\/") + os.sep)


@dataclass(frozen=True)
class WorkspaceObservation:
    """``tracked``: the files a session copies (the tracked files of a clean
    repository; in WS-1 Workspace Mode every snapshot file, tracked or not)."""

    root: str
    git_executable: str
    head: str
    tracked: tuple[str, ...]
    mode: str = "controlled"
    untracked: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()
    excluded: tuple[tuple[str, str], ...] = ()
    total_bytes: int = 0


def observe_workspace(config: AgentSessionConfig) -> WorkspaceObservation:
    """Prove a wholly clean, supported workspace and list its tracked files.

    The accepted 5F2C read-only gates run in their one safe order: worktree
    root and HEAD, configuration gate, then the index (listed once here, then
    proven simple), then whole-tree cleanliness. Editable entries are resolved
    separately (:func:`resolve_editable`).

    WS-1: a Workspace Mode config is observed by
    :func:`ai_dev_orchestrator.agent.workspace_mode.observe_workspace_mode`
    instead (the working tree as it is; no clean-tree gate)."""
    if getattr(config, "workspace", None) is not None:
        from ai_dev_orchestrator.agent.workspace_mode import observe_workspace_mode

        return observe_workspace_mode(config)
    from ai_dev_orchestrator.file_editing.writer import (
        WorkspaceWriteRefusedError,
        _prove_clean_worktree,
        _prove_simple_index,
        _prove_supported_git_configuration,
        _prove_worktree_root_and_head,
    )
    from ai_dev_orchestrator.workspace import (
        GitAdapterError,
        parse_ls_files_stage,
        resolve_git_executable,
        run_fixed_git_operation,
    )

    configured = config.workspace_path
    try:
        root = os.path.realpath(configured)
    except OSError:
        raise AgentWorkspaceRefused("workspace_unresolvable", "the workspace path cannot be resolved") from None
    if not os.path.isdir(root):
        raise AgentWorkspaceRefused("workspace_missing", "the configured workspace is not a directory")
    if os.path.normcase(root) != os.path.normcase(os.path.abspath(configured)):
        raise AgentWorkspaceRefused(
            "workspace_not_canonical",
            "the configured workspace path is not canonical (symlink, junction or "
            "different spelling); configure the canonical path",
        )
    if is_inside(config.runs_root, root) or is_inside(root, config.runs_root):
        raise AgentWorkspaceRefused("runs_root_overlaps_workspace", "runs_root must be outside the workspace")
    try:
        git = resolve_git_executable(workspace_root=root)
        # The writer preflight's gates in their safe order (5F2C-FU1): metadata,
        # config gate, index, and only then working-tree content. The index
        # gate needs one tracked path; the first listed entry serves, and the
        # rows below prove every tracked path is an ordinary stage-0 file.
        _prove_worktree_root_and_head(root, git_executable=git)
        _prove_supported_git_configuration(root, git_executable=git)
        entries = parse_ls_files_stage(
            run_fixed_git_operation("ls_files_stage", git_executable=git, workspace_root=root).stdout
        )
        probe = next((e.path for e in entries if e.mode in ("100644", "100755")), None)
        if probe is None:
            raise AgentWorkspaceRefused("workspace_empty", "the repository tracks no ordinary file")
        _prove_simple_index(root, probe, git_executable=git)
        _prove_clean_worktree(root, git_executable=git)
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
    tracked: list[str] = []
    for entry in entries:
        if entry.mode not in ("100644", "100755"):
            raise AgentWorkspaceRefused(
                "workspace_unsupported_entry",
                f"tracked entry with mode {entry.mode} (symlink/gitlink) is not supported",
            )
        tracked.append(entry.path)
    return WorkspaceObservation(root=root, git_executable=git, head=head, tracked=tuple(sorted(tracked)))


def under(rel: str, entry: str) -> bool:
    """Whether repo-relative ``rel`` is named by a scope ``entry`` (``dir/`` or
    exact). The entry ``""`` (WS-1 Workspace Mode only, never from a config
    file) names the whole workspace."""
    if entry == "":
        return True
    return rel.startswith(entry) if entry.endswith("/") else rel == entry


def _name_key(rel: str) -> str:
    """``rel`` as Windows names it: case-insensitive, and the trailing dots and
    spaces of a component do not count. Unchanged on other systems."""
    if os.name != "nt":
        return rel.rstrip("/")
    return "/".join(part.rstrip(" .") for part in rel.rstrip("/").split("/")).lower()


def is_protected(rel: str, protected: Iterable[str]) -> bool:
    """Whether ``rel`` (a file or a ``dir/`` entry) is, or is under, a protected
    entry (schema v3 ``planning.protected_paths``), however it is spelled."""
    key = _name_key(rel)
    return any(key == e or key.startswith(e + "/") for e in map(_name_key, protected))


def contains_protected(rel_dir: str, protected: Iterable[str]) -> bool:
    """Whether a ``dir/`` entry has a protected entry somewhere under it."""
    key = _name_key(rel_dir) + "/"
    return rel_dir.endswith("/") and any(_name_key(e).startswith(key) for e in protected)


def unprotected_create_paths(config: AgentSessionConfig) -> list[str]:
    """The create scope without entries that are themselves protected. A
    directory that merely contains a protected path stays; creations in the
    protected part are refused by :func:`detect_changes`."""
    return [p for p in config.create_paths if not is_protected(p, config.protected_paths)]


@dataclass(frozen=True)
class EditableScope:
    """The exact editable files a configured scope names at one HEAD."""

    paths: tuple[str, ...]
    baseline: dict
    excluded_not_utf8: tuple[str, ...] = ()
    excluded_protected: tuple[str, ...] = ()


def resolve_editable(obs: WorkspaceObservation, scope: list[str], protected: Iterable[str] = ()) -> EditableScope:
    """Expand the configured editable scope into exact tracked files.

    An exact entry must be a tracked UTF-8 file (else refused, as before). A
    ``dir/`` entry (config v2) names every tracked file under it at this HEAD;
    non-UTF-8 files under it are excluded and listed, never silently editable.
    A ``protected`` file (config v3) is excluded and listed whichever entry names it.
    The plan records the exact result, so the human approves exact files."""
    tracked = set(obs.tracked)
    chosen: list[str] = []
    excluded: list[str] = []
    locked: list[str] = []
    for entry in scope:
        if entry.endswith("/"):
            matches = [p for p in obs.tracked if p.startswith(entry)]
            if not matches:
                raise AgentWorkspaceRefused("editable_dir_empty", f"editable directory {entry!r} has no tracked file")
            for rel in matches:
                if rel in chosen or rel in excluded or rel in locked:
                    continue
                if is_protected(rel, protected):
                    locked.append(rel)
                elif _is_utf8(Path(obs.root, rel).read_bytes()):
                    chosen.append(rel)
                else:
                    excluded.append(rel)
        else:
            if entry not in tracked:
                raise AgentWorkspaceRefused("editable_not_tracked", f"editable path {entry!r} is not an exact tracked file")
            if is_protected(entry, protected):
                if entry not in locked:
                    locked.append(entry)
                continue
            if not _is_utf8(Path(obs.root, entry).read_bytes()):
                raise AgentWorkspaceRefused("editable_not_utf8", f"editable file {entry!r} is not UTF-8 text")
            if entry not in chosen:
                chosen.append(entry)
    baseline = {}
    for rel in chosen:
        data = Path(obs.root, rel).read_bytes()
        baseline[rel] = {"sha256": sha256_bytes(data), "size": len(data)}
    return EditableScope(tuple(chosen), baseline, tuple(sorted(excluded)), tuple(sorted(locked)))


def workspace_scope(obs: WorkspaceObservation, protected: Iterable[str] = ()) -> EditableScope:
    """WS-1: every snapshot file is editable, except protected files (listed)
    and files that are not UTF-8 text (listed; binary files can be read and
    are copied, but a change to one is a scope violation)."""
    chosen: list[str] = []
    excluded: list[str] = []
    locked: list[str] = []
    baseline = {}
    for rel in obs.tracked:
        if is_protected(rel, protected):
            locked.append(rel)
            continue
        try:
            data = Path(obs.root, *rel.split("/")).read_bytes()
        except OSError as exc:
            raise AgentWorkspaceRefused(
                "workspace_file_unreadable",
                f"{rel} cannot be read ({type(exc).__name__}; locked by another program?); close it or exclude it "
                "with workspace.exclude",
            ) from None
        if _is_utf8(data):
            chosen.append(rel)
            baseline[rel] = {"sha256": sha256_bytes(data), "size": len(data)}
        else:
            excluded.append(rel)
    return EditableScope(tuple(chosen), baseline, tuple(excluded), tuple(locked))


def config_scope(obs: WorkspaceObservation, config: AgentSessionConfig) -> EditableScope:
    """The editable files a config authorizes at this observation."""
    if config.workspace is not None:
        return workspace_scope(obs, config.protected_paths)
    return resolve_editable(obs, list(config.editable_paths), config.protected_paths)


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def read_editable_baseline(obs: WorkspaceObservation, editable: list[str]) -> dict[str, dict]:
    """SHA-256 and size of each editable file; each must be UTF-8 text."""
    return resolve_editable(obs, editable).baseline


def tracked_in_create_scope(obs_tracked, create_paths: list[str]) -> list[str]:
    return sorted(p for p in obs_tracked if any(under(p, e) for e in create_paths))


def copy_tracked_files(obs: WorkspaceObservation, destinations: list[Path]) -> dict[str, dict]:
    """Copy every tracked file into each destination; return the manifest."""
    manifest: dict[str, dict] = {}
    for rel in obs.tracked:
        source = Path(obs.root, *rel.split("/"))
        if source.is_symlink():
            # WS-1: never follow a link that appeared after the observation.
            raise AgentWorkspaceRefused("workspace_changed_during_copy", f"{rel} became a symbolic link while it was copied")
        data = source.read_bytes()
        manifest[rel] = {"sha256": sha256_bytes(data), "size": len(data)}
        for dest in destinations:
            target = dest.joinpath(*rel.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    return manifest


_IGNORED_DIR_NAMES = {"__pycache__", ".pytest_cache"}


@dataclass
class FileChange:
    """One candidate file. ``kind`` is ``modify`` (an editable tracked file) or
    ``create`` (P1-DAILY-1: a new file in the create scope; ``pre_sha256`` is
    None and ``pre_size`` 0). Records written before P1-DAILY-1 carry no kind
    and are modifications."""

    path: str
    pre_sha256: str | None
    post_sha256: str
    pre_size: int
    post_size: int
    added_lines: int = 0
    removed_lines: int = 0
    kind: str = "modify"

    def to_json(self) -> dict:
        data = dict(self.__dict__)
        if self.kind == "modify":
            data.pop("kind")  # byte-compatible with released records
        return data


@dataclass
class ChangeSet:
    changes: list[FileChange] = field(default_factory=list)
    scope_violations: list[dict] = field(default_factory=list)
    untracked_new_files: list[str] = field(default_factory=list)
    ignored_cache_files: int = 0
    diff_text: str = ""
    # P1-DAILY-1: new files inside the create scope whose final bytes are NOT
    # what the implementer's own successful write/edit left (generated by a
    # command, or changed by one after the agent wrote it): reported, never
    # applied. ``changed_after_agent_write`` (R-DAILY-1) is the subset the
    # implementer did write successfully before something changed it.
    generated_in_create_scope: list[str] = field(default_factory=list)
    changed_after_agent_write: list[str] = field(default_factory=list)

    @property
    def changed_paths(self) -> list[str]:
        return [c.path for c in self.changes]

    def to_json(self) -> dict:
        data = {
            "changes": [c.to_json() for c in self.changes],
            "scope_violations": self.scope_violations,
            "untracked_new_files": self.untracked_new_files,
            "ignored_cache_files": self.ignored_cache_files,
            "diff_sha256": sha256_bytes(self.diff_text.encode("utf-8")),
        }
        if any(c.kind == "create" for c in self.changes) or self.generated_in_create_scope:
            data["created_files"] = [c.path for c in self.changes if c.kind == "create"]
            data["generated_in_create_scope"] = self.generated_in_create_scope
        if self.changed_after_agent_write:
            data["changed_after_agent_write"] = self.changed_after_agent_write
        return data


def _creatable_name(rel: str) -> bool:
    parts = rel.split("/")
    return not rel.endswith(".pyc") and not any(p in _IGNORED_DIR_NAMES for p in parts)


def detect_changes(
    session_root: Path,
    baseline_root: Path,
    manifest: dict[str, dict],
    editable: list[str],
    *,
    create_paths: list[str] | None = None,
    agent_written: dict[str, str] | None = None,
    max_created_files: int = 0,
    max_created_file_bytes: int = 0,
    protected: Iterable[str] = (),
    create_check=None,
) -> ChangeSet:
    """Compare the session copy with the baseline manifest.

    A new file becomes a ``create`` candidate change only when it is inside
    ``create_paths`` AND its final bytes are exactly what the implementer's own
    last successful write/edit left (``agent_written``: path -> SHA-256, from
    the guard's ``write_result`` audit; it can only NARROW what is applied,
    never widen the configured scope). An allowed but failed write, or a
    command that generated or later changed the file, does not qualify
    (R-DAILY-1). Other new files stay reported and are never applied. Too many or too large created files, or a created
    file that is not UTF-8, are scope violations. So is a file the implementer
    created at a ``protected`` path (config v3), even inside ``create_paths``."""
    result = ChangeSet()
    editable_set = set(editable)
    create_paths = create_paths or []
    written = {_fold(p): digest for p, digest in (agent_written or {}).items()}
    diffs: list[tuple[str, str]] = []
    created: list[tuple[str, str, FileChange]] = []
    for rel, meta in sorted(manifest.items()):
        path = session_root.joinpath(*rel.split("/"))
        if not path.is_file():
            result.scope_violations.append({"path": rel, "kind": "deleted"})
            continue
        data = path.read_bytes()
        digest = sha256_bytes(data)
        if digest == meta["sha256"]:
            continue
        if rel not in editable_set:
            result.scope_violations.append({"path": rel, "kind": "modified_non_editable"})
            continue
        pre = baseline_root.joinpath(*rel.split("/")).read_bytes()
        try:
            rendered, added, removed = file_diff(rel, pre, data)
        except UnicodeDecodeError:
            result.scope_violations.append({"path": rel, "kind": "editable_not_utf8_after_session"})
            continue
        diffs.append((rel, rendered))
        result.changes.append(
            FileChange(rel, meta["sha256"], digest, meta["size"], len(data), added, removed)
        )
    known = set(manifest)
    for dirpath, dirnames, filenames in os.walk(session_root):
        rel_dir = os.path.relpath(dirpath, session_root)
        parts = [] if rel_dir == "." else rel_dir.replace(os.sep, "/").split("/")
        if any(p in _IGNORED_DIR_NAMES for p in parts):
            result.ignored_cache_files += len(filenames)
            continue
        for name in filenames:
            rel = "/".join(parts + [name])
            if rel in known:
                continue
            if name.endswith(".pyc"):
                result.ignored_cache_files += 1
                continue
            if create_paths and any(under(rel, e) for e in create_paths) and _creatable_name(rel):
                data = Path(dirpath, name).read_bytes()
                agent_digest = written.get(_fold(rel))
                if agent_digest is not None and is_protected(rel, protected):
                    result.scope_violations.append({"path": rel, "kind": "created_in_protected_path"})
                    continue
                # WS-1: never .git, never an excluded (credential, database,
                # environment, cache) name, wherever it is created.
                forbidden = create_check(rel) if (create_check is not None and agent_digest is not None) else None
                if forbidden is not None:
                    result.scope_violations.append({"path": rel, "kind": forbidden})
                    continue
                if agent_digest != sha256_bytes(data):
                    result.generated_in_create_scope.append(rel)
                    result.untracked_new_files.append(rel)
                    if agent_digest is not None:
                        result.changed_after_agent_write.append(rel)
                    continue
                if len(data) > max_created_file_bytes:
                    result.scope_violations.append({"path": rel, "kind": "created_file_too_large", "size": len(data)})
                    continue
                try:
                    rendered, added, removed = file_diff(rel, b"", data, kind="create")
                except UnicodeDecodeError:
                    result.scope_violations.append({"path": rel, "kind": "created_not_utf8"})
                    continue
                created.append((rel, rendered, FileChange(rel, None, sha256_bytes(data), 0, len(data), added, removed, "create")))
                continue
            result.untracked_new_files.append(rel)
    if len(created) > max_created_files:
        result.scope_violations.append({"path": "(create scope)", "kind": "too_many_created_files", "count": len(created)})
    else:
        for rel, rendered, change in created:
            diffs.append((rel, rendered))
            result.changes.append(change)
    result.changes.sort(key=lambda c: c.path)
    result.untracked_new_files.sort()
    result.generated_in_create_scope.sort()
    result.changed_after_agent_write.sort()
    result.diff_text = "".join(text for _rel, text in sorted(diffs))
    return result


def _fold(rel: str) -> str:
    return rel.lower() if os.name == "nt" else rel


def file_diff(rel: str, pre: bytes, post: bytes, *, kind: str = "modify") -> tuple[str, int, int]:
    """The unified diff of one candidate file, exactly as the session renders it.

    A ``create`` renders from ``/dev/null`` (an empty new file renders its two
    header lines only). Raises UnicodeDecodeError for non-UTF-8 content. Used
    both to build the proposal and to re-derive it from bytes when checking a
    recorded diff."""
    pre_text = pre.decode("utf-8")
    post_text = post.decode("utf-8")
    fromfile = "/dev/null" if kind == "create" else f"a/{rel}"
    lines = list(
        difflib.unified_diff(
            pre_text.splitlines(keepends=True),
            post_text.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=f"b/{rel}",
        )
    )
    if kind == "create" and not lines:
        lines = [f"--- {fromfile}\n", f"+++ b/{rel}\n"]
    rendered = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)
    added = sum(1 for l in lines if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in lines if l.startswith("-") and not l.startswith("---"))
    return rendered, added, removed


def materialize_candidate(
    dest: Path, baseline_root: Path, manifest: dict[str, dict], post_images: dict[str, bytes]
) -> None:
    """Build a fresh copy: every tracked baseline file, with the candidate's
    post-images overlaid, plus the candidate's created files. Every baseline
    byte is checked against the manifest first, so the copy is exactly
    "baseline + candidate" by construction."""
    if dest.exists():
        raise AgentWorkspaceRefused("copy_exists", f"{dest.name} already exists; a verification copy is never reused")
    for rel, meta in manifest.items():
        if rel in post_images:
            data = post_images[rel]
        else:
            data = baseline_root.joinpath(*rel.split("/")).read_bytes()
            if sha256_bytes(data) != meta["sha256"]:
                raise AgentWorkspaceRefused(
                    "baseline_changed", f"the run's baseline copy of {rel} no longer matches its manifest"
                )
        target = dest.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for rel, data in post_images.items():
        if rel in manifest:
            continue
        target = dest.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as handle:
            handle.write(data)


def check_copy(copy_root: Path, manifest: dict[str, dict], post_images: dict[str, bytes]) -> dict:
    """Compare a verification/review copy with "baseline + candidate".

    Returns the tracked files whose bytes differ (or are gone), the new files
    outside the ignored caches (``__pycache__/``, ``.pytest_cache/``, ``*.pyc``),
    and the number of ignored cache files.

    ``consistent`` is true only when no tracked file differs AND no unexpected
    new file exists (P1-AGENT-2 closure): a copy that gained a non-cache file is
    no longer exactly "baseline + candidate", so its verification or review is
    not evidence for the candidate. No policy authorizes generated files, so
    every one refuses; the ignored caches stay allowed. Nothing in the copy is
    ever applied either way."""
    expected = {
        rel: sha256_bytes(post_images[rel]) if rel in post_images else meta["sha256"]
        for rel, meta in manifest.items()
    }
    # P1-DAILY-1: the candidate's created files are part of "baseline + candidate".
    expected.update({rel: sha256_bytes(data) for rel, data in post_images.items() if rel not in manifest})
    mutated: list[dict] = []
    for rel, digest in sorted(expected.items()):
        path = copy_root.joinpath(*rel.split("/"))
        if not path.is_file():
            mutated.append({"path": rel, "kind": "deleted"})
        elif sha256_bytes(path.read_bytes()) != digest:
            mutated.append({"path": rel, "kind": "modified"})
    new_files: list[str] = []
    ignored = 0
    for dirpath, _dirnames, filenames in os.walk(copy_root):
        rel_dir = os.path.relpath(dirpath, copy_root)
        parts = [] if rel_dir == "." else rel_dir.replace(os.sep, "/").split("/")
        if any(p in _IGNORED_DIR_NAMES for p in parts):
            ignored += len(filenames)
            continue
        for name in filenames:
            rel = "/".join(parts + [name])
            if rel in expected:
                continue
            if name.endswith(".pyc"):
                ignored += 1
                continue
            new_files.append(rel)
    return {
        "consistent": not mutated and not new_files,
        "mutated_tracked_files": mutated,
        "new_untracked_files": sorted(new_files),
        "ignored_cache_files": ignored,
    }


def copy_inconsistency_text(check: dict) -> str:
    """Why a :func:`check_copy` result is not consistent, for the human."""
    parts = []
    if check.get("mutated_tracked_files"):
        parts.append("changed tracked files: " + ", ".join(m["path"] for m in check["mutated_tracked_files"]))
    if check.get("new_untracked_files"):
        parts.append("created unexpected new files: " + ", ".join(check["new_untracked_files"]))
    return "; ".join(parts) or "copy not consistent"


@dataclass
class ApplyResult:
    applied: list[str]
    refused: str | None
    status_records: list[str]
    # AIDO's own temp file of a failed write that could not be removed (it
    # holds no accepted content in place of any file). Normally empty.
    leftover_temp_files: list[str] = field(default_factory=list)
    # P1-DAILY-1: directories AIDO created for new files (repo-relative).
    created_dirs: list[str] = field(default_factory=list)


def _check_create_target(root: str, rel: str, tracked_folded: set[str], snapshot_files=None) -> None:
    """A new file may only be created where nothing exists, under real
    (non-reparse) directories inside the repository. Never an overwrite."""
    if _fold(rel) in tracked_folded:
        raise AgentWorkspaceRefused("create_target_tracked", f"{rel} is a tracked file; a creation never replaces it; nothing applied")
    target = os.path.join(root, *rel.split("/"))
    if os.path.lexists(target):
        raise AgentWorkspaceRefused(
            "create_target_exists",
            f"{rel} already exists in your repository (an untracked or ignored file?); AIDO never overwrites "
            "through a creation; nothing applied",
        )
    ancestor = os.path.dirname(target)
    while not os.path.lexists(ancestor):
        parent = os.path.dirname(ancestor)
        if parent == ancestor:
            break
        ancestor = parent
    if (
        not os.path.isdir(ancestor)
        or os.path.islink(ancestor)
        or os.path.normcase(os.path.realpath(ancestor)) != os.path.normcase(os.path.abspath(ancestor))
        or not is_inside(ancestor, root)
    ):
        raise AgentWorkspaceRefused(
            "create_parent_unsafe", f"the directory for {rel} is not a plain directory inside the repository; nothing applied"
        )
    if snapshot_files is not None:
        from ai_dev_orchestrator.agent.workspace_mode import check_create_location

        check_create_location(root, rel, snapshot_files)


def apply_accepted_changes(
    config: AgentSessionConfig,
    *,
    bound_head: str,
    changes: list[FileChange],
    post_images: dict[str, bytes],
) -> ApplyResult:
    """Write the accepted post-images into the real repository, bound and checked.

    ``post_images`` are the exact bytes the human accepted (already checked
    against the recorded post-image SHA-256). Refuses (writing nothing) unless
    the repository is still wholly clean at ``bound_head``, every modified
    target still has its pre-image SHA-256, and every created target does not
    exist yet (P1-DAILY-1) under plain directories inside the repository.
    Modified files are replaced atomically; created files are created
    exclusively (never over an existing file), with any missing directories.
    There is no rollback (a mid-way OS failure is reported with the files
    already written, and the human can restore them with Git)."""
    from ai_dev_orchestrator.workspace import parse_status_porcelain, run_fixed_git_operation

    obs = observe_workspace(config)
    workspace_mode = config.workspace is not None
    # WS-1: in Workspace Mode the tree need not be clean and HEAD may have
    # moved (the human may commit meanwhile); every modified file is pinned to
    # its snapshot bytes instead, and every created file to "nothing there".
    if not workspace_mode and obs.head != bound_head:
        raise AgentWorkspaceRefused("head_moved", "the repository HEAD is no longer the bound HEAD; nothing applied")
    tracked_folded = {_fold(p) for p in obs.tracked}
    modifies: dict[str, bytes] = {}
    creates: dict[str, bytes] = {}
    for change in changes:
        post = post_images.get(change.path)
        if post is None or sha256_bytes(post) != change.post_sha256:
            raise AgentWorkspaceRefused(
                "post_image_mismatch", f"the accepted post-image of {change.path} does not match; nothing applied"
            )
        if change.kind == "create":
            _check_create_target(obs.root, change.path, tracked_folded, obs.tracked if workspace_mode else None)
            creates[change.path] = post
            continue
        if change.path not in obs.tracked:
            raise AgentWorkspaceRefused(
                "pre_image_mismatch",
                f"{change.path} is no longer " + ("part of the workspace snapshot" if workspace_mode else "a tracked file")
                + "; nothing applied",
            )
        current = Path(obs.root, change.path).read_bytes()
        if sha256_bytes(current) != change.pre_sha256:
            raise AgentWorkspaceRefused(
                "pre_image_mismatch", f"{change.path} no longer has its baseline bytes; nothing applied"
            )
        modifies[change.path] = post
    applied: list[str] = []
    created_dirs: list[str] = []
    temp: Path | None = None
    partial_create: Path | None = None
    try:
        for rel, data in modifies.items():
            target = Path(obs.root, rel)
            temp = None
            candidate_temp = target.with_name(f".{target.name}.aido-agent-tmp")
            with open(candidate_temp, "xb") as handle:
                temp = candidate_temp  # created exclusively: AIDO's own file
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, target)
            temp = None
            applied.append(rel)
        for rel, data in creates.items():
            target = Path(obs.root, *rel.split("/"))
            missing = []
            parent = target.parent
            while not parent.exists():
                missing.append(parent)
                parent = parent.parent
            for directory in reversed(missing):
                directory.mkdir()  # never exist_ok: AIDO records only what it made
                created_dirs.append(directory.relative_to(obs.root).as_posix())
            with open(target, "xb") as handle:  # exclusive: never over an existing file
                partial_create = target
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            partial_create = None
            applied.append(rel)
    except OSError as exc:
        # Only AIDO's own, exclusively created file of the failed write is
        # removed; no accepted file already written is touched (no rollback).
        leftover: list[str] = []
        for own in (temp, partial_create):
            if own is None:
                continue
            try:
                own.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                leftover.append(own.relative_to(obs.root).as_posix())
        return ApplyResult(
            applied, f"write failed after {len(applied)} file(s): {type(exc).__name__}", [], leftover, created_dirs
        )
    if workspace_mode and config.workspace.vcs == "none":
        return ApplyResult(applied, None, [], [], created_dirs)  # an ordinary folder: no Git status
    status = parse_status_porcelain(
        run_fixed_git_operation("status_porcelain", git_executable=obs.git_executable, workspace_root=obs.root).stdout
    )
    return ApplyResult(applied, None, list(status), [], created_dirs)


def repository_status(config: AgentSessionConfig) -> list[str]:
    """Read-only ``git status --porcelain`` rows of the real repository."""
    from ai_dev_orchestrator.workspace import (
        parse_status_porcelain,
        resolve_git_executable,
        run_fixed_git_operation,
    )

    if config.workspace is not None and config.workspace.vcs == "none":
        return []  # an ordinary folder has no Git status
    root = os.path.realpath(config.workspace_path)
    git = resolve_git_executable(workspace_root=root)
    return list(
        parse_status_porcelain(
            run_fixed_git_operation("status_porcelain", git_executable=git, workspace_root=root).stdout
        )
    )


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
