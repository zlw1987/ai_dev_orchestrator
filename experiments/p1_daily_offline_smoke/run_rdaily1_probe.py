"""R-DAILY-1 offline probe: REAL Pi + real v3 guard, scripted local model.

Establishes, through the operator's installed Pi and AIDO's production code,
that a new file becomes a candidate addition only when the implementer's OWN
successful write/edit left its final bytes (DEC-AGENT-3 AG-11):

1. an ALLOWED edit of ``tests/generated.py`` that fails (the file does not
   exist), after which an approved command generates that very file;
2. a SUCCESSFUL write of ``tests/helper.py`` that the same command then
   overwrites with different content;
3. an ordinary modify (``calc/ops.py``) and an ordinary successful create
   (``tests/test_sub.py``) that must remain eligible.

The command is the project's own ``tests`` profile: a tracked
``tests/conftest.py`` (repository-controlled code, as in real projects)
generates the two files the FIRST time it runs (a marker outside the repository
makes later runs, i.e. AIDO's verification copies, inert).

No real model is contacted and no credential is used (a dummy key is passed to
a 127.0.0.1 server). Reuses the scripted server of ``run_smoke.py``.

Usage (repo root, dev venv):
    .venv\\Scripts\\python.exe experiments\\p1_daily_offline_smoke\\run_rdaily1_probe.py --pi-cli-js <cli.js> --node <node.exe> --out <new dir>
"""

from __future__ import annotations

import argparse
import http.server
import json
import socket
import sys
import threading
from pathlib import Path

import run_smoke as base
from ai_dev_orchestrator.agent import locks
from ai_dev_orchestrator.agent import projects
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.session import accept_session, approve_session, run_session, start_session_text

TASK = "Add sub(a, b) to calc/ops.py and a test for it in tests/test_sub.py.\n"
HELPER_AGENT = "def helper():\n    return 1\n"
HELPER_COMMAND = "def helper():\n    return 2\n"
GENERATED = "GENERATED = 'by a command'\n"
TEST_SUB = "from calc import ops\n\n\ndef test_sub():\n    assert ops.sub(5, 3) == 2\n"
CONFTEST = (
    "import pathlib\n\n"
    "MARK = pathlib.Path(r\"{mark}\")\n"
    "if not MARK.exists():\n"
    "    MARK.write_text(\"generated once\\n\")\n"
    "    here = pathlib.Path(__file__).resolve().parent\n"
    "    (here / \"generated.py\").write_text({generated!r}, newline=\"\")\n"
    "    (here / \"helper.py\").write_text({helper!r}, newline=\"\")\n"
)
APPROVE = {"verdict": "approve", "summary": "sub(a, b) is correct and tested.", "findings": [],
           "residual_risks": [], "human_notes": []}
tool = base.tool
IMPLEMENTER = [
    # 1. allowed by the guard (create scope), but the edit tool fails: no such file
    {"calls": [tool("edit", path="tests/generated.py", edits=[{"oldText": "x", "newText": "y"}])]},
    # 2. a successful write that a command will overwrite
    {"calls": [tool("write", path="tests/helper.py", content=HELPER_AGENT)]},
    # 3. ordinary modify + create that must stay eligible
    {"calls": [tool("edit", path="calc/ops.py", edits=[{"oldText": "    return a + b\n", "newText": "    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"}])]},
    {"calls": [tool("write", path="tests/test_sub.py", content=TEST_SUB)]},
    # 4. the approved command generates tests/generated.py and overwrites tests/helper.py
    {"calls": [tool("aido_run_command", command_id="tests")]},
    {"text": "Added sub and tests/test_sub.py; the suite passed."},
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pi-cli-js", required=True)
    ap.add_argument("--node", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    locks.LOCK_ROOT = out / "locks"
    projects.PROJECTS_ROOT = out / "projects"
    base.IMPLEMENTER = IMPLEMENTER
    base.REVIEW_1 = [{"text": json.dumps(APPROVE)}]
    base.REVIEW_2 = base.REVIEW_1
    mark = out / "generated.marker"

    repo = out / "repo"
    (repo / "calc").mkdir(parents=True)
    (repo / "tests").mkdir()
    base.git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Probe"), ("user.email", "probe@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        base.git(repo, "config", k, v)
    (repo / "calc" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "calc" / "ops.py").write_text(base.OPS, encoding="utf-8", newline="")
    (repo / "tests" / "test_ops.py").write_text(base.TESTS, encoding="utf-8", newline="")
    (repo / "tests" / "conftest.py").write_text(
        CONFTEST.format(mark=str(mark), generated=GENERATED, helper=HELPER_COMMAND), encoding="utf-8", newline="")
    (repo / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
    base.git(repo, "add", "-A")
    base.git(repo, "commit", "-q", "-m", "baseline")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log: list = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), base.make_handler(log))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    cfg = projects.build_project_config(
        workspace=str(repo), python=sys.executable, test_runner="pytest", tests_dir="tests",
        editable=["calc/ops.py"], create=["tests/"],
        implementer="minimax-m3", reviewer="qwen3.8-27b",
        endpoint=f"http://127.0.0.1:{port}/v1", allow_insecure_http=True,
        node=a.node, pi_cli_js=a.pi_cli_js, tools_bin_dir=None,
        runs_root=str(out / "runs"), max_rounds=2, on_review="auto", test_timeout_seconds=120,
    )
    for role in ("implementer", "reviewer"):
        cfg[role]["budgets"] = {"wall_clock_seconds": 300, "idle_timeout_seconds": 120, "max_turns": 30,
                                "max_tool_calls": 40, "max_command_runs": 0 if role == "reviewer" else 10}
    project_file = projects.write_project("rdaily1", cfg)
    environ = {"AIDO_LITELLM_BASE_URL": f"http://127.0.0.1:{port}/v1", "AIDO_LITELLM_API_KEY": "dummy-offline-key"}

    transcript: list[str] = []

    def say(text: str) -> None:
        transcript.append(text)
        print(text)

    def answers(*values):
        it = iter(values)
        return lambda p: (say(p), next(it))[1]

    run = start_session_text(project_file, TASK.encode("utf-8"))
    approve_session(run, ask=answers("approve", "transmit", "plaintext"), out=say, environ=environ)
    result = run_session(run, out=say, environ=environ)
    session_root_files = sorted(p.name for p in (run / "workspace" / "tests").iterdir()) if (run / "workspace" / "tests").is_dir() else None
    stage = rd.derive_stage(run)
    decision = accept_session(run, ask=answers("accept"), out=say) if stage == "awaiting_acceptance" else None
    server.shutdown()

    (out / "server-requests.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    (out / "transcript.txt").write_text("\n".join(transcript), encoding="utf-8")
    audit = base.audit_records(run)
    results = {r["path"]: r for r in audit if r.get("event") == "write_result"}
    apply = rd.read_json(run / rd.APPLY_FILE) if (run / rd.APPLY_FILE).is_file() else {}
    ch = result["changes"]
    reviewer_bodies = json.dumps([e for e in log if e["role"] != "implementer"])
    review_request_text = (run / "review").rglob("*") if (run / "review").is_dir() else []
    text = "\n".join(transcript)
    status_lines = sorted(base.git(repo, "status", "--porcelain", "-uall").splitlines())
    checks = {
        "guard_v3_loaded": any(r.get("event") == "guard_loaded" and r.get("guard_version") in ("aido-pi-guard.v3", "aido-pi-guard.v4", "aido-pi-guard.v5") for r in audit),
        "failed_edit_was_allowed": any(r.get("tool") == "edit" and r.get("path") == "tests/generated.py" and r.get("decision") == "allowed" for r in audit),
        "failed_edit_recorded_as_error": results.get("tests/generated.py", {}).get("is_error") is True
        and results["tests/generated.py"].get("sha256") is None,
        "helper_write_recorded_success": results.get("tests/helper.py", {}).get("is_error") is False
        and results["tests/helper.py"].get("sha256") == base_sha(HELPER_AGENT),
        "command_ran_and_generated": mark.is_file() and any(r.get("event") == "command_result" and r.get("command_id") == "tests" for r in audit),
        "status_verified": result["status"] == "verified",
        "only_agent_files_are_candidates": ch.get("created_files") == ["tests/test_sub.py"]
        and sorted(c["path"] for c in ch["changes"]) == ["calc/ops.py", "tests/test_sub.py"],
        "generated_reported": ch.get("generated_in_create_scope") == ["tests/generated.py", "tests/helper.py"],
        "changed_after_write_reported": ch.get("changed_after_agent_write") == ["tests/helper.py"],
        "no_scope_violation": ch.get("scope_violations") == [],
        "reviewer_never_saw_generated_content": "by a command" not in reviewer_bodies
        and not any("by a command" in p.read_text(encoding="utf-8", errors="replace") for p in review_request_text if p.is_file()),
        "acceptance_shows_both": "files generated by commands inside the create scope, NOT applied: tests/generated.py" in text
        and "new files changed after the implementer's own write, e.g. by a command, NOT applied: tests/helper.py" in text,
        "accepted_applied_verified": decision == "accept" and rd.derive_stage(run) == "accepted_applied_verified",
        "applied_exact": sorted(apply.get("applied", [])) == ["calc/ops.py", "tests/test_sub.py"]
        and apply.get("applied_created") == ["tests/test_sub.py"],
        "repo_state_exact": status_lines == [" M calc/ops.py", "?? tests/test_sub.py"],
        "generated_files_not_in_repo": not (repo / "tests" / "generated.py").exists() and not (repo / "tests" / "helper.py").exists(),
        "dummy_key_not_persisted": not any(b"dummy-offline-key" in p.read_bytes() for p in run.rglob("*") if p.is_file()),
    }
    (out / "checks.json").write_text(json.dumps(checks, indent=1), encoding="utf-8")
    (out / "changes.json").write_text(json.dumps(ch, indent=1), encoding="utf-8")
    print(json.dumps(checks, indent=1))
    print("session workspace tests/ before accept:", session_root_files)
    print("run dir:", run)
    return 0 if all(checks.values()) else 1


def base_sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


if __name__ == "__main__":
    sys.exit(main())
