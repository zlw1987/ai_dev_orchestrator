"""P1-DAILY-1 offline end-to-end smoke: REAL Pi + real guard, scripted local model.

Exercises the daily workflow through AIDO's production code and the operator's
installed Pi, against a synthetic repository:

1. project setup: ``build_project_config`` + ``write_project`` (the code behind
   ``agent-init``) with the recommended pairing (minimax-m3 implements,
   qwen3.8-27b reviews), a create scope, a parameterized ``test_one`` profile and
   ``correction.on_review: auto``; the config holds no key and no base URL;
2. natural-language task entry (``start_session_text``);
3. new-file creation in a NEW sub-directory plus a modification of an existing
   file; a blocked out-of-scope creation; a parameterized test command; an
   unauthorized argument refused by the guard;
4. AIDO's verification in a fresh copy, an independent review that returns
   ``changes_requested`` with one genuine and one incorrect finding, ONE
   reviewer-driven correction round in which the implementer fixes the genuine
   finding and explains why it declines the other, re-verification and an
   independent re-review that sees the earlier review and the response;
5. acceptance bound to the exact subject (including the review history), apply
   of modify + create, post-apply verification, nothing committed.

No real model is contacted and no credential is used (a dummy key is passed to
a 127.0.0.1 server).

Usage (repo root, dev venv):
    .venv\\Scripts\\python.exe experiments\\p1_daily_offline_smoke\\run_smoke.py --pi-cli-js <cli.js> --node <node.exe> --out <new dir>
"""

from __future__ import annotations

import argparse
import http.server
import json
import socket
import subprocess
import sys
import threading
from pathlib import Path

from ai_dev_orchestrator.agent import locks
from ai_dev_orchestrator.agent import projects
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.session import accept_session, approve_session, run_session, start_session_text

OPS = "def add(a, b):\n    return a + b\n"
TESTS = "from calc import ops\n\n\ndef test_add():\n    assert ops.add(2, 3) == 5\n"
TASK = (
    "Add sub(a, b) to calc/ops.py. Create a new package calc/stats with mean(values)\n"
    "that returns the arithmetic mean and raises ValueError for an empty sequence,\n"
    "and add tests for it in tests/test_stats.py.\n"
)
STATS_V1 = "def mean(values):\n    return sum(values) / len(values)\n"
STATS_V2 = (
    "def mean(values):\n    values = list(values)\n    if not values:\n"
    "        raise ValueError(\"mean() of an empty sequence\")\n    return sum(values) / len(values)\n"
)
TEST_STATS_V1 = "from calc.stats import mean\n\n\ndef test_mean():\n    assert mean([1, 2, 3]) == 2\n"
TEST_STATS_ADD = (
    "\n\ndef test_mean_empty():\n    import pytest\n\n    with pytest.raises(ValueError):\n        mean([])\n"
)
CHANGES = {
    "verdict": "changes_requested",
    "summary": "mean() does not raise ValueError for an empty sequence as the task requires.",
    "findings": [
        {"severity": "major", "category": "correctness", "line": 2,
         "message": "calc/stats/__init__.py: mean([]) raises ZeroDivisionError, the task requires ValueError.",
         "suggested_action": "Check for an empty sequence and raise ValueError; add a test for it."},
        {"severity": "minor", "category": "maintainability", "line": None,
         "message": "calc/ops.py: sub(a, b) should be renamed subtract(a, b) for clarity.",
         "suggested_action": "Rename the function."},
    ],
    "residual_risks": [],
    "human_notes": [],
}
APPROVE = {
    "verdict": "approve",
    "summary": "mean() now raises ValueError on empty input and is tested; sub matches the task.",
    "findings": [],
    "residual_risks": ["mean() of non-numeric values is not specified by the task."],
    "human_notes": ["The implementer declined the rename finding; the task names the function sub."],
}


def tool(name, **args):
    return {"name": name, "args": args}


IMPLEMENTER = [
    {"calls": [tool("read", path="calc/ops.py"), tool("read", path="tests/test_ops.py")]},
    {"calls": [tool("edit", path="calc/ops.py", edits=[{"oldText": "    return a + b\n", "newText": "    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"}])]},
    # a new file in a NEW sub-directory (inside the create scope)
    {"calls": [tool("write", path="calc/stats/__init__.py", content=STATS_V1)]},
    {"calls": [tool("write", path="tests/test_stats.py", content=TEST_STATS_V1)]},
    # outside the create scope: blocked by the guard
    {"calls": [tool("write", path="setup.py", content="print('not authorized')\n")]},
    # parameterized command within the profile
    {"calls": [tool("aido_run_command", command_id="test_one", args=["tests/test_stats.py", "-v"])]},
    # an argument the profile does not authorize: refused
    {"calls": [tool("aido_run_command", command_id="test_one", args=["--rootdir=/"])]},
    {"calls": [tool("aido_run_command", command_id="tests")]},
    {"text": "Added sub to calc/ops.py, created calc/stats/__init__.py with mean and tests/test_stats.py. "
             "setup.py was blocked (not needed). The full suite passed (2 tests)."},
    # --- reviewer-driven correction round (same Pi session continues) ---
    {"calls": [tool("edit", path="calc/stats/__init__.py", edits=[{"oldText": STATS_V1, "newText": STATS_V2}])]},
    {"calls": [tool("edit", path="tests/test_stats.py", edits=[{"oldText": "    assert mean([1, 2, 3]) == 2\n", "newText": "    assert mean([1, 2, 3]) == 2\n" + TEST_STATS_ADD}])]},
    {"calls": [tool("aido_run_command", command_id="test_one", args=["tests/test_stats.py::test_mean_empty"])]},
    {"text": "Finding 1 (mean([]) ZeroDivisionError): fixed - mean now raises ValueError for an empty sequence, "
             "with test_mean_empty. Finding 2 (rename sub to subtract): not changed - the task explicitly names "
             "the function sub(a, b)."},
]
REVIEW_1 = [{"calls": [tool("read", path="calc/stats/__init__.py")]}, {"text": json.dumps(CHANGES)}]
REVIEW_2 = [{"text": json.dumps(APPROVE)}]
PRIOR_MARKER = "Earlier review of a previous version"


def make_handler(log: list):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
            n = sum(1 for m in body["messages"] if m.get("role") == "assistant")
            if body["model"] == "minimax-m3":
                script, which = IMPLEMENTER, "implementer"
            else:
                rereview = PRIOR_MARKER in json.dumps(body["messages"])
                script, which = (REVIEW_2, "re-review") if rereview else (REVIEW_1, "review")
            step = script[min(n, len(script) - 1)]
            log.append({
                "model": body["model"], "role": which, "assistant_msgs": n,
                "tools": [t["function"]["name"] for t in body.get("tools", [])],
                "max_completion_tokens": body.get("max_completion_tokens"),
                "reasoning_effort": body.get("reasoning_effort"),
                "chat_template_kwargs": body.get("chat_template_kwargs"),
                "aido_run_command_schema": next(
                    (t["function"]["parameters"] for t in body.get("tools", []) if t["function"]["name"] == "aido_run_command"),
                    None),
            })
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()

            def chunk(delta, finish=None):
                data = {"id": "c", "object": "chat.completion.chunk", "model": body["model"],
                        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                self.wfile.write(b"data: " + json.dumps(data).encode() + b"\n\n")
                self.wfile.flush()

            if "calls" in step:
                chunk({"role": "assistant", "tool_calls": [
                    {"index": i, "id": f"call_{which}_{n}_{i}", "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                    for i, c in enumerate(step["calls"])]})
                chunk({}, "tool_calls")
            else:
                chunk({"role": "assistant", "content": step["text"]})
                chunk({}, "stop")
            self.wfile.write(b"data: [DONE]\n\n")

    return Handler


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def audit_records(run: Path) -> list[dict]:
    rows = []
    for path in sorted(run.glob("rounds/*/audit.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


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
    repo = out / "repo"
    (repo / "calc").mkdir(parents=True)
    (repo / "tests").mkdir()
    git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Smoke"), ("user.email", "smoke@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    (repo / "calc" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "calc" / "ops.py").write_text(OPS, encoding="utf-8", newline="")
    (repo / "tests" / "test_ops.py").write_text(TESTS, encoding="utf-8", newline="")
    (repo / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "baseline")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log: list = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(log))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    # 1. project setup (the code behind agent-init)
    cfg = projects.build_project_config(
        workspace=str(repo), python=sys.executable, test_runner="pytest", tests_dir="tests",
        editable=["calc/ops.py"], create=["calc/stats/", "tests/"],
        implementer="minimax-m3", reviewer="qwen3.8-27b",
        endpoint=f"http://127.0.0.1:{port}/v1", allow_insecure_http=True,
        node=a.node, pi_cli_js=a.pi_cli_js, tools_bin_dir=None,
        runs_root=str(out / "runs"), max_rounds=2, on_review="auto", test_timeout_seconds=120,
    )
    for role in ("implementer", "reviewer"):
        cfg[role]["budgets"] = {"wall_clock_seconds": 300, "idle_timeout_seconds": 120, "max_turns": 30,
                                "max_tool_calls": 40, "max_command_runs": 0 if role == "reviewer" else 10}
    project_file = projects.write_project("smoke", cfg)
    environ = {"AIDO_LITELLM_BASE_URL": f"http://127.0.0.1:{port}/v1", "AIDO_LITELLM_API_KEY": "dummy-offline-key"}
    check_ok, check_lines = projects.check_project(project_file, environ)

    transcript: list[str] = []

    def say(text: str) -> None:
        transcript.append(text)
        print(text)

    def answers(*values):
        it = iter(values)
        return lambda p: (say(p), next(it))[1]

    # 2. natural-language task entry
    run = start_session_text(project_file, TASK.encode("utf-8"))
    plan = rd.read_json(run / rd.PLAN_FILE)
    approve_session(run, ask=answers("approve", "transmit", "plaintext"), out=say, environ=environ)
    result = run_session(run, out=say, environ=environ)

    head_before = git(repo, "rev-parse", "HEAD")
    stage_before_accept = rd.derive_stage(run)
    decision = accept_session(run, ask=answers("accept"), out=say) if stage_before_accept == "awaiting_acceptance" else None
    server.shutdown()

    (out / "server-requests.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    (out / "transcript.txt").write_text("\n".join(transcript), encoding="utf-8")
    audit = audit_records(run)
    apply = rd.read_json(run / rd.APPLY_FILE) if (run / rd.APPLY_FILE).is_file() else {}
    decision_record = rd.read_json(run / rd.DECISION_FILE) if (run / rd.DECISION_FILE).is_file() else {}
    impl = [e for e in log if e["role"] == "implementer"]
    reviews = [e for e in log if e["role"] != "implementer"]
    status_lines = sorted(git(repo, "status", "--porcelain", "-uall").splitlines())
    text = "\n".join(transcript)
    checks = {
        # setup
        "project_config_v2_no_secret": cfg["schema"] == "aido-agent-session-config.v2"
        and b"dummy-offline-key" not in project_file.read_bytes() and b"AIDO_LITELLM_BASE_URL=" not in project_file.read_bytes(),
        "agent_check_ok": check_ok is True,
        "plan_v3_with_create_and_parameters": plan["schema"] == "aido-agent-session-plan.v3"
        and plan["authority"]["create_paths"] == ["calc/stats/", "tests/"]
        and "parameters" in plan["authority"]["commands"]["test_one"]
        and "parameters" not in plan["authority"]["commands"]["tests"],
        # creation + guard
        "out_of_scope_create_blocked": any(r.get("tool") == "write" and r.get("path") == "setup.py" and r.get("decision") == "blocked" for r in audit),
        "create_in_new_subdir_allowed": any(r.get("tool") == "write" and r.get("path") == "calc/stats/__init__.py" and r.get("decision") == "allowed" for r in audit),
        "parameterized_command_ran": any(r.get("event") == "command_result" and "tests/test_stats.py" in (r.get("argv") or []) for r in audit),
        "unauthorized_argument_refused": any("--rootdir=/" in json.dumps(r) and r.get("decision") == "blocked" for r in audit),
        "tool_schema_has_args": bool(impl) and all(
            "args" in (e["aido_run_command_schema"] or {}).get("properties", {}) for e in impl),
        # review-driven correction
        "status_verified": result["status"] == "verified",
        "one_review_correction": result["correction_rounds_by_trigger"] == {"verification": 0, "review": 1}
        and result["correction_rounds_used"] == 1,
        "two_review_cycles": [c.get("review", {}).get("verdict") for c in result["review_cycles"]] == ["changes_requested", "approve"],
        "implementer_response_preserved": len(result["implementer_responses_to_review"]) == 1
        and "not changed" in (run / result["implementer_responses_to_review"][0]["file"]).read_text(encoding="utf-8"),
        "rereview_saw_prior_context": [e["role"] for e in reviews if e["assistant_msgs"] == 0] == ["review", "re-review"],
        "original_candidate_preserved": (run / "candidates" / "c1").is_dir() and (run / "review").is_dir() and (run / "review-c2").is_dir(),
        "final_candidate_from_cycle_2": result["candidate"]["review_cycle"] == 2
        and result["candidate"]["files"].get("calc/stats/__init__.py", {}).get("kind") == "create",
        "no_fallback": result["correction_fallback"] is None,
        "no_substitution": {e["model"] for e in impl} == {"minimax-m3"} and {e["model"] for e in reviews} == {"qwen3.8-27b"},
        # progress (observed only)
        "progress_shows_tools_and_commands": "BLOCKED" in text and "(observed)" in text and "model reply ended" in text,
        # acceptance
        "acceptance_binds_review_history": bool(decision_record.get("subject", {}).get("review_history")),
        "accepted_applied_verified": decision == "accept" and rd.derive_stage(run) == "accepted_applied_verified",
        "created_and_modified_applied": sorted(apply.get("applied", [])) == ["calc/ops.py", "calc/stats/__init__.py", "tests/test_stats.py"]
        and sorted(apply.get("applied_created", [])) == ["calc/stats/__init__.py", "tests/test_stats.py"]
        and apply.get("created_dirs") == ["calc/stats"],
        "repo_state_exact": status_lines == [" M calc/ops.py", "?? calc/stats/__init__.py", "?? tests/test_stats.py"],
        "applied_bytes_exact": (repo / "calc" / "stats" / "__init__.py").read_text(encoding="utf-8") == STATS_V2,
        "setup_py_not_created": not (repo / "setup.py").exists(),
        "nothing_committed": git(repo, "rev-parse", "HEAD") == head_before and git(repo, "diff", "--cached") == "",
        "dummy_key_not_persisted": not any(b"dummy-offline-key" in p.read_bytes() for p in run.rglob("*") if p.is_file()),
    }
    (out / "checks.json").write_text(json.dumps(checks, indent=1), encoding="utf-8")
    print(json.dumps(checks, indent=1))
    print("agent-check:", *check_lines, sep="\n  ")
    print("run dir:", run)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
