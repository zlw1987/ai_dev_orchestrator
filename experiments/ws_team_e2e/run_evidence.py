"""Consolidated end-to-end evidence for Workspace Mode with WS-A10..A15:
endpoint discovery and the combined catalog, role binding, planner
clarification (answered, and skipped-but-unresolved), multiple reviewers with
the all-required gate, bounded correction, multi-step execution, review
recovery (pause) and resume -- through the REAL CLI commands, offline.

What is real here: the ``ai-dev-orchestrator`` Typer app and its commands
(``agent-endpoints``, ``agent-workspace``, ``agent-team``, ``agent-do``),
HTTP model discovery against two local scripted OpenAI-compatible endpoints
(127.0.0.1), the workspace profile, the workspace authorization, planning,
the Pi launch/supervision path, AIDO's verification (real pytest in fresh
copies), the team review and merge, acceptance and the per-file apply into a
dirty synthetic Git workspace.

What is scripted: the model behaviour. The Pi CLI is the repository's scripted
stand-in (tests/agent_fake_pi.py), so no model is called and no source leaves
this machine. ``agent-do`` is driven in-process with typed answers
(CliRunner); its terminal check is the only thing bypassed.

Everything lives in a fresh temporary directory with its own LOCALAPPDATA, so
the operator's real AIDO home, projects and authorizations are never touched.

Usage (from the repository root):
    .venv\\Scripts\\python.exe experiments\\ws_team_e2e\\run_evidence.py [evidence_dir]
"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = Path(tempfile.mkdtemp(prefix="aido-ws-team-e2e-"))
os.environ["LOCALAPPDATA"] = str(WORK / "localappdata")  # before any AIDO import: isolated AIDO home
for name in [n for n in os.environ if n.startswith("AIDO_")]:
    del os.environ[name]  # prove no AIDO_LITELLM_* (or anything else) is needed
KEY_A = "scripted-alpha-key-" + hashlib.sha256(str(WORK).encode()).hexdigest()[:12]
os.environ["AIDO_EP_ALPHA_KEY"] = KEY_A

from typer.testing import CliRunner  # noqa: E402

from ai_dev_orchestrator.agent import commands as cmds  # noqa: E402
from ai_dev_orchestrator.agent import prompts as pr  # noqa: E402
from ai_dev_orchestrator.agent import workspace_mode as wm  # noqa: E402
from ai_dev_orchestrator.cli import app  # noqa: E402

EVIDENCE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)
TRANSCRIPT: list[str] = []
REQUESTS: list[dict] = []


def log(text: str = "") -> None:
    print(text)
    TRANSCRIPT.append(text)


# -- two scripted OpenAI-compatible endpoints ---------------------------------------------


def serve(name: str, models: list[dict], *, key: str | None, prefix: str):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            auth = self.headers.get("Authorization", "")
            REQUESTS.append({"endpoint": name, "path": self.path,
                             "authorization": ("Bearer <AIDO_EP_ALPHA_KEY value>" if auth == f"Bearer {KEY_A}" else auth)})
            if self.path != f"{prefix}/models":
                self.send_response(404); self.end_headers(); return
            if key is not None and auth != f"Bearer {key}":
                self.send_response(401); self.end_headers(); return
            body = json.dumps({"object": "list", "data": models}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# -- a dirty synthetic workspace ----------------------------------------------------------

OPS = "def add(a, b):\n    return a + b\n"
OPS_BUGGY = OPS + "\n\ndef sub(a, b):\n    return a + b\n"
OPS_GOOD = OPS + "\n\ndef sub(a, b):\n    return a - b\n"
TEST_WEAK = "from calc import ops\n\n\ndef test_sub():\n    assert ops.sub(2, 0) == 2\n"
TEST_GOOD = "from calc import ops\n\n\ndef test_sub():\n    assert ops.sub(5, 3) == 2\n    assert ops.sub(2, 0) == 2\n"
OPS_MUL = OPS_GOOD + "\n\ndef mul(a, b):\n    return a * b\n"
TEST_MUL = "from calc import ops\n\n\ndef test_mul():\n    assert ops.mul(3, 4) == 12\n"
OPS_DIV = OPS_MUL + "\n\ndef div(a, b):\n    return a / b\n"
TEST_DIV = "from calc import ops\n\n\ndef test_div():\n    assert ops.div(12, 4) == 3\n"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def make_repo() -> Path:
    repo = WORK / "calc-project"
    (repo / "calc").mkdir(parents=True)
    (repo / "tests").mkdir()
    git(repo, "init", "-q")
    for k, v in (("user.name", "AIDO Evidence"), ("user.email", "e@example.invalid"), ("commit.gpgsign", "false"),
                 ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    files = {"calc/__init__.py": "", "calc/ops.py": OPS, "tests/__init__.py": "",
             "tests/test_ops.py": "from calc import ops\n\n\ndef test_add():\n    assert ops.add(2, 3) == 5\n",
             "README.md": "calc\n", ".gitignore": "*.log\n"}
    for rel, text in files.items():
        (repo / rel).write_text(text, encoding="utf-8", newline="")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "initial")
    # The human's own uncommitted and untracked work, plus a credential file.
    (repo / "README.md").write_text("calc\n\nWORK IN PROGRESS by the human\n", encoding="utf-8", newline="")
    (repo / "notes.md").write_text("- untracked human notes\n", encoding="utf-8", newline="")
    (repo / ".env").write_text("API_TOKEN=never-copied\n", encoding="utf-8")
    return repo


def plan_reply(modify, create, targets, questions=(), steps=None) -> str:
    body = {"objective": "Do the task.", "acceptance_criteria": ["The behaviour exists and is tested."],
            "modify": [{"path": p, "reason": "needed"} for p in modify],
            "create": [{"path": p, "reason": "new test"} for p in create],
            "verification_targets": [{"target": t, "reason": "covers it"} for t in targets],
            "commands": [], "approach": ["Change the module, add a test."], "uncertainties": [],
            "questions": list(questions)}
    if steps:
        body["steps"] = steps
    return f"I inspected the workspace.\n{pr.PLAN_BEGIN}\n{json.dumps(body, indent=1)}\n{pr.PLAN_END}\n"


def review(verdict: str, findings=()) -> str:
    return json.dumps({"verdict": verdict, "summary": f"{verdict}.", "findings": list(findings),
                       "residual_risks": [], "human_notes": []})


def cli(args: list[str], answers: list[str] | None = None) -> int:
    log(f"\n> ai-dev-orchestrator {' '.join(args)}")
    if answers:
        log(f"  (typed answers: {answers})")
    result = CliRunner().invoke(app, args, input="".join(a + "\n" for a in answers or []))
    for line in (result.output or "").rstrip().splitlines():
        log("  " + line)
    if result.exception and not isinstance(result.exception, SystemExit):
        log(f"  EXCEPTION {type(result.exception).__name__}: {result.exception}")
    log(f"  [exit {result.exit_code}]")
    return result.exit_code


def main() -> int:
    cmds._require_terminal = lambda: None  # driven with typed answers instead of a console
    a = serve("alpha", [{"id": "minimax-m3"}, {"id": "shared-model", "max_model_len": 65536}], key=KEY_A, prefix="/v1")
    b = serve("beta", [{"id": "shared-model"}, {"id": "qwen3.8-27b"}], key=None, prefix="")
    pa, pb = a.server_address[1], b.server_address[1]
    repo = make_repo()
    fake = WORK / "tools" / "fake_pi" / "cli.js.py"
    fake.parent.mkdir(parents=True)
    shutil.copy(ROOT / "tests" / "agent_fake_pi.py", fake)
    log(f"AIDO Workspace Mode (WS-A10..A15) end-to-end evidence; work dir {WORK}; isolated LOCALAPPDATA")
    log(f"scripted endpoint alpha http://127.0.0.1:{pa}/v1 (requires its key); beta http://127.0.0.1:{pb} (keyless)")
    log("No AIDO_LITELLM_* variable is set in this process.")
    rc = {}

    log("\n=== 1. Endpoint registry and combined catalog ===")
    rc["add_alpha"] = cli(["agent-endpoints", "--add", "alpha", "--url", f"http://127.0.0.1:{pa}/v1", "--name", "Alpha GPU (scripted)",
                           "--key-env", "AIDO_EP_ALPHA_KEY", "--allow-http"])
    rc["add_beta"] = cli(["agent-endpoints", "--add", "beta", "--url", f"http://127.0.0.1:{pb}", "--allow-http"])
    rc["refresh"] = cli(["agent-endpoints", "--refresh"])
    rc["catalog"] = cli(["agent-endpoints", "--catalog"])
    log("\n--- beta goes down: alpha's models stay, beta's last list is kept and marked stale ---")
    b.shutdown(); b.server_close()
    cli(["agent-endpoints", "--refresh"])
    cli(["agent-endpoints", "--list"])
    cli(["agent-endpoints", "--catalog"])
    cli(["agent-endpoints", "--add-model", "nemotron-3-super@alpha", "--context", "128000"])

    log("\n=== 2. Machine defaults, workspace profile, role team ===")
    wm.write_defaults(endpoint={"scheme": "http", "host": "127.0.0.1", "port": pa, "base_path": "/v1"},
                      planner="minimax-m3", implementer="qwen3.8-27b", reviewer="minimax-m3",
                      harness={"node_executable": sys.executable, "pi_cli_js": str(fake)})
    log("(machine defaults written with the scripted Pi as the harness: wm.write_defaults)")
    rc["init"] = cli(["agent-workspace", "--workspace", str(repo), "--init", "--python", sys.executable])
    rc["team"] = cli(["agent-team", "--workspace", str(repo), "--planner", "minimax-m3@alpha", "--implementer", "qwen3.8-27b@beta",
                      "--reviewer", "minimax-m3@alpha", "--reviewer", "shared-model@beta"])
    cli(["agent-team", "--workspace", str(repo), "--show"])
    rc["check"] = cli(["agent-workspace", "--workspace", str(repo), "--check"])
    profile = wm.profile_path_for(str(repo))
    import yaml

    prof = yaml.safe_load(profile.read_text(encoding="utf-8"))
    kind = prof["commands"][prof["planning"]["verify_with"]]["parameters"]["kind"]
    target = "tests/test_sub.py" if kind == "pytest_node" else "tests.test_sub"

    log("\n=== 3. Task 1: the planner asks first; R1 approves, R2 finds a real defect; correction; fresh approvals ===")
    (fake.parent / "scenario.json").write_text(json.dumps({
        "planner": [{"final_text": plan_reply(["calc/ops.py"], ["tests/test_sub.py"], [target],
                                              questions=["Should sub() also accept floats, or integers only?"])},
                    {"final_text": plan_reply(["calc/ops.py"], ["tests/test_sub.py"], [target])}],
        "implementer": [{"writes": {"calc/ops.py": OPS_BUGGY, "tests/test_sub.py": TEST_WEAK}, "final_text": "Added sub()."},
                        {"writes": {"calc/ops.py": OPS_GOOD, "tests/test_sub.py": TEST_GOOD},
                         "final_text": "Finding 1: fixed (sub subtracts); the test now covers 5 - 3."}],
        "reviewer": [{"final_text": review("approve")},
                     {"final_text": review("changes_requested", [{"severity": "major", "category": "correctness", "line": 5,
                                                                   "message": "sub() returns a + b; the test only checks b = 0.",
                                                                   "suggested_action": "Return a - b and test a non-zero b."}])},
                     {"final_text": review("approve")},
                     {"final_text": review("approve", [{"severity": "nit", "category": "maintainability", "line": None,
                                                         "message": "A docstring would help.", "suggested_action": "Add one."}])}],
    }), encoding="utf-8")
    rc["task1"] = cli(["agent-do", "--workspace", str(repo), "--task", "Add sub(a, b) to calc/ops.py, with a test.",
                       "--transmit-approved-source", "--real-agent"],
                      answers=["persistent", "plaintext", "Integers and floats; no type checks.", "ok", "accept"])

    log("\n=== 4. Task 2, multi-step, same project (no settings, no authorization prompt) ===")
    log("The planner splits it into 2 steps and asks a question the human SKIPS: it stays UNRESOLVED and is")
    log("confirmed again at ok. In step 1 reviewer R2 returns unusable output twice; the human chooses 'stop',")
    log("so the run PAUSES with the verified candidate and R1's valid review kept.")
    for f in fake.parent.glob("counter-*.txt"):
        f.unlink()
    t_mul = "tests/test_mul.py" if kind == "pytest_node" else "tests.test_mul"
    t_div = "tests/test_div.py" if kind == "pytest_node" else "tests.test_div"
    (fake.parent / "scenario.json").write_text(json.dumps({
        "planner": [{"final_text": plan_reply(
            ["calc/ops.py"], ["tests/test_mul.py", "tests/test_div.py"], [t_mul, t_div],
            questions=["Should div() raise its own error on a zero divisor?"],
            steps=[{"title": "Add mul()", "goal": "mul(a, b) returns a * b, with its test.",
                    "files": ["calc/ops.py", "tests/test_mul.py"], "verification_targets": [t_mul]},
                   {"title": "Add div()", "goal": "div(a, b) returns a / b, with its test.",
                    "files": ["calc/ops.py", "tests/test_div.py"], "verification_targets": [t_div]}])}],
        "implementer": [{"writes": {"calc/ops.py": OPS_MUL, "tests/test_mul.py": TEST_MUL}, "final_text": "Step 1: mul()."},
                        {"writes": {"calc/ops.py": OPS_DIV, "tests/test_div.py": TEST_DIV}, "final_text": "Step 2: div()."}],
        "reviewer": [{"final_text": review("approve")},                      # step 1: R1
                     {"final_text": "I think it is fine overall."},            # step 1: R2 attempt 1 (not JSON)
                     {"final_text": "Looks good to me!"},                      # step 1: R2 attempt 2 (not JSON)
                     {"final_text": review("approve")},                      # resume: R2 only
                     {"final_text": review("approve")}, {"final_text": review("approve")}],  # step 2: R1, R2
    }), encoding="utf-8")
    rc["task2_paused"] = cli(["agent-do", "--workspace", str(repo), "--task",
                              "Add mul(a, b) and then div(a, b) to calc/ops.py, each with a test.",
                              "--transmit-approved-source", "--real-agent"], answers=["skip", "ok", "y", "stop"])
    runs_root = WORK / "localappdata" / "AIDO" / "workspaces"
    paused = [r for r in sorted(runs_root.glob("*/runs/*"))
              if (r / "02-session-plan.json").is_file() and not (r / "05-session-result.json").is_file()]
    log(f"(paused run directories without a result: {len(paused)})")
    rc["status_paused"] = cli(["agent-status", "--run-dir", str(paused[-1])]) if paused else 99

    log("\n=== 5. Resume the paused multi-step run: only R2 reviews again; step 2; integration; accept ===")
    rc["task2_resume"] = cli(["agent-do", "--run-dir", str(paused[-1]), "--transmit-approved-source", "--real-agent"],
                             answers=["accept"]) if paused else 99

    rc["task2_paused"] = 0 if rc["task2_paused"] == 3 else rc["task2_paused"]  # 3 = paused, resumable (expected)
    log("\n=== 6. Facts ===")
    obs = [json.loads(l) for l in (fake.parent / "observations.jsonl").read_text(encoding="utf-8").splitlines()]
    log("Every role launch (both tasks), as the scripted Pi saw it:")
    for o in obs:
        provider = next(iter(json.loads(o["models_json"])["providers"].values()))
        key = "AIDO_EP_ALPHA_KEY value" if o["key_value"] == KEY_A else o["key_value"]
        log(f"  {o['role']:<11} model {provider['models'][0]['id']:<13} baseUrl {provider['baseUrl']:<28} key {key}")
    log("Discovery requests the scripted endpoints received:")
    for r in REQUESTS:
        log(f"  {r['endpoint']:<6} GET {r['path']:<12} Authorization: {r['authorization']}")
    runs = sorted((WORK / "localappdata" / "AIDO" / "workspaces").glob("*/runs/*"))
    for run in runs:
        res = run / "05-session-result.json"
        if not res.is_file():
            continue
        result = json.loads(res.read_text(encoding="utf-8"))
        log(f"run {run.name}: status {result['status']}; correction rounds {result['correction_rounds_by_trigger']}; "
            f"final gate {result['review'].get('gate')}")
        if result.get("steps"):
            log(f"  steps: " + "; ".join(f"{st['step']}. {st['title']} {st['status']}" for st in result["steps"])
                + f"; verifications {[v['label'] for v in result['verifications']]}; candidate verified by "
                f"{result['candidate']['verified_by']}")
            for att in sorted(run.glob("steps/s*/a*/attempt.json")):
                a_rec = json.loads(att.read_text(encoding="utf-8"))
                log(f"  step {a_rec['step']} attempt {a_rec['attempt']}: resumed_from_checkpoint "
                    f"{a_rec['resumed_from_checkpoint']}, kept reviews {a_rec['kept_reviews']}")
            for pz in sorted(run.glob("steps/s*/a*/paused.json")):
                log(f"  pause record {pz.relative_to(run).as_posix()}: "
                    + json.dumps(json.loads(pz.read_text(encoding="utf-8"))["failed_reviewers"]))
            task_text = (run / "01-task.md").read_text(encoding="utf-8")
            log("  task text carries the unresolved question: " + str("UNRESOLVED questions" in task_text))
        for cyc in result["review_cycles"]:
            merged = json.loads((run / cyc["review"]["review_file"]).read_text(encoding="utf-8"))
            log(f"  cycle {cyc['cycle']} diff {cyc['diff_sha256'][:12]}: gate {merged['gate']}; "
                + "; ".join(f"{r['label']} {r['verdict']}" for r in merged["reviewers"]))
            for f in merged["findings"]:
                log(f"    [{f['severity']}] {f['message']}")
        dst = EVIDENCE / f"run-{run.name}"
        dst.mkdir(exist_ok=True)
        rels = ["05-session-result.json", "02-session-plan.json", "01-task.md", "review/merged-review.json",
                "review-c2/merged-review.json", "review/reviewer-2/attempt-1/route.json", "07-apply-result.json",
                "03-session-approval.json", "04-run-resumed-1.json"]
        rels += [f.relative_to(run).as_posix() for f in run.glob("steps/s*/step-result.json")]
        rels += [f.relative_to(run).as_posix() for f in run.glob("steps/s*/a*/*.json")]
        rels += [f.relative_to(run).as_posix() for f in run.glob("steps/s*/a*/review*/**/merged-review.json")]
        for rel in rels:
            if (run / rel).is_file():
                (dst / rel.replace("/", "__")).write_bytes((run / rel).read_bytes())
    log("Workspace after both tasks (git status --porcelain):")
    for line in git(repo, "status", "--porcelain", "--untracked-files=all").splitlines():
        log("  " + line)
    log(f"  commits: {git(repo, 'rev-list', '--count', 'HEAD').strip()} (AIDO committed nothing)")
    log("  README.md still has the human's edit: " + str("WORK IN PROGRESS" in (repo / "README.md").read_text(encoding="utf-8")))
    leaks = []
    for f in WORK.rglob("*"):
        if f.is_file() and "fake_pi" not in f.parts and KEY_A.encode() in f.read_bytes():
            leaks.append(str(f.relative_to(WORK)))
    log(f"Files outside the scripted model stand-in containing the alpha key: {leaks or 'none'}")
    log(f"Exit codes: {rc}")
    (EVIDENCE / "transcript.txt").write_text("\n".join(TRANSCRIPT) + "\n", encoding="utf-8")
    (EVIDENCE / "discovery-requests.json").write_text(json.dumps(REQUESTS, indent=1), encoding="utf-8")
    a.shutdown()
    ok = (all(v == 0 for v in rc.values()) and not leaks and "WORK IN PROGRESS" in (repo / "README.md").read_text(encoding="utf-8"))
    log("EVIDENCE " + ("PASS" if ok else "FAIL"))
    (EVIDENCE / "transcript.txt").write_text("\n".join(TRANSCRIPT) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
