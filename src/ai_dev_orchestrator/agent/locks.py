"""Per-repository and per-run operation locks for agent sessions (P1-AGENT-2, F-4).

Two AIDO operations must not interleave on the same canonical repository: a
run copying the repository while an acceptance writes into it is exactly the
P1-AGENT-1 F-4 observation. Likewise one run directory must not be accepted
while a review of it runs.

Mechanism: an OS byte-range lock on a lock file (``msvcrt.locking`` on
Windows, ``fcntl.flock`` elsewhere). The operating system releases the lock
when the holding handle closes, including when the process is killed or the
machine loses power, so an interrupted operation never leaves a stale lock
behind. Acquisition never waits: a held lock refuses the second operation at
once, naming the holder from an informational side file.

This is a cooperative lock between AIDO processes of the same account. It is
not a distributed lock and not a defence against other programs.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


def _default_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "AIDO" / "agent-locks"


# Tests point this at tmp_path; production uses %LOCALAPPDATA%\AIDO\agent-locks.
LOCK_ROOT: Path | None = None


class AgentLockBusy(Exception):
    category = "operation_in_progress"

    def __init__(self, message: str, holder: dict | None) -> None:
        super().__init__(message)
        self.holder = holder


def _root() -> Path:
    return LOCK_ROOT if LOCK_ROOT is not None else _default_root()


def canonical_key(kind: str, path: str | Path) -> str:
    canonical = os.path.normcase(os.path.realpath(str(path)))
    return f"{kind}-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _try_lock(fd: int) -> bool:
    try:
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    except ImportError:  # pragma: no cover - non-Windows
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True


def _unlock(fd: int) -> None:
    try:
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    except ImportError:  # pragma: no cover - non-Windows
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def _read_holder(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


@contextmanager
def operation_lock(kind: str, target: str | Path, *, operation: str, run_dir: str | Path | None = None) -> Iterator[None]:
    """Hold the ``kind`` lock for ``target`` for the duration of the block, or
    refuse at once with :class:`AgentLockBusy`."""
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    key = canonical_key(kind, target)
    lock_path = root / f"{key}.lock"
    holder_path = root / f"{key}.holder.json"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
        if not _try_lock(fd):
            holder = _read_holder(holder_path)
            who = ""
            if holder:
                who = f" ({holder.get('operation')} of {holder.get('run_dir')}, pid {holder.get('pid')}, since {holder.get('started_at')})"
            raise AgentLockBusy(
                f"another AIDO agent operation holds the {kind} lock for this {'repository' if kind == 'workspace' else 'run'}{who}; "
                "wait for it to finish. A crashed or killed holder releases the lock automatically.",
                holder,
            )
        try:
            holder_path.write_text(
                json.dumps(
                    {
                        "operation": operation,
                        "target": str(target),
                        "run_dir": str(run_dir) if run_dir is not None else None,
                        "pid": os.getpid(),
                        "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "note": "informational only; the OS lock on the .lock file is the authority",
                    }
                ),
                encoding="utf-8",
            )
        except OSError:
            pass
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)
