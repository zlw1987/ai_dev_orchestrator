"""Collect the live acceptance evidence from ``work/`` into ``evidence/``.

Copies the operator transcript, the typed answers and the key run records,
writes ``facts.txt`` (derived from the records, not from the transcript), and
scans every file under ``work/`` for the endpoint key VALUE (it must appear
nowhere). Reads AIDO_LITELLM_API_KEY only to compare bytes; never prints it.

``evidence/`` names the internal endpoint and is Git-ignored. Every "accept" or
"reject" in it was typed by Claude Code as the operator of a disposable
project; it is not the Product Owner's product acceptance.

Usage: .venv\\Scripts\\python.exe experiments\\ws_live_acceptance\\collect_evidence.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
EVIDENCE = HERE / "evidence"
RUNS = next((WORK / "localappdata" / "AIDO" / "workspaces").glob("invoice-project-*")) / "runs"
REPO = WORK / "invoice-project"


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    EVIDENCE.mkdir(exist_ok=True)
    for name in ("transcript.log", "answers.txt"):
        shutil.copy(WORK / name, EVIDENCE / name)
    facts: list[str] = []
    add = facts.append
    add("OPERATOR: Claude Code typed every answer (disposable project). No decision below is the Product Owner's product acceptance.")
    add("")
    runs = sorted(r for r in RUNS.iterdir() if r.is_dir() and (r / "02-session-plan.json").is_file())
    for run in runs:
        res = load(run / "05-session-result.json")
        task = (run / "01-task.md").read_text(encoding="utf-8")
        add(f"RUN {run.name}")
        add(f"  request: {task.splitlines()[0]}")
        add(f"  status {res['status']}; final review scope: {res.get('final_review_scope')}; "
            f"candidate verified by {res['candidate'].get('verified_by')}; "
            f"implementer rounds {res.get('rounds_used')}; correction rounds by trigger {res.get('correction_rounds_by_trigger')}")
        add("  verifications: " + ", ".join(f"{v['label']}={'PASS' if v['passed'] else 'FAIL'}" for v in res["verifications"]))
        for st in res.get("steps") or []:
            add(f"  step {st['step']} {st['title']!r}: {st['status']}"
                + (" (kept from an earlier invocation)" if st.get("kept_from_earlier_invocation") else ""))
        for att in sorted(run.glob("steps/s*/a*/attempt.json")):
            a = load(att)
            add(f"  step {a['step']} attempt {a['attempt']}: resumed_from_checkpoint={a['resumed_from_checkpoint']}, "
                f"kept reviews {a['kept_reviews']}")
        for pz in sorted(run.glob("steps/s*/a*/paused.json")):
            add(f"  PAUSE {pz.relative_to(run).as_posix()}: {json.dumps(load(pz)['failed_reviewers'])}")
        for rs in sorted(run.glob("04-run-resumed-*.json")):
            r = load(rs)
            add(f"  RESUME {rs.name}: " + json.dumps({k: r.get(k) for k in ('resume', 'stage_before', 'authorized_by', 'moved_workspace_to') if k in r}))
        for mr in sorted([*run.glob("steps/s*/a*/review*/merged-review.json"), *run.glob("review*/merged-review.json")]):
            m = load(mr)
            add(f"  {mr.parent.relative_to(run).as_posix()}: gate {m['gate']}; "
                + "; ".join(f"{r['label']} {r.get('status')}/{r.get('verdict')}" for r in m["reviewers"]))
            for f in m["findings"]:
                add(f"    [{f['severity']}] {f['message'][:240]}")
        for rj in sorted([*run.glob("steps/s*/a*/review*/reviewer-*/result.json"), *run.glob("review*/reviewer-*/result.json")]):
            for a in load(rj).get("attempts", []):
                if a.get("parse_error"):
                    add(f"  {rj.parent.relative_to(run).as_posix()} attempt {a['attempt']}: {a['classification']}: {a['parse_error'][:160]}")
        last = sorted(run.glob("steps/s*/a*/review*/reviewer-1/attempt-*/prompt.md"))
        for pm in last:
            text = pm.read_text(encoding="utf-8")
            kind = "FINAL STEP REVIEW (complete task diff)" if "FINAL STEP REVIEW" in text else (
                "MULTI-STEP REVIEW (step diff)" if "MULTI-STEP REVIEW" in text else "single-step")
            add(f"  reviewer prompt {pm.relative_to(run).parent.as_posix()}: {kind}")
        plan_ref = load(run / "00-planning-ref.json")
        add(f"  planning record: {json.dumps(plan_ref)[:200]}")
        decision = load(run / "06-acceptance-decision.json")
        add(f"  OPERATOR DECISION (Claude Code): {decision['decision']} at {decision['decided_at']}")
        if (run / "07-apply-result.json").is_file():
            ap = load(run / "07-apply-result.json")
            pv = ap["post_apply_verification"]
            add(f"  apply: files {[a['path'] if isinstance(a, dict) else a for a in ap['applied']]}; "
                f"post-apply check {'PASS' if pv['passed'] else 'FAIL'}, confinement {pv.get('confinement', 'none')}; "
                f"committed {ap['orchestrator_committed']}, pushed {ap['orchestrator_pushed']}")
        else:
            add("  apply: none (nothing was written to the workspace)")
        dst = EVIDENCE / f"run-{run.name}"
        dst.mkdir(exist_ok=True)
        rels = ["01-task.md", "02-session-plan.json", "03-session-approval.json", "05-session-result.json",
                "05-changes.diff", "06-acceptance-decision.json", "07-apply-result.json", "11-run-context.json"]
        rels += [p.name for p in run.glob("04-run-*.json")]
        rels += [p.relative_to(run).as_posix() for p in run.glob("steps/s*/step-result.json")]
        rels += [p.relative_to(run).as_posix() for p in run.glob("steps/s*/a*/*.json")]
        rels += [p.relative_to(run).as_posix() for p in run.glob("steps/s*/a*/review*/merged-review.json")]
        rels += [p.relative_to(run).as_posix() for p in run.glob("steps/s*/a*/review*/reviewer-*/result.json")]
        rels += [p.relative_to(run).as_posix() for p in run.glob("verification/*")]
        rels += [p.relative_to(run).as_posix() for p in run.glob("review*/merged-review.json")]
        rels += [p.relative_to(run).as_posix() for p in run.glob("review*/reviewer-*/result.json")]
        # the reviewers' replies exactly as sent, for the reply-envelope rule
        rels += [p.relative_to(run).as_posix() for p in run.rglob("reviewer-*/attempt-*/final-message.txt")
                 if not {"workspace", "verify", "candidate", "interrupted"} & set(p.relative_to(run).parts)]
        for rel in rels:
            if (run / rel).is_file():
                (dst / rel.replace("/", "__")).write_bytes((run / rel).read_bytes())
        add("")
    for plan_dir in sorted((RUNS / "planning").iterdir()) if (RUNS / "planning").is_dir() else []:
        dst = EVIDENCE / f"planning-{plan_dir.name}"
        dst.mkdir(exist_ok=True)
        for p in plan_dir.rglob("*.json"):
            if p.stat().st_size < 400_000:
                (dst / p.relative_to(plan_dir).as_posix().replace("/", "__")).write_bytes(p.read_bytes())
    add("WORKSPACE after all tasks (git status --porcelain --untracked-files=all):")
    for line in subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=REPO,
                               capture_output=True, text=True, check=True).stdout.splitlines():
        add("  " + line)
    add("  commits: " + subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=REPO, capture_output=True,
                                       text=True, check=True).stdout.strip() + " (AIDO committed nothing)")
    add("  README keeps the human's WIP: " + str("WORK IN PROGRESS" in (REPO / "README.md").read_text(encoding="utf-8")))
    add("  .env untouched: " + str((REPO / ".env").read_text(encoding="utf-8") == "PAYMENT_TOKEN=fake-never-copied\n"))
    key = os.environ.get("AIDO_LITELLM_API_KEY", "").encode()
    leaks = []
    if key:
        for f in WORK.rglob("*"):
            if f.is_file() and key in f.read_bytes():
                leaks.append(str(f.relative_to(WORK)))
    add(f"Files under work/ containing the endpoint key value: {leaks or 'none'}" if key
        else "AIDO_LITELLM_API_KEY not set here: key scan skipped")
    fake_env = b"fake-never-copied"
    copies = [str(f.relative_to(WORK)) for f in (WORK / "localappdata").rglob("*") if f.is_file() and fake_env in f.read_bytes()]
    add(f"Files in AIDO's home containing the .env content: {copies or 'none'}")
    (EVIDENCE / "facts.txt").write_text("\n".join(facts) + "\n", encoding="utf-8")
    print("\n".join(facts))
    return 0 if not leaks and not copies else 1


if __name__ == "__main__":
    raise SystemExit(main())
