"""P1-DAILY-2 CLI environment regressions: the Rich help markup and the home
directory import-time crash.

Two real defects in the released CLI surface here:

1. ``ai-dev-orchestrator agent-init --help`` exited 1 because Rich parsed
   ``[/base]`` in the ``--endpoint`` help text as a closing markup tag. The
   help must render the literal text ``scheme://host:port[/base]`` (which
   needs a wide terminal: at CliRunner's default 80 columns Rich truncates
   long words with ``...``, so the literal text disappears even when the
   markup is correctly escaped).

2. Importing ``ai_dev_orchestrator.cli`` raised
   ``RuntimeError: Could not determine home directory.`` in any environment
   without ``LOCALAPPDATA`` / ``USERPROFILE`` / ``HOME``. AIDO's verification
   environment has none of them (and on Windows also has no ``HOMEDRIVE`` or
   ``HOMEPATH``), so the test suite could not even be collected there. The
   import must succeed; only project resolution by name and writing may
   refuse.

Every other registered command's ``--help`` is also asserted to exit 0, so
a future regression in any option's help markup is caught here, not by a
developer at a terminal.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

from typer.testing import CliRunner

from ai_dev_orchestrator.cli import app


HERE = Path(__file__).resolve().parent
SRC_DIR = (HERE / ".." / "src").resolve()
RUNNER = CliRunner()


# -- 1. agent-init --help ----------------------------------------------------------


def test_agent_init_help_renders_the_endpoint_authority_literal():
    """``agent-init --help`` must show the literal ``scheme://host:port[/base]``.

    Rich parses an unescaped ``[`` as the start of a markup tag, so the
    released text ``[/base]`` was interpreted as a closing tag and raised
    ``MarkupError`` before the help ever printed. Escaping the bracket for
    Rich (backslash-bracket before ``/base]``) renders the literal text.

    CliRunner defaults to 80 columns; at that width Rich truncates long
    words with ``...`` and the literal substring would not appear even when
    the markup is fixed. ``COLUMNS=200`` keeps the whole option description
    on one rendered line, so the test can search for the literal text.
    """
    result = RUNNER.invoke(app, ["agent-init", "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    assert "scheme://host:port[/base]" in result.output


# -- 2. every command's --help -----------------------------------------------------


def test_every_command_help_exits_zero():
    """Every command registered on the Typer app must answer ``--help`` cleanly.

    A future option that reintroduces an unescaped ``[...]`` in its help would
    crash here, not at a developer's terminal.
    """
    names = [info.name for info in app.registered_commands if info.name]
    assert names, "no commands registered on the CLI app"
    for name in names:
        result = RUNNER.invoke(app, [name, "--help"], env={"COLUMNS": "200"})
        assert result.exit_code == 0, (name, result.output)


# -- 3. the home-directory import-time crash ---------------------------------------


_HOME_VARS = ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH")


def test_cli_imports_when_no_home_or_localappdata_is_set(tmp_path):
    """``ai_dev_orchestrator.cli`` must import in a bare environment.

    The verification environment has none of ``LOCALAPPDATA``, ``APPDATA``,
    ``USERPROFILE``, ``HOME``, ``HOMEDRIVE`` or ``HOMEPATH``; ``Path.home()``
    raises ``RuntimeError`` in that situation, and the module used to call
    it twice at import time. The fix wraps the call so the import succeeds;
    only operations that genuinely need a project root refuse, with
    ``ProjectError`` from the same module.

    The subprocess runs the interpreter with ``-E`` so ``PYTHONPATH`` is
    ignored; the test inserts the repository's ``src`` directory on
    ``sys.path`` from the script itself, located relative to this test file.
    Only the minimal Windows system variables that are needed for Python to
    start are passed through (``SYSTEMROOT`` on Windows, plus ``PATH``).
    """
    passthrough = {"PATH", "SYSTEMROOT", "PATHEXT", "TEMP", "TMP", "OS"}
    env = {k: v for k, v in os.environ.items() if k in passthrough and k not in _HOME_VARS}
    env.setdefault("PATH", "")
    env.setdefault("SYSTEMROOT", "C:\\Windows" if sys.platform == "win32" else "/")

    script = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, {str(SRC_DIR)!r})
        import ai_dev_orchestrator.cli  # noqa: F401  -- this is the whole point
        print("IMPORT_OK")
        """
    )

    proc = subprocess.run(
        [sys.executable, "-E", "-c", script],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "IMPORT_OK" in proc.stdout
