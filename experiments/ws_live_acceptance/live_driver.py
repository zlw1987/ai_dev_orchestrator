"""Live acceptance driver for Workspace Mode (WS-A10..A15) on a DISPOSABLE
synthetic project, with real models on the explicitly configured internal
LiteLLM endpoint.

Authority: the PO authorized live inference and the transmission of THIS
disposable project's synthetic source to the configured internal endpoint
(2026-12-19). No Product Intelligence or other real business data is used.

What is real: the ``ai-dev-orchestrator`` commands, endpoint discovery, the
Pi harness (the installed Pi CLI), the models, AIDO's verification (pytest in
fresh copies), the reviewers, acceptance and the per-file apply.

Operator decisions: the commands run in-process with the terminal check
bypassed. Every prompt is answered from ``work/answers.txt``, one line per
answer, appended by the operator (here: Claude Code acting as the operator
under the PO's authorization for this disposable project) AFTER reading the
prompt in ``work/transcript.log``. Nothing is pre-answered; the transcript
records every prompt and every answer typed.

The AIDO home (LOCALAPPDATA) is isolated under ``work/localappdata``: the
operator's real AIDO home, projects and authorizations are never touched.

Usage (from the repository root):
    .venv\\Scripts\\python.exe experiments\\ws_live_acceptance\\live_driver.py setup
    .venv\\Scripts\\python.exe experiments\\ws_live_acceptance\\live_driver.py cli agent-do ...
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
REPO = WORK / "invoice-project"
HOME = WORK / "localappdata"
LOG = WORK / "transcript.log"
ANSWERS = WORK / "answers.txt"
WAITING = WORK / "waiting.txt"
ROOT = HERE.parents[1]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
NODE = Path(r"C:\Program Files\nodejs\node.exe")
PI_CLI = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@earendil-works" / "pi-coding-agent" / "dist" / "bundle" / "cli.js"
PI_BIN = Path.home() / ".pi" / "agent" / "bin"
ENDPOINT_URL = os.environ.get("AIDO_LIVE_ENDPOINT_URL", "")  # operator-typed: scheme://host:port/base_path (no real endpoint in code)

os.environ["LOCALAPPDATA"] = str(HOME)  # before any AIDO import: isolated AIDO home
WORK.mkdir(parents=True, exist_ok=True)


class Tee:
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        self.stream.write(text)
        self.stream.flush()
        with LOG.open("a", encoding="utf-8") as f:
            f.write(text)
        return len(text)

    def flush(self):
        self.stream.flush()

    def isatty(self):
        return True

    def __getattr__(self, name):
        return getattr(self.stream, name)


class AnswerFile:
    """stdin that waits for the operator's next typed answer in answers.txt."""

    def __init__(self):
        self.used = len(ANSWERS.read_text(encoding="utf-8").splitlines()) if ANSWERS.exists() else 0
        self.waits = 0

    def readline(self):
        self.waits += 1
        WAITING.write_text(f"{self.used}\n", encoding="utf-8")
        while True:
            lines = ANSWERS.read_text(encoding="utf-8").splitlines() if ANSWERS.exists() else []
            if len(lines) > self.used:
                answer = lines[self.used]
                self.used += 1
                WAITING.write_text("", encoding="utf-8")
                with LOG.open("a", encoding="utf-8") as f:
                    f.write(f"{answer}\n    [operator typed: {answer!r}]\n")
                return answer + "\n"
            time.sleep(1)

    def read(self, n=-1):
        return self.readline()

    def isatty(self):
        return True

    def fileno(self):
        raise OSError("no fileno")


def git(*args: str, cwd: Path = REPO) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


FILES = {
    "invoicing/__init__.py": '"""A tiny invoicing package (synthetic, disposable)."""\n',
    "invoicing/models.py": '''"""Invoice data model. All money is integer cents."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LineItem:
    name: str
    unit_price_cents: int
    quantity: int = 1

    def __post_init__(self) -> None:
        if self.unit_price_cents < 0:
            raise ValueError("unit price must not be negative")
        if self.quantity < 1:
            raise ValueError("quantity must be at least 1")

    @property
    def total_cents(self) -> int:
        return self.unit_price_cents * self.quantity


@dataclass
class Invoice:
    customer: str
    lines: list[LineItem] = field(default_factory=list)

    def add(self, item: LineItem) -> None:
        self.lines.append(item)

    def subtotal_cents(self) -> int:
        return sum(line.total_cents for line in self.lines)

    def total_cents(self) -> int:
        return self.subtotal_cents()
''',
    "invoicing/summary.py": '''"""Plain-text invoice summary."""

from __future__ import annotations

from invoicing.models import Invoice


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def format_summary(invoice: Invoice) -> str:
    rows = [f"Invoice for {invoice.customer}"]
    for line in invoice.lines:
        rows.append(f"  {line.name} x{line.quantity}: {money(line.total_cents)}")
    rows.append(f"Subtotal: {money(invoice.subtotal_cents())}")
    rows.append(f"Total: {money(invoice.total_cents())}")
    return "\\n".join(rows) + "\\n"
''',
    "tests/__init__.py": "",
    "tests/test_models.py": '''import pytest

from invoicing.models import Invoice, LineItem


def test_line_total():
    assert LineItem("pen", 150, 4).total_cents == 600


def test_invoice_totals():
    inv = Invoice("ACME")
    inv.add(LineItem("pen", 150, 4))
    inv.add(LineItem("pad", 299))
    assert inv.subtotal_cents() == 899
    assert inv.total_cents() == 899


def test_rejects_bad_items():
    with pytest.raises(ValueError):
        LineItem("x", -1)
    with pytest.raises(ValueError):
        LineItem("x", 100, 0)
''',
    "tests/test_summary.py": '''from invoicing.models import Invoice, LineItem
from invoicing.summary import format_summary, money


def test_money():
    assert money(899) == "$8.99"
    assert money(5) == "$0.05"
    assert money(-250) == "-$2.50"


def test_summary():
    inv = Invoice("ACME")
    inv.add(LineItem("pen", 150, 4))
    text = format_summary(inv)
    assert "Invoice for ACME" in text
    assert "pen x4: $6.00" in text
    assert text.endswith("Total: $6.00\\n")
''',
    "README.md": "# invoice-project\n\nA tiny synthetic invoicing package used for AIDO's live acceptance.\n",
    ".gitignore": "__pycache__/\n*.pyc\n.pytest_cache/\n",
}


def make_project() -> None:
    if REPO.exists():
        raise SystemExit(f"{REPO} exists; this driver never reuses a project")
    for rel, text in FILES.items():
        p = REPO.joinpath(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="")
    git("init", "-q")
    for k, v in (("user.name", "AIDO Live Acceptance"), ("user.email", "live@example.invalid"),
                 ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git("config", k, v)
    git("add", "-A")
    git("commit", "-q", "-m", "initial synthetic invoicing project")
    # The human's own uncommitted and untracked work, plus a (fake) credential file.
    (REPO / "README.md").write_text(FILES["README.md"] + "\nWORK IN PROGRESS: release notes draft by the human.\n",
                                    encoding="utf-8", newline="")
    (REPO / "notes.md").write_text("- untracked human notes: ask finance about discounts\n", encoding="utf-8", newline="")
    (REPO / ".env").write_text("PAYMENT_TOKEN=fake-never-copied\n", encoding="utf-8")


def run_cli(args: list[str]) -> int:
    from ai_dev_orchestrator.agent import commands as cmds
    from ai_dev_orchestrator.cli import app

    cmds._require_terminal = lambda: None  # answers come from answers.txt, typed after reading each prompt
    (WORK / "driver.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")  # lets the operator interrupt it
    out, err, inp = sys.stdout, sys.stderr, sys.stdin
    sys.stdout, sys.stderr, sys.stdin = Tee(out), Tee(err), AnswerFile()
    sys.stdout.write(f"\n> ai-dev-orchestrator {' '.join(args)}\n")
    code = 0
    try:
        ret = app(args, standalone_mode=False)
        code = ret if isinstance(ret, int) else 0  # click returns typer.Exit's code here
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    except Exception as exc:  # noqa: BLE001
        import click

        if isinstance(exc, click.exceptions.Exit):
            code = exc.exit_code
        elif isinstance(exc, click.ClickException):
            exc.show()
            code = exc.exit_code
        else:
            import traceback

            sys.stdout.write(traceback.format_exc())
            code = 99
    sys.stdout.write(f"  [exit {code}]\n")
    sys.stdout, sys.stderr, sys.stdin = out, err, inp
    WAITING.write_text("", encoding="utf-8")
    return code


def setup() -> int:
    make_project()
    from ai_dev_orchestrator.agent import workspace_mode as wm

    rc = [run_cli(["agent-endpoints", "--add", "litellm", "--url", ENDPOINT_URL, "--name", "Internal LiteLLM",
                   "--key-env", "AIDO_LITELLM_API_KEY", "--allow-http"]),
          run_cli(["agent-endpoints", "--refresh"]),
          run_cli(["agent-endpoints", "--catalog"])]
    from urllib.parse import urlsplit

    if not ENDPOINT_URL:
        raise SystemExit("set AIDO_LIVE_ENDPOINT_URL to the endpoint as scheme://host:port/base_path")
    u = urlsplit(ENDPOINT_URL)
    wm.write_defaults(endpoint={"scheme": u.scheme, "host": u.hostname, "port": u.port, "base_path": u.path or "/"},
                      planner="minimax-m3", implementer="qwen3.8-27b", reviewer="minimax-m3",
                      harness={"node_executable": str(NODE), "pi_cli_js": str(PI_CLI),
                               "tools_bin_dir": str(PI_BIN) if PI_BIN.is_dir() else None})
    rc += [run_cli(["agent-workspace", "--workspace", str(REPO), "--init", "--python", str(PYTHON)]),
           run_cli(["agent-team", "--workspace", str(REPO), "--planner", "minimax-m3@litellm",
                    "--implementer", "qwen3.8-27b@litellm", "--reviewer", "minimax-m2.7@litellm",
                    "--reviewer", "nemotron-3-super@litellm"]),
           run_cli(["agent-team", "--workspace", str(REPO), "--show"]),
           run_cli(["agent-workspace", "--workspace", str(REPO), "--check"])]
    return max(rc)


if __name__ == "__main__":
    if sys.argv[1:2] == ["setup"]:
        sys.exit(setup())
    if sys.argv[1:2] == ["cli"]:
        sys.exit(run_cli(sys.argv[2:]))
    raise SystemExit(__doc__)
