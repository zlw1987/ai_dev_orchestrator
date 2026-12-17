"""P1-AUTOPLAN-1 offline end-to-end smoke: REAL Pi + real guard, scripted local model.

Exercises the planned daily workflow through AIDO's production code and the
operator's installed Pi, against a synthetic repository, with ONE planning
project profile and TWO different natural-language requests:

1. onboarding: ``build_project_config(planner=...)`` + ``write_project`` (the
   code behind ``agent-init --planning``) with the PO's primary pairing
   (qwen3.8-27b plans and implements, minimax-m3 reviews), a mandatory test
   target and a protected path; ``check_project``; a project planning consent;
2. request A: the read-only planner (real Pi, tools read/ls only) reads the
   repository, tries a write and a command it does not have, first returns an
   unusable (fenced) plan, is told why in the same session and returns a valid
   plan; the human types ``ok``; the ONE session approval; the implementer
   (same served model, implementer role) edits, creates a test, is refused an
   argument-less ``test_one`` (min_args), runs a targeted test, is blocked on
   a file outside the task scope, the human allows it, the same Pi session
   resumes and changes it; AIDO verifies exactly the planned targets in a
   fresh copy; minimax-m3 reviews; the human accepts; post-apply verification;
3. the operator commits (simulated), then request B on the SAME profile, with
   a different file scope and different tests, end to end.

No real model is contacted and no credential is used (a dummy key is passed to
a 127.0.0.1 server). Nothing is committed by AIDO.

Usage (repo root, dev venv):
    .venv\\Scripts\\python.exe experiments\\p1_autoplan_offline_smoke\\run_smoke.py --pi-cli-js <cli.js> --node <node.exe> --out <new dir>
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
from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import projects
from ai_dev_orchestrator.agent import prompts as pr
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.config import load_agent_config
from ai_dev_orchestrator.agent.session import accept_session, approve_session, run_session

OPS = "def add(a, b):\n    return a + b\n"
FMT = "def fmt(x):\n    return str(x)\n"
TEST_OPS = "from calc import ops\n\n\ndef test_add():\n    assert ops.add(2, 3) == 5\n"
TEST_FMT = "from calc import fmt\n\n\ndef test_fmt():\n    assert fmt.fmt(3) == '3'\n"
TEST_SUB = "from calc import ops\n\n\ndef test_sub():\n    assert ops.sub(5, 3) == 2\n"
TEST_PAD = "from calc import fmt\n\n\ndef test_pad():\n    assert fmt.pad(3, 3) == '  3'\n"
REQ_A = "Add sub(a, b) to the calc package: it returns a minus b. Also make fmt() able to show the result. (TASK-A)\n"
REQ_B = "Add pad(x, n) to calc/fmt.py: right-align str(x) to width n. Test it. (TASK-B)\n"
APPROVE = json.dumps({"verdict": "approve", "summary": "Correct and tested.", "findings": [],
                      "residual_risks": [], "human_notes": []})


def plan_text(**kw) -> str:
    body = {
        "objective": kw["objective"],
        "acceptance_criteria": kw["criteria"],
        "modify": [{"path": p, "reason": r} for p, r in kw["modify"]],
        "create": [{"path": p, "reason": r} for p, r in kw.get("create", [])],
        "verification_targets": [{"target": t, "reason": "covers the change"} for t in kw["targets"]],
        "commands": [],
        "approach": kw.get("approach", ["Edit the module, add a test, run it."]),
        "uncertainties": kw.get("uncertainties", []),
        "questions": [],
    }
    return "Here is my plan.\n" + pr.PLAN_BEGIN + "\n" + json.dumps(body, indent=1) + "\n" + pr.PLAN_END + "\n"


PLAN_A = plan_text(
    objective="Add calc.ops.sub(a, b) returning a - b, covered by a new pytest module.",
    criteria=["ops.sub(5, 3) == 2", "existing behaviour unchanged"],
    modify=[("calc/ops.py", "sub belongs next to add")],
    create=[("tests/test_sub.py", "a test for sub")],
    targets=["tests/test_sub.py"],
    uncertainties=["'make fmt() able to show the result' is vague; fmt already formats any value."],
)
PLAN_B = plan_text(
    objective="Add calc.fmt.pad(x, n) returning str(x).rjust(n), covered by a test.",
    criteria=["fmt.pad(3, 3) == '  3'"],
    modify=[("calc/fmt.py", "pad belongs with fmt")],
    create=[("tests/test_pad.py", "a test for pad")],
    targets=["tests/test_pad.py", "tests/test_fmt.py"],
)


def tool(name, **args):
    return {"name": name, "args": args}


SCRIPTS = {
    ("planner", "A"): [
        {"calls": [tool("read", path="CLAUDE.md"), tool("read", path="calc/ops.py")]},
        # tools the planner does not have: never executed
        {"calls": [tool("write", path="calc/ops.py", content="hacked\n"), tool("aido_run_command", command_id="tests")]},
        {"text": "```json\n{\"objective\": \"x\"}\n```"},  # unusable: rejected, never repaired
        {"text": PLAN_A},
    ],
    ("planner", "B"): [
        {"calls": [tool("read", path="calc/fmt.py")]},
        {"text": PLAN_B},
    ],
    ("implementer", "A"): [
        {"calls": [tool("read", path="calc/ops.py")]},
        {"calls": [tool("edit", path="calc/ops.py", edits=[{"oldText": "    return a + b\n",
                                                             "newText": "    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"}])]},
        {"calls": [tool("write", path="tests/test_sub.py", content=TEST_SUB)]},
        {"calls": [tool("aido_run_command", command_id="test_one")]},  # no target: refused (min_args)
        {"calls": [tool("aido_run_command", command_id="test_one", args=["tests/test_sub.py"])]},
        {"calls": [tool("write", path="calc/fmt.py", content=FMT + "\n\ndef fmt_diff(a, b):\n    return fmt(a - b)\n")]},  # blocked
        {"text": "Added sub and tests/test_sub.py (passing). I also need calc/fmt.py to add fmt_diff; it was blocked."},
        # --- resumed after the human allowed calc/fmt.py ---
        {"calls": [tool("edit", path="calc/fmt.py", edits=[{"oldText": "    return str(x)\n",
                                                             "newText": "    return str(x)\n\n\ndef fmt_diff(a, b):\n    return fmt(a - b)\n"}])]},
        {"calls": [tool("aido_run_command", command_id="test_one", args=["tests/test_sub.py", "tests/test_fmt.py"])]},
        {"text": "Added fmt_diff to calc/fmt.py; tests pass."},
    ],
    ("implementer", "B"): [
        {"calls": [tool("edit", path="calc/fmt.py", edits=[{"oldText": "    return str(x)\n",
                                                             "newText": "    return str(x)\n\n\ndef pad(x, n):\n    return str(x).rjust(n)\n"}])]},
        {"calls": [tool("write", path="tests/test_pad.py", content=TEST_PAD)]},
        {"calls": [tool("aido_run_command", command_id="test_one", args=["tests/test_pad.py"])]},
        {"text": "Added pad and tests/test_pad.py; it passes."},
    ],
    ("reviewer", "A"): [{"text": APPROVE}],
    ("reviewer", "B"): [{"text": APPROVE}],
}


def make_handler(log: list):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
            n = sum(1 for m in body["messages"] if m.get("role") == "assistant")
            tools = [t["function"]["name"] for t in body.get("tools", [])]
            # minimax-m3 only reviews here; qwen3.8-27b plans (read-only tools) and implements (write tool).
            role = "reviewer" if body["model"] == "minimax-m3" else ("implementer" if "write" in tools else "planner")
            task = "B" if "TASK-B" in json.dumps(body["messages"]) else "A"
            script = SCRIPTS[(role, task)]
            step = script[min(n, len(script) - 1)]
            log.append({"model": body["model"], "role": role, "task": task, "assistant_msgs": n, "tools": tools,
                        "chat_template_kwargs": body.get("chat_template_kwargs"),
                        "reasoning_effort": body.get("reasoning_effort")})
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
                    {"index": i, "id": f"call_{role}_{task}_{n}_{i}", "type": "function",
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
    for d in ("calc", "tests"):
        (repo / d).mkdir(parents=True)
    git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Smoke"), ("user.email", "smoke@example.invalid"), ("commit.gpgsign", "false"),
                 ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    files = {"calc/__init__.py": "", "calc/ops.py": OPS, "calc/fmt.py": FMT, "tests/test_ops.py": TEST_OPS,
             "tests/test_fmt.py": TEST_FMT, "pytest.ini": "[pytest]\npythonpath = .\n",
             ".gitignore": "__pycache__/\n.pytest_cache/\n", "README.md": "calc\n",
             "CLAUDE.md": "Keep functions small; every function has a pytest test.\n", "setup.py": "# packaging\n"}
    for rel, text in files.items():
        (repo / rel).write_text(text, encoding="utf-8", newline="")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "baseline")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log: list = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(log))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    # 1. onboarding (the code behind agent-init --planning)
    cfg = projects.build_project_config(
        workspace=str(repo), python=sys.executable, test_runner="pytest", tests_dir="tests",
        editable=["calc/"], create=["tests/"], implementer="qwen3.8-27b", reviewer="minimax-m3",
        endpoint=f"http://127.0.0.1:{port}/v1", allow_insecure_http=True,
        node=a.node, pi_cli_js=a.pi_cli_js, tools_bin_dir=None,
        runs_root=str(out / "runs"), max_rounds=1, on_review="auto", test_timeout_seconds=120,
        planner="qwen3.8-27b", mandatory_targets=["tests/test_ops.py"], protected_paths=["setup.py"],
    )
    for role in ("implementer", "reviewer", "planner"):
        cfg[role]["budgets"] = {"wall_clock_seconds": 300, "idle_timeout_seconds": 120, "max_turns": 30,
                                "max_tool_calls": 40, "max_command_runs": 10 if role == "implementer" else 0}
    profile = projects.write_project("smoke", cfg)
    profile_bytes = profile.read_bytes()
    environ = {"AIDO_LITELLM_BASE_URL": f"http://127.0.0.1:{port}/v1", "AIDO_LITELLM_API_KEY": "dummy-offline-key"}
    check_ok, check_lines = projects.check_project(profile, environ)

    transcript: list[str] = []

    def say(text: str) -> None:
        transcript.append(text)
        print(text)

    def answers(*values):
        it = iter(values)
        return lambda p: (say(p), next(it))[1]

    consent = pl.grant_consent(profile, ask=answers("grant", "transmit", "plaintext"), out=say, environ=environ)

    # 2. request A
    run_a = pl.plan_task(profile, REQ_A.encode(), ask=answers("ok"), out=say, environ=environ)
    approve_session(run_a, ask=answers("approve", "transmit", "plaintext"), out=say, environ=environ)
    result_a = run_session(run_a, out=say, environ=environ, ask=answers("allow"))
    decision_a = accept_session(run_a, ask=answers("accept"), out=say)
    stage_a = rd.derive_stage(run_a)
    status_a = sorted(git(repo, "status", "--porcelain", "-uall").splitlines())
    config_a, _ = load_agent_config(run_a / rd.CONFIG_FILE)
    planning_a = Path(rd.read_json(run_a / pl.RUN_PLANNING_REF)["planning_dir"])
    round_a = rd.read_json(planning_a / "rounds" / "p1.json")
    # the operator commits task A
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "task A (operator commit)")

    # 3. request B, same profile
    run_b = pl.plan_task(profile, REQ_B.encode(), ask=answers("ok"), out=say, environ=environ)
    approve_session(run_b, ask=answers("approve", "transmit", "plaintext"), out=say, environ=environ)
    result_b = run_session(run_b, out=say, environ=environ, ask=answers())
    decision_b = accept_session(run_b, ask=answers("accept"), out=say)
    config_b, _ = load_agent_config(run_b / rd.CONFIG_FILE)
    server.shutdown()

    (out / "server-requests.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
    (out / "transcript.txt").write_text("\n".join(transcript), encoding="utf-8")
    audit_a = audit_records(run_a)
    planner_audit = [json.loads(l) for p in sorted(planning_a.glob("rounds/*/audit.jsonl"))
                     for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    pi_not_found = sum(
        1 for p in planning_a.glob("rounds/*/events.jsonl") for l in p.read_text(encoding="utf-8").splitlines()
        if '"tool_execution_end"' in l and ("Tool write not found" in l or "Tool aido_run_command not found" in l)
    )
    planners = [e for e in log if e["role"] == "planner"]
    impls = [e for e in log if e["role"] == "implementer"]
    reviews = [e for e in log if e["role"] == "reviewer"]
    verif_a = rd.read_json(run_a / "verification" / f"{result_a['candidate']['verified_by']}.json")
    verif_b = rd.read_json(run_b / "verification" / f"{result_b['candidate']['verified_by']}.json")
    scope_dec = rd.read_json(run_a / "scope-expansions" / "01.json") if (run_a / "scope-expansions" / "01.json").is_file() else {}
    checks = {
        "profile_v3_no_secret": cfg["schema"] == "aido-agent-session-config.v3"
        and b"dummy-offline-key" not in profile_bytes and b"AIDO_LITELLM_BASE_URL=" not in profile_bytes,
        "agent_check_ok": check_ok is True,
        "consent_granted": consent == "granted",
        "planner_read_only_tools": bool(planners) and all(set(e["tools"]) <= {"read", "ls", "grep", "find"} for e in planners),
        "planner_is_qwen_with_template_kwargs": {e["model"] for e in planners} == {"qwen3.8-27b"}
        and all(e["chat_template_kwargs"] for e in planners),
        "planner_unavailable_tools_did_nothing": (repo / "calc" / "ops.py").read_text(encoding="utf-8").startswith("def add")
        and not any(r.get("decision") == "allowed" and r.get("tool") in ("write", "edit", "aido_run_command") for r in planner_audit)
        and pi_not_found >= 2,
        "reviewer_valid_on_first_attempt": [x["classification"] for x in result_a["review"]["attempts"]] == ["valid_review"]
        and [x["classification"] for x in result_b["review"]["attempts"]] == ["valid_review"],
        "planner_unusable_reply_rejected_then_valid": [x["classification"] for x in round_a["attempts"]] == ["rejected_envelope", "valid_plan"],
        "planning_copy_consistent": round_a["planning_copy_consistent"] is True and not (planning_a / "workspace").exists(),
        "task_a_scope": config_a.editable_paths == ["calc/ops.py"] and config_a.create_paths == ["tests/test_sub.py"],
        "task_a_verification_targets": verif_a["argv"][-2:] == ["tests/test_ops.py", "tests/test_sub.py"] and verif_a["passed"],
        "zero_arg_test_one_refused": any(r.get("decision") == "blocked" and r.get("command_id") == "test_one"
                                         and "at least 1" in r.get("reason", "") for r in audit_a),
        "targeted_test_one_ran": any(r.get("event") == "command_result" and "tests/test_sub.py" in (r.get("argv") or []) for r in audit_a),
        "out_of_task_scope_write_blocked": any(r.get("tool") == "write" and r.get("path") == "calc/fmt.py"
                                               and r.get("decision") == "blocked" for r in audit_a),
        "scope_decision_recorded": scope_dec.get("decision") == "allow" and scope_dec.get("typed") == "allow",
        "same_session_resumed": [r["trigger"] for r in result_a["implementer_rounds"]] == ["initial", "scope"],
        "task_a_candidate": sorted(result_a["candidate"]["files"]) == ["calc/fmt.py", "calc/ops.py", "tests/test_sub.py"],
        "task_a_accepted_verified": decision_a == "accept" and stage_a == "accepted_applied_verified",
        "task_a_repo_state": status_a == [" M calc/fmt.py", " M calc/ops.py", "?? tests/test_sub.py"],
        "task_b_scope_differs": config_b.editable_paths == ["calc/fmt.py"] and config_b.create_paths == ["tests/test_pad.py"],
        "task_b_verification_targets": verif_b["argv"][-3:] == ["tests/test_ops.py", "tests/test_pad.py", "tests/test_fmt.py"]
        and verif_b["passed"],
        "task_b_accepted_verified": decision_b == "accept" and rd.derive_stage(run_b) == "accepted_applied_verified",
        "models_by_role": {e["model"] for e in impls} == {"qwen3.8-27b"} and {e["model"] for e in reviews} == {"minimax-m3"},
        "reviews_valid": result_a["review"]["verdict"] == "approve" and result_b["review"]["verdict"] == "approve",
        "profile_unchanged_between_tasks": profile.read_bytes() == profile_bytes,
        "consent_reused_for_b": rd.read_json(Path(rd.read_json(run_b / pl.RUN_PLANNING_REF)["planning_dir"]) / pl.AUTHORITY_FILE)["kind"] == "project_consent",
        "nothing_committed_by_aido": git(repo, "log", "--format=%s", "-1") == "task A (operator commit)\n"
        and git(repo, "diff", "--cached") == "",
        "dummy_key_not_persisted": not any(b"dummy-offline-key" in p.read_bytes()
                                           for root in (run_a, run_b, planning_a) for p in root.rglob("*") if p.is_file()),
    }
    (out / "checks.json").write_text(json.dumps(checks, indent=1), encoding="utf-8")
    print(json.dumps(checks, indent=1))
    print("agent-check:", *check_lines, sep="\n  ")
    print("runs:", run_a, run_b)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
