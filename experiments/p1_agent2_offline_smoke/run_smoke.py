"""P1-AGENT-2 offline end-to-end smoke: REAL Pi + real guard, scripted local model.

Exercises, through AIDO's production code and the operator's installed Pi:

1. the reverse pairing: qwen3.8-27b implementer (``thinking_format:
   qwen-chat-template``, mirroring the PO's working Pi entry) and minimax-m3
   reviewer (no reasoning parameter), with a live-shaped correction round;
2. AIDO's verification in a fresh candidate copy and the post-verification
   consistency check;
3. a reviewer-only session (F-3) on the verified candidate by gpt-oss-20b with
   ``tools: none`` and no ``reasoning_effort`` (F-1/F-2), with the implementer
   NOT invoked;
4. acceptance bound to the exact subject, apply, post-apply verification and
   the truthful terminal stage.

It records what Pi ACTUALLY put on the wire for each model (``reasoning_effort``,
``chat_template_kwargs``, ``max_completion_tokens``, tools, ``store``) and
compares it with AIDO's plan-time derivation (F-5).

No real model is contacted and no credential is used (a dummy key is passed to
a 127.0.0.1 server).

Usage (repo root, dev venv):
    .venv\\Scripts\\python.exe experiments\\p1_agent2_offline_smoke\\run_smoke.py --pi-cli-js <cli.js> --node <node.exe> --out <new dir>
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

from ai_dev_orchestrator.agent import locks
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.review_session import approve_review, run_review_session, start_review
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
SECOND = {
    "verdict": "changes_requested",
    "summary": "Second opinion: product() silently accepts non-numeric values.",
    "findings": [{"severity": "major", "category": "correctness", "line": None,
                  "message": "calc/report.py: product(['a']) returns 'a' instead of failing.",
                  "suggested_action": "Decide and document the accepted input types."}],
    "residual_risks": [],
    "human_notes": [],
}


def tool(name, **args):
    return {"name": name, "args": args}


IMPLEMENTER = [
    {"calls": [tool("read", path="calc/ops.py"), tool("read", path="calc/report.py"), tool("read", path="tests/test_calc.py")]},
    {"calls": [tool("edit", path="calc/ops.py", edits=[{"oldText": "    return a + b\n", "newText": "    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"}])]},
    {"calls": [tool("edit", path="calc/report.py", edits=[
        {"oldText": "from calc.ops import add\n", "newText": "from calc.ops import add, mul\n"},
        {"oldText": "    return str(result)\n", "newText": "    return str(result)\n\n\ndef product(values):\n    result = 0\n    for v in values:\n        result = mul(result, v)\n    return str(result)\n"},
    ])]},
    {"calls": [tool("aido_run_command", command_id="tests")]},
    {"text": "Added mul and product. My last test run showed a failure I did not fix."},
    {"calls": [tool("edit", path="calc/report.py", edits=[{"oldText": "def product(values):\n    result = 0\n", "newText": "def product(values):\n    result = 1\n"}])]},
    {"calls": [tool("aido_run_command", command_id="tests")]},
    {"text": "Fixed product's seed (1). All 4 tests pass."},
]
REVIEWER_M3 = [{"calls": [tool("read", path="calc/report.py")]}, {"text": json.dumps(REVIEW)}]
REVIEWER_OSS = [{"text": json.dumps(SECOND)}]
SCRIPTS = {"qwen3.8-27b": IMPLEMENTER, "minimax-m3": REVIEWER_M3, "gpt-oss-20b": REVIEWER_OSS}


def make_handler(log: list):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
            n = sum(1 for m in body["messages"] if m.get("role") == "assistant")
            script = SCRIPTS[body["model"]]
            step = script[min(n, len(script) - 1)]
            log.append({
                "model": body["model"], "assistant_msgs": n,
                "tools": [t["function"]["name"] for t in body.get("tools", [])],
                "body_keys": sorted(body),
                "max_completion_tokens": body.get("max_completion_tokens"),
                "reasoning_effort": body.get("reasoning_effort"),
                "chat_template_kwargs": body.get("chat_template_kwargs"),
                "stream": body.get("stream"),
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
    locks.LOCK_ROOT = out / "locks"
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
    endpoint = {"scheme": "http", "host": "127.0.0.1", "port": port, "base_path": "/v1"}
    config = {
        "schema": "aido-agent-session-config.v1",
        "workspace_path": str(repo),
        "runs_root": str(out / "runs"),
        "editable_paths": ["calc/ops.py", "calc/report.py"],
        "commands": {"tests": {"executable": sys.executable, "args": ["-I", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], "timeout_seconds": 120, "description": "run the frozen pytest suite"}},
        "verification": {"command": "tests"},
        "harness": {"kind": "pi", "node_executable": a.node, "pi_cli_js": a.pi_cli_js},
        "provider": {"kind": "litellm", "endpoint": endpoint, "allow_insecure_http": True},
        # mirrors the PO's working Pi entry for qwen3.8-27b
        "implementer": {"model": "qwen3.8-27b", "context_window": 1000000, "max_output_tokens": 65536, "thinking": "medium",
                        "supports_reasoning_effort": True, "thinking_format": "qwen-chat-template", "budgets": budgets},
        # mirrors the PO's working Pi entry for minimax-m3
        "reviewer": {"model": "minimax-m3", "context_window": 1048576, "max_output_tokens": 65536, "thinking": "medium",
                     "supports_reasoning_effort": False, "tools": "read_only", "budgets": budgets},
        "correction": {"max_rounds": 2},
    }
    review_config = {
        "schema": "aido-agent-review-config.v1",
        "reviewer": {"model": "gpt-oss-20b", "context_window": 131072, "max_output_tokens": 32768, "thinking": "medium",
                     "supports_reasoning_effort": False, "tools": "none", "budgets": budgets},
    }
    (out / "agent.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    (out / "review-gpt-oss.yaml").write_text(yaml.safe_dump(review_config, sort_keys=False), encoding="utf-8")
    (out / "task.md").write_text(TASK, encoding="utf-8")
    environ = {"AIDO_LITELLM_BASE_URL": f"http://127.0.0.1:{port}/v1", "AIDO_LITELLM_API_KEY": "dummy-offline-key"}
    transcript: list[str] = []

    def say(text: str) -> None:
        transcript.append(text)
        print(text)

    def answers(*values):
        it = iter(values)
        return lambda p: (say(p), next(it))[1]

    run = start_session(out / "agent.yaml", out / "task.md")
    plan = rd.read_json(run / rd.PLAN_FILE)
    approve_session(run, ask=answers("approve", "transmit", "plaintext"), out=say, environ=environ)
    result = run_session(run, out=say, environ=environ)
    session_requests = len(log)

    review_dir = start_review(run, out / "review-gpt-oss.yaml")
    review_plan = rd.read_json(review_dir / rd.REVIEW_PLAN_FILE)
    approve_review(review_dir, ask=answers("approve", "transmit", "plaintext"), out=say, environ=environ)
    review_result = run_review_session(review_dir, out=say, environ=environ)
    review_requests = log[session_requests:]

    head_before = git(repo, "rev-parse", "HEAD")
    decision = accept_session(run, ask=answers("accept"), out=say) if rd.derive_stage(run) == "awaiting_acceptance" else None
    server.shutdown()

    (out / "server-requests.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    (out / "transcript.txt").write_text("\n".join(transcript), encoding="utf-8")
    qwen = [e for e in log if e["model"] == "qwen3.8-27b"]
    m3 = [e for e in log if e["model"] == "minimax-m3"]
    oss = [e for e in log if e["model"] == "gpt-oss-20b"]
    decision_record = rd.read_json(run / rd.DECISION_FILE) if (run / rd.DECISION_FILE).is_file() else {}
    checks = {
        "status_verified_after_one_correction": result["status"] == "verified" and result["correction_rounds_used"] == 1,
        "verification_in_fresh_copies": [v["copy_dir"] for v in result["verifications"]] == ["verify/r1", "verify/r2"],
        "candidate_consistent_after_verification": result["verifications"][-1]["candidate_consistent_after_verification"] is True,
        "session_review_valid_m3": result["review"]["status"] == "valid" and result["review"]["model"] == "minimax-m3",
        "candidate_consistent_after_review": result["review"]["candidate_consistent_after_review"] is True,
        # F-5: what Pi actually sent
        "qwen_wire_chat_template_kwargs": bool(qwen) and all(e["chat_template_kwargs"] == {"enable_thinking": True, "preserve_thinking": True} for e in qwen),
        "qwen_wire_no_reasoning_effort": all(e["reasoning_effort"] is None for e in qwen),
        "qwen_plan_derivation_matches_wire": plan["implementer"]["reasoning"]["wire_parameters"] == {"chat_template_kwargs": qwen[0]["chat_template_kwargs"]} if qwen else False,
        "m3_wire_no_reasoning_parameter": bool(m3) and all(e["reasoning_effort"] is None and e["chat_template_kwargs"] is None for e in m3),
        "m3_plan_says_not_sent": plan["reviewer"]["reasoning"]["effect"] == "not_sent",
        "oss_wire_no_reasoning_no_tools": bool(oss) and all(e["reasoning_effort"] is None and e["tools"] == [] for e in oss),
        "max_completion_tokens_per_model": all(e["max_completion_tokens"] == (32768 if e["model"] == "gpt-oss-20b" else 65536) for e in log),
        "streaming_everywhere": all(e["stream"] is True for e in log),
        "no_store_field_when_unsupported": all("store" not in e["body_keys"] for e in log),
        # F-3: reviewer-only session
        "review_only_valid_second_opinion": review_result["status"] == "reviewed" and review_result["review"]["verdict"] == "changes_requested",
        "review_only_reverified_fresh": review_result["verification"]["passed"] is True and review_result["verification"]["copy_dir"] == "verify/review",
        "review_only_no_implementer_call": [e["model"] for e in review_requests] == ["gpt-oss-20b"],
        "review_only_bound_to_candidate": review_plan["subject"]["diff_sha256"] == rd.sha256_hex((run / rd.DIFF_FILE).read_bytes()),
        # acceptance + R-3
        "acceptance_binds_both_reviews": [r["model"] for r in decision_record.get("subject", {}).get("reviews", [])] == ["minimax-m3", "gpt-oss-20b"],
        "accepted_applied_verified": decision == "accept" and rd.derive_stage(run) == "accepted_applied_verified",
        "nothing_committed": git(repo, "rev-parse", "HEAD") == head_before and git(repo, "diff", "--cached") == "",
        "two_files_modified": sorted(git(repo, "status", "--porcelain").splitlines()) == [" M calc/ops.py", " M calc/report.py"],
        "dummy_key_not_persisted": not any(b"dummy-offline-key" in p.read_bytes() for p in run.rglob("*") if p.is_file()),
    }
    (out / "checks.json").write_text(json.dumps(checks, indent=1), encoding="utf-8")
    print(json.dumps(checks, indent=1))
    print("run dir:", run)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
