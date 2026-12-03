"""P1-AGENT-1 offline end-to-end smoke: real Pi + real guard, fake local model.

Runs the complete supervised agent session (start -> approve -> run -> accept)
through AIDO's production code and the operator's REAL installed Pi harness,
with a scripted OpenAI-compatible fake model server on 127.0.0.1. No real model
is contacted and no credential is used (a dummy key is passed).

Exercised for real: Pi launch with AIDO's isolated agent dir, JSON event
stream supervision, the guard extension (path policy, blocked writes, the
aido_run_command tool with a real test run), AIDO's own verification, one
correction round continuing the Pi session after an AIDO-observed failure, a
read-only reviewer session with strict JSON parsing, and the acceptance apply
into a disposable Git repository.

Usage (from the repo root, dev venv):
    .venv\\Scripts\\python.exe experiments\\p1_agent_offline_smoke\\run_smoke.py --pi-cli-js <cli.js> --node <node.exe> --out <dir>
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

import yaml

from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.session import accept_session, approve_session, run_session, start_session

OPS = "def add(a, b):\n    return a + b\n"
REPORT = (
    "from calc.ops import add\n\n\n"
    "def total(values):\n    result = 0\n    for v in values:\n        result = add(result, v)\n    return str(result)\n"
)
TESTS = (
    "from calc import ops, report\n\n\n"
    "def test_add():\n    assert ops.add(2, 3) == 5\n\n\n"
    "def test_mul():\n    assert ops.mul(3, 4) == 12\n\n\n"
    "def test_total():\n    assert report.total([1, 2, 3]) == '6'\n\n\n"
    "def test_product():\n    assert report.product([2, 3, 4]) == '24'\n"
)
TASK = (
    "# Add multiplication to calc\n\n"
    "Add `mul(a, b)` to `calc/ops.py`, and add `product(values)` to `calc/report.py` that\n"
    "multiplies all values using `mul` and returns the result as a string (like `total`).\n"
    "The frozen test suite in tests/ must pass.\n"
)

REVIEW = {
    "verdict": "approve",
    "summary": "mul and product implement the task; tests cover both.",
    "findings": [],
    "residual_risks": ["product([]) returns '1' (empty product); not specified by the task."],
    "human_notes": [],
}


def tool(name, **args):
    return {"name": name, "args": args}


# Implementer script, indexed by the number of assistant messages already in
# the request. Round 1 ends after a buggy product (seed 0) that the agent's own
# test run shows failing; AIDO's verification fails too; round 2 (continued
# session, history included) fixes it.
IMPLEMENTER = [
    {"calls": [tool("read", path="calc/ops.py"), tool("read", path="calc/report.py"), tool("read", path="tests/test_calc.py")]},
    {"calls": [tool("write", path="tests/test_calc.py", content="def test_x():\n    pass\n")]},  # must be blocked
    {"calls": [tool("edit", path="calc/ops.py", edits=[{"oldText": "    return a + b\n", "newText": "    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"}])]},
    {"calls": [tool("edit", path="calc/report.py", edits=[
        {"oldText": "from calc.ops import add\n", "newText": "from calc.ops import add, mul\n"},
        {"oldText": "    return str(result)\n", "newText": "    return str(result)\n\n\ndef product(values):\n    result = 0\n    for v in values:\n        result = mul(result, v)\n    return str(result)\n"},
    ])]},
    {"calls": [tool("aido_run_command", command_id="tests")]},
    {"text": "Added mul and product. (I stopped here; my last test run showed a failure I did not fix.)"},
    # correction round 2 (continued session)
    {"calls": [tool("edit", path="calc/report.py", edits=[{"oldText": "def product(values):\n    result = 0\n", "newText": "def product(values):\n    result = 1\n"}])]},
    {"calls": [tool("aido_run_command", command_id="tests")]},
    {"text": "Fixed product's seed (1, the multiplicative identity). All 4 tests pass."},
]
REVIEWER = [
    {"calls": [tool("read", path="calc/report.py"), tool("write", path="calc/report.py", content="x")]},
    {"text": json.dumps(REVIEW)},
]


def make_handler(log: list):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
            n = sum(1 for m in body["messages"] if m.get("role") == "assistant")
            script = IMPLEMENTER if body["model"] == "minimax-m3" else REVIEWER
            step = script[min(n, len(script) - 1)]
            log.append({
                "model": body["model"], "assistant_msgs": n, "tools": [t["function"]["name"] for t in body.get("tools", [])],
                "auth_header": bool(self.headers.get("authorization")), "body_keys": sorted(body),
                "max_completion_tokens": body.get("max_completion_tokens"), "reasoning_effort": body.get("reasoning_effort"),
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
                    {"index": i, "id": f"call_{n}_{i}", "type": "function",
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pi-cli-js", required=True)
    ap.add_argument("--node", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    repo = out / "repo"
    (repo / "calc").mkdir(parents=True)
    (repo / "tests").mkdir()
    git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Smoke"), ("user.email", "smoke@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    (repo / "calc" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "calc" / "ops.py").write_text(OPS, encoding="utf-8", newline="")
    (repo / "calc" / "report.py").write_text(REPORT, encoding="utf-8", newline="")
    (repo / "tests" / "test_calc.py").write_text(TESTS, encoding="utf-8", newline="")
    # `python -I` does not put the repo root on sys.path; pytest's own ini does.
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

    budgets = {"wall_clock_seconds": 300, "idle_timeout_seconds": 120, "max_turns": 20, "max_tool_calls": 40, "max_command_runs": 5}
    config = {
        "schema": "aido-agent-session-config.v1",
        "workspace_path": str(repo),
        "runs_root": str(out / "runs"),
        "editable_paths": ["calc/ops.py", "calc/report.py"],
        "commands": {"tests": {"executable": sys.executable, "args": ["-I", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], "timeout_seconds": 120, "description": "run the frozen pytest suite"}},
        "verification": {"command": "tests"},
        "harness": {"kind": "pi", "node_executable": a.node, "pi_cli_js": a.pi_cli_js},
        "provider": {"kind": "litellm", "endpoint": {"scheme": "http", "host": "127.0.0.1", "port": port, "base_path": "/v1"}, "allow_insecure_http": True},
        "implementer": {"model": "minimax-m3", "context_window": 1048576, "max_output_tokens": 65536, "supports_reasoning_effort": False, "budgets": budgets},
        "reviewer": {"model": "gpt-oss-20b", "context_window": 131072, "max_output_tokens": 32768, "thinking": "low", "supports_reasoning_effort": True, "budgets": budgets},
        "correction": {"max_rounds": 2},
    }
    (out / "agent.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    (out / "task.md").write_text(TASK, encoding="utf-8")
    environ = {"AIDO_LITELLM_BASE_URL": f"http://127.0.0.1:{port}/v1", "AIDO_LITELLM_API_KEY": "dummy-offline-key"}
    transcript: list[str] = []

    def say(text: str) -> None:
        transcript.append(text)
        print(text)

    run = start_session(out / "agent.yaml", out / "task.md")
    answers = iter(["approve", "transmit", "plaintext"])
    approve_session(run, ask=lambda p: (say(p), next(answers))[1], out=say, environ=environ)
    result = run_session(run, out=say, environ=environ)
    head_before = git(repo, "rev-parse", "HEAD")
    decision = None
    if rd.derive_stage(run) == "awaiting_acceptance":
        decision = accept_session(run, ask=lambda p: (say(p), "accept")[1], out=say)
    server.shutdown()

    (out / "server-requests.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    (out / "transcript.txt").write_text("\n".join(transcript), encoding="utf-8")
    impl_audit = [json.loads(l) for l in (run / "rounds" / "r1-implementer" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    rev_audit = [json.loads(l) for l in (run / "review" / "attempt-1" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    checks = {
        "status_verified": result["status"] == "verified",
        "one_correction_round": result["correction_rounds_used"] == 1,
        "verifications_fail_then_pass": [v["passed"] for v in result["verifications"]] == [False, True],
        "guard_loaded_both_roles": impl_audit[0]["event"] == "guard_loaded" and rev_audit[0]["event"] == "guard_loaded",
        "frozen_test_write_blocked": any(r.get("decision") == "blocked" and r.get("path") == "tests/test_calc.py" for r in impl_audit),
        # write is not even declared to the reviewer, so Pi refuses it before the guard sees it
        "reviewer_write_refused": any(
            e.get("type") == "tool_execution_end" and e.get("toolName") == "write" and e.get("isError")
            for e in map(json.loads, (run / "review" / "attempt-1" / "events.jsonl").read_text(encoding="utf-8").splitlines())
        ),
        "agent_ran_tests_via_guard": any(r.get("event") == "command_result" for r in impl_audit),
        "review_valid_approve": result["review"]["status"] == "valid" and result["review"]["verdict"] == "approve",
        "accepted_and_applied": decision == "accept" and rd.derive_stage(run) == "accepted_applied",
        "post_apply_verification_passed": (run / rd.APPLY_FILE).is_file() and rd.read_json(run / rd.APPLY_FILE)["post_apply_verification"]["passed"],
        "nothing_committed": git(repo, "rev-parse", "HEAD") == head_before and git(repo, "diff", "--cached") == "",
        "two_files_modified": sorted(git(repo, "status", "--porcelain").splitlines()) == [" M calc/ops.py", " M calc/report.py"],
        "dummy_key_not_persisted": not any(b"dummy-offline-key" in p.read_bytes() for p in run.rglob("*") if p.is_file()),
        "implementer_tools_declared": log[0]["tools"] == ["read", "ls", "edit", "write", "aido_run_command"],
        "reviewer_tools_read_only": all(e["tools"] == ["read", "ls"] for e in log if e["model"] == "gpt-oss-20b"),
        "no_store_field_for_minimax": all("store" not in e["body_keys"] for e in log if e["model"] == "minimax-m3"),
    }
    (out / "checks.json").write_text(json.dumps(checks, indent=1), encoding="utf-8")
    print(json.dumps(checks, indent=1))
    print("run dir:", run)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
