"""Workspace command confinement (WS-A17, opt-in, Windows).

``workspace.confine_commands: low_integrity`` runs every workspace command --
the implementer's ``aido_run_command`` and AIDO's step, integration and task
verification in its disposable copies -- through :mod:`ai_dev_orchestrator.agent.lowil`:
Low mandatory integrity level, inside a kill-on-close job. AIDO labels only its
own copy and a per-run temp directory Low, so Windows refuses the command any
write to objects that carry a Medium or higher integrity label -- which is what
ordinary files have by default, so the user's other files are protected. Every
process it starts ends with it.

This is Windows integrity-level write protection, NOT strict directory
isolation: AIDO enforces no list of allowed folders. Anything outside the copy
that accepts Low-integrity writes stays writable, for example
``%USERPROFILE%\\AppData\\LocalLow``, other directories labelled Low (including
the copies of AIDO's other confined runs), and volumes without integrity
labels such as FAT/exFAT drives.

The verification AIDO runs in the REAL workspace after acceptance is confined
too, without relabeling the user's folder: it may read the folder, and Windows
refuses it writes there as long as the folder has the ordinary Medium label (a
test suite that writes into the project folder fails that check and the result
says so). Not confined: reads and network.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

MODE = "low_integrity"
LAUNCHER = "ai_dev_orchestrator.agent.lowil"
CHILD_EFFECTS = ("integrity-level write protection, not directory isolation: Low integrity in a kill-on-close job "
                 "(Windows refuses writes to Medium or higher labelled objects, which ordinary files are by default; "
                 "Low-writable locations outside AIDO's copy stay writable; every process it started ends with it); "
                 "reads and network NOT confined")


class ConfinementError(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def enabled(config) -> bool:
    ws = getattr(config, "workspace", None)
    return ws is not None and ws.confine_commands == MODE


def _system32(name: str) -> str:
    root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
    return os.path.join(root, "System32", name)


_USER_SID: str | None = None


def _user_sid() -> str:
    """The current user's SID (from whoami), to grant the owner full control of AIDO's own directories."""
    global _USER_SID
    if _USER_SID is None:
        done = subprocess.run([_system32("whoami.exe"), "/user", "/fo", "csv", "/nh"], capture_output=True, text=True,
                              shell=False, timeout=60)
        sid = done.stdout.strip().rsplit(",", 1)[-1].strip().strip('"') if done.returncode == 0 else ""
        if not sid.startswith("S-1-"):
            raise ConfinementError("confinement_label_failed", "could not determine the current user's SID; nothing ran")
        _USER_SID = sid
    return _USER_SID


def is_low(path: Path) -> bool:
    done = subprocess.run([_system32("icacls.exe"), str(path)], capture_output=True, text=True, shell=False, timeout=60)
    first = done.stdout.split("\n\n", 1)[0]
    return done.returncode == 0 and "Mandatory Label\\Low Mandatory Level" in first


def label_low(path: Path) -> None:
    """Give ``path`` and everything under it the Low integrity label (inherited
    by what is created there later). Only AIDO's own directories, never the
    user's workspace.

    Setting a label needs WRITE_OWNER. Where the user has only inherited
    Modify rights (e.g. a folder outside the user profile), icacls reports
    success and silently sets nothing; so AIDO first grants the owner (the
    user, who may always change the DACL of what they own) full control of
    this directory, then labels it, then VERIFIES the label and refuses to run
    anything when it is not there."""
    if os.name != "nt":
        raise ConfinementError("confinement_unavailable", "command confinement needs Windows")
    path.mkdir(parents=True, exist_ok=True)
    icacls = _system32("icacls.exe")
    grant = subprocess.run([icacls, str(path), "/grant", f"*{_user_sid()}:(OI)(CI)F", "/T", "/C", "/Q"],
                           capture_output=True, text=True, shell=False, timeout=600)
    done = subprocess.run([icacls, str(path), "/setintegritylevel", "(OI)(CI)low", "/T", "/C", "/Q"],
                          capture_output=True, text=True, shell=False, timeout=600)
    if grant.returncode != 0 or done.returncode != 0 or not is_low(path):
        raise ConfinementError("confinement_label_failed",
                               f"could not give AIDO's directory {path.name} the Low integrity label (it stays Medium, so "
                               "a confined command could not write there); nothing ran")


def wrap(argv: list[str], tmp_dir: Path) -> list[str]:
    """The confined argv: AIDO's own interpreter (isolated mode) runs the launcher."""
    return [sys.executable, "-I", "-m", LAUNCHER, "--tmp", str(tmp_dir), "--", *argv]


def prepare(copy_dir: Path, tmp_dir: Path) -> None:
    label_low(copy_dir)
    label_low(tmp_dir)
