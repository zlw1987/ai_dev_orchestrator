"""P1-DAILY-1 pilot builder: ONE disposable, non-production repository, staged
up to (not including) the Product Owner's approval.

What it does (offline; no model, no network, no credential):

1. creates a small synthetic ``ledger`` package with a stdlib ``unittest``
   suite in a NEW git repository under ``--out`` and commits a baseline;
2. writes the pilot task (``task.md``): create ``ledger/export.py`` and
   ``tests/test_export.py``, and extend the existing ``ledger/report.py``;
3. writes HIDDEN acceptance tests OUTSIDE the repository
   (``hidden/test_hidden_pilot.py``); they are never sent to a model and are
   run by a human after acceptance to judge the result independently;
4. checks the baseline suite passes and the hidden tests fail on the baseline;
5. renders the plan offline with a PLACEHOLDER endpoint into
   ``plan-preview.txt`` (a separate dry-run projects root; nothing is sent);
6. writes ``PILOT.md`` with the exact commands the PO runs. The PO types the
   real endpoint authority into ``agent-init``; it is never written here.

Usage (repo root, dev venv):
    .venv\\Scripts\\python.exe experiments\\p1_daily_pilot\\build_pilot.py --out <new dir> [--python <python.exe for the tests>]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from ai_dev_orchestrator.agent import projects
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.session import render_plan, start_session_text

FILES = {
    "ledger/__init__.py": '"""A tiny double-entry-free ledger used as an AIDO pilot fixture."""\n',
    "ledger/models.py": (
        "from dataclasses import dataclass\n"
        "from datetime import date\n"
        "from decimal import Decimal\n\n\n"
        "@dataclass(frozen=True)\n"
        "class Entry:\n"
        "    day: date\n"
        "    account: str\n"
        "    amount: Decimal\n"
        "    memo: str = \"\"\n"
    ),
    "ledger/store.py": (
        "from decimal import Decimal\n\n"
        "from ledger.models import Entry\n\n\n"
        "class Ledger:\n"
        "    def __init__(self):\n"
        "        self._entries = []\n\n"
        "    def add(self, entry: Entry) -> None:\n"
        "        if not entry.account.strip():\n"
        "            raise ValueError(\"account must not be blank\")\n"
        "        self._entries.append(entry)\n\n"
        "    def entries(self):\n"
        "        return list(self._entries)\n\n"
        "    def balance(self, account: str) -> Decimal:\n"
        "        return sum((e.amount for e in self._entries if e.account == account), Decimal(\"0\"))\n"
    ),
    "ledger/report.py": (
        "from ledger.store import Ledger\n\n\n"
        "def summary(ledger: Ledger) -> str:\n"
        "    \"\"\"One line per account, sorted by account name.\"\"\"\n"
        "    accounts = sorted({e.account for e in ledger.entries()})\n"
        "    return \"\\n\".join(f\"{a}: {ledger.balance(a):.2f}\" for a in accounts)\n"
    ),
    "tests/__init__.py": "",
    "tests/test_store.py": (
        "import unittest\n"
        "from datetime import date\n"
        "from decimal import Decimal\n\n"
        "from ledger.models import Entry\n"
        "from ledger.store import Ledger\n\n\n"
        "class LedgerTest(unittest.TestCase):\n"
        "    def test_balance(self):\n"
        "        lg = Ledger()\n"
        "        lg.add(Entry(date(2026, 1, 3), \"cash\", Decimal(\"10.50\")))\n"
        "        lg.add(Entry(date(2026, 1, 4), \"cash\", Decimal(\"-2.25\")))\n"
        "        self.assertEqual(lg.balance(\"cash\"), Decimal(\"8.25\"))\n\n"
        "    def test_blank_account_refused(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            Ledger().add(Entry(date(2026, 1, 3), \" \", Decimal(\"1\")))\n"
    ),
    "tests/test_report.py": (
        "import unittest\n"
        "from datetime import date\n"
        "from decimal import Decimal\n\n"
        "from ledger.models import Entry\n"
        "from ledger.report import summary\n"
        "from ledger.store import Ledger\n\n\n"
        "class SummaryTest(unittest.TestCase):\n"
        "    def test_summary_sorted(self):\n"
        "        lg = Ledger()\n"
        "        lg.add(Entry(date(2026, 1, 3), \"rent\", Decimal(\"-800\")))\n"
        "        lg.add(Entry(date(2026, 1, 3), \"cash\", Decimal(\"5\")))\n"
        "        self.assertEqual(summary(lg), \"cash: 5.00\\nrent: -800.00\")\n"
    ),
    ".gitignore": "__pycache__/\n",
}

TASK = """\
Add CSV export and monthly totals to the ledger package.

1. Create ledger/export.py with to_csv(ledger) -> str. Output a header line
   `date,account,amount,memo`, then one row per entry sorted by date (entries on the
   same date keep insertion order). Dates are ISO (YYYY-MM-DD), amounts always have
   exactly two decimals, and memos are quoted correctly using the csv module (a memo
   may contain commas or quotes). Use "\\n" line endings.
2. In ledger/report.py add monthly_totals(ledger, account) -> dict mapping "YYYY-MM"
   to the Decimal sum of that account's entries in that month, in month order; a
   blank account name raises ValueError.
3. Create tests/test_export.py with unittest tests for both functions, including a
   memo with a comma and a quote, and same-date ordering.

Do not change the existing tests.
"""

HIDDEN = '''\
"""HIDDEN pilot acceptance tests: never sent to a model. Run after acceptance:
    <python> -B -m unittest discover -s <this dir> -t <this dir>
with the repository on PYTHONPATH (see PILOT.md)."""
import unittest
from datetime import date
from decimal import Decimal

from ledger.models import Entry
from ledger.store import Ledger


def _lg():
    lg = Ledger()
    lg.add(Entry(date(2026, 2, 1), "cash", Decimal("3"), 'say "hi", ok'))
    lg.add(Entry(date(2026, 1, 31), "cash", Decimal("1.5")))
    lg.add(Entry(date(2026, 2, 1), "rent", Decimal("-800")))
    lg.add(Entry(date(2026, 1, 2), "cash", Decimal("-0.25"), "x"))
    return lg


class HiddenExport(unittest.TestCase):
    def test_exact_csv(self):
        from ledger.export import to_csv
        self.assertEqual(to_csv(_lg()), (
            "date,account,amount,memo\\n"
            "2026-01-02,cash,-0.25,x\\n"
            "2026-01-31,cash,1.50,\\n"
            '2026-02-01,cash,3.00,"say ""hi"", ok"\\n'
            "2026-02-01,rent,-800.00,\\n"
        ))

    def test_empty(self):
        from ledger.export import to_csv
        self.assertEqual(to_csv(Ledger()), "date,account,amount,memo\\n")


class HiddenMonthly(unittest.TestCase):
    def test_months_in_order(self):
        from ledger.report import monthly_totals
        got = monthly_totals(_lg(), "cash")
        self.assertEqual(list(got.items()), [("2026-01", Decimal("1.25")), ("2026-02", Decimal("3"))])

    def test_unknown_account_is_empty(self):
        from ledger.report import monthly_totals
        self.assertEqual(monthly_totals(_lg(), "nope"), {})

    def test_blank_account(self):
        from ledger.report import monthly_totals
        with self.assertRaises(ValueError):
            monthly_totals(_lg(), "  ")


class HiddenUnchanged(unittest.TestCase):
    def test_summary_unchanged(self):
        from ledger.report import summary
        self.assertEqual(summary(_lg()), "cash: 4.25\\nrent: -800.00")
'''


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def run(argv: list[str], cwd: Path, env_path: Path | None = None) -> subprocess.CompletedProcess:
    import os

    env = {k: v for k, v in os.environ.items() if not k.startswith("AIDO_")}
    if env_path is not None:
        env["PYTHONPATH"] = str(env_path)
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, env=env)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--python", default=sys.executable, help="python.exe that runs the pilot's unittest suite")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    python = str(Path(a.python).resolve())
    # The DEV tree's console script: the official runtime (64d3313) has no agent-init/agent-do.
    aido = str(Path(sys.executable).with_name("ai-dev-orchestrator.exe"))
    repo = out / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Pilot"), ("user.email", "pilot@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    for rel, text in FILES.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "pilot baseline")
    head = git(repo, "rev-parse", "HEAD").strip()
    (out / "task.md").write_text(TASK, encoding="utf-8", newline="")
    hidden = out / "hidden"
    hidden.mkdir()
    (hidden / "test_hidden_pilot.py").write_text(HIDDEN, encoding="utf-8", newline="")

    base = run([python, "-B", "-E", "-s", "-m", "unittest", "discover", "-s", "tests", "-t", "."], repo)
    hid = run([python, "-B", "-m", "unittest", "discover", "-s", str(hidden), "-t", str(hidden)], out, env_path=repo)
    assert git(repo, "status", "--porcelain") == "", "the baseline run left files behind"
    checks = {"baseline_suite_passes": base.returncode == 0, "hidden_tests_fail_on_baseline": hid.returncode != 0}

    # Offline plan preview with a PLACEHOLDER endpoint (nothing is contacted).
    projects.PROJECTS_ROOT = out / "dry-run" / "projects"
    common = dict(
        workspace=str(repo), python=python, test_runner="unittest", tests_dir="tests",
        editable=["ledger/report.py"], create=["ledger/", "tests/"],
        implementer="minimax-m3", reviewer="qwen3.8-27b",
        allow_insecure_http=True, node=projects.default_node() or "node.exe",
        pi_cli_js=projects.default_pi_cli() or "cli.js", tools_bin_dir=projects.default_tools_bin(),
        max_rounds=2, on_review="auto",
    )
    cfg = projects.build_project_config(endpoint="http://endpoint.placeholder.invalid:4000/v1",
                                        runs_root=str(out / "dry-run" / "runs"), **common)
    cfg_path = projects.write_project("pilot-dry-run", cfg)
    dry = start_session_text(cfg_path, TASK.encode("utf-8"))
    (out / "plan-preview.txt").write_text(
        "OFFLINE PREVIEW with a PLACEHOLDER endpoint; the real plan is created by agent-do.\n\n"
        + render_plan(rd.read_json(dry / rd.PLAN_FILE), TASK),
        encoding="utf-8",
    )

    pilot_md = f"""\
# P1-DAILY-1 pilot (staged; NOT run)

Disposable, non-production repository: `{repo}` (baseline HEAD `{head}`).
Nothing here has been sent to any model. The live run needs the Product Owner's
written approval of DEC-AGENT-3 and of this pilot's transmission first.

Offline checks: baseline suite passes = {checks['baseline_suite_passes']};
hidden tests fail on the baseline = {checks['hidden_tests_fail_on_baseline']}.
Plan preview (placeholder endpoint): `plan-preview.txt`.

## Scope
- editable: `ledger/report.py`
- create: `ledger/` and `tests/` (tracked files there are protected)
- commands: `tests` (the whole unittest suite; AIDO's verification) and `test_one`
  (the agent may append up to 5 unittest names under `tests.`, flags `-v`/`-f`)
- models: minimax-m3 implements, qwen3.8-27b reviews (recommended pairing)
- correction: 2 rounds in total; a valid `changes_requested` review may use one
- `hidden/` stays OUTSIDE the repository and is never transmitted

## Commands (PO, in a normal PowerShell terminal with the AIDO_LITELLM_* environment)
These use the DEV tree's `ai-dev-orchestrator.exe` explicitly: the official
runtime (64d3313) does not have these commands.

1. Create the project (type the endpoint AUTHORITY yourself; it must equal
   AIDO_LITELLM_BASE_URL; add --allow-insecure-http only for an http endpoint):

       & "{aido}" agent-init --name p1daily-pilot --workspace "{repo}" --python "{python}" --test-runner unittest --editable ledger/report.py --create ledger/ --create tests/ --endpoint <scheme://host:port/base> [--allow-insecure-http]

2. Check it (expect READY):

       & "{aido}" agent-check --project p1daily-pilot

3. Run the session:

       & "{aido}" agent-do --project p1daily-pilot --task-file "{out / 'task.md'}" --transmit-approved-source --real-agent

   Read the plan; type `approve`, `transmit` (and `plaintext` for http); at the end
   read the diff and reviews and type `accept` or `reject`.
4. After an accept, judge the result independently with the hidden tests:

       $env:PYTHONPATH = "{repo}"; & "{python}" -B -m unittest discover -s "{hidden}" -t "{hidden}" -v; Remove-Item Env:PYTHONPATH

Nothing is committed by AIDO; new files stay untracked in `repo`.
"""
    (out / "PILOT.md").write_text(pilot_md, encoding="utf-8")
    print(pilot_md)
    print(checks)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
