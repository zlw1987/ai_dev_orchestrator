# P1-AGENT-2 — Final Closure and Release Preparation

Status: **implemented offline, awaiting independent review of this closure diff
only.** Nothing committed, pushed or promoted. No live model call was made.
CLAUDE.md is not edited.

Base: HEAD `55c4d63` plus the uncommitted, accepted P1-AGENT-1 + P1-AGENT-2
work. Closure baseline = the reviewed package `P1-AGENT-2-review-v2.zip`
(SHA-256 `533069dcd7d25f86f797bed6cb4d2f3c3aaa2143692eaa469c27c73c62e5edf4`).
Against that package's `source/new-files/`, exactly **four files** differ
(byte comparison of every agent source and agent test file):

| File | + | − |
|---|---|---|
| `src/ai_dev_orchestrator/agent/workspace.py` | 43 | 9 |
| `src/ai_dev_orchestrator/agent/session.py` | 26 | 5 |
| `src/ai_dev_orchestrator/agent/review_session.py` | 43 | 6 |
| `tests/test_p1_agent2.py` | 169 | 0 |

Every other agent file (`candidate.py`, `commands.py`, `config.py`,
`locks.py`, `pi_harness.py`, `pi_guard.js`, `prompts.py`, `run_dir.py`,
`__init__.py`, `tests/agent_fake_pi.py`, `tests/test_p1_agent_session.py`,
`tests/test_p1_agent_pi_guard.py`) is **byte-identical** to the reviewed
package. The full unified diff is `P1_AGENT_2_CLOSURE.diff` in the review
package; the source part is reproduced in §6.

## 1. Candidate consistency (`check_copy`)

**Defect (reproduced).** The accepted `check_copy` returned
`"consistent": true` for a copy holding an unchanged tracked file plus a new
non-cache `generated.py`. Reproduced against the package's own `workspace.py`:

```text
v2 (accepted package): {"consistent": true,  "mutated_tracked_files": [], "new_untracked_files": ["generated.py"], "ignored_cache_files": 0}
closure:               {"consistent": false, "mutated_tracked_files": [], "new_untracked_files": ["generated.py"], "ignored_cache_files": 0}
```

**Fix.** `consistent = not mutated and not new_files`. No existing policy
authorizes generated files, so any new file outside the ignored test caches
(`__pycache__/`, `.pytest_cache/`, `*.pyc` — unchanged) makes the copy
inconsistent. Effects, through the existing paths only:

- **Verification copy** (each round, review-only re-verification):
  `passed = command_passed AND consistent` → `verification_mutated_candidate`,
  the run is not acceptable, nothing is sent to the reviewer.
- **Reviewed copy:** a valid review over a copy that gained a file becomes
  `invalidated` (status `candidate_unstable`); acceptance sees no valid review.
- The human-facing line now names the cause
  (`changed tracked files: …` / `created unexpected new files: …`) via one
  small helper, `copy_inconsistency_text`.

Unchanged: the agent's own session copy still only *reports* untracked files
(the candidate is the editable post-images, so they were never part of it);
`detect_changes` is untouched. No sandbox, no new allowlist, no new config, no
change to source transmission.

## 2. Lifecycle edge cases

### 2.1 First-file write failure is a refusal, not a partial apply

**Before:** if the first write failed, `apply_accepted_changes` returned
`applied=[]`; the derived stage was `apply_refused`, but `_apply` returned
`apply_partial`, the CLI exited **2**, and the output said
`APPLY INCOMPLETE … Files ALREADY WRITTEN: none`. It could also leave AIDO's
own `.<name>.aido-agent-tmp` file in the repository.

**After:**

| Case | Returned outcome | Derived stage | `agent-accept` exit | Displayed |
|---|---|---|---|---|
| first write fails | `apply_refused` | `apply_refused` | 1 | `REFUSED, no accepted file was written: …` |
| a later write fails | `apply_partial` | `apply_partial` | 2 | `APPLY INCOMPLETE … Files ALREADY WRITTEN: …` (unchanged) |

- `_apply` now returns `rd.apply_stage(record)` for both write-failure
  branches, so outcome, stage and exit code are derived from one function.
- Only AIDO's **own, exclusively created** (`open(..., "xb")`) temp file of the
  failed write is removed. Accepted files already written are never touched —
  still no rollback. If that temp file cannot be removed, it is recorded
  (`leftover_temp_files`), `repository_written` is true, and the human is told
  to delete it.

### 2.2 Review planned before the decision, run after it

**Before:** a review-only plan created while the run awaited acceptance has
`advisory_only: false`. If the run was then accepted or rejected before
`agent-review-run`, the review result copied `advisory_only: false` from the
plan, and the review status did not mark it advisory.

**After:** advisory status is judged again at run time, under the run lock
(`agent-accept` holds the same lock, so the stage cannot change mid-review):

- the result records `advisory_only_at_plan` (historical plan value, plan file
  untouched), the effective `advisory_only`, `run_stage_at_review_run`,
  `run_decided_after_review_plan` and, when decided after the plan,
  `run_decision_sha256` and `advisory_note`;
- `agent-review-approve` and `agent-review-run` print a NOTE that the review is
  advisory evidence only; `agent-status --review-dir` says so and never offers
  `agent-accept`;
- the run's decision, apply and result records are untouched (asserted by a
  digest snapshot of every run file outside `reviews/`), and the decision's
  bound reviews stay exactly what the human saw.

## 3. Tests

New offline tests in `tests/test_p1_agent2.py` (10), synthetic repositories
under `tmp_path`, fake Pi, no socket, no key:

| Test | Covers |
|---|---|
| `test_closure_check_copy_refuses_an_unexpected_generated_file` | the exact reproduction; caches still allowed |
| `test_closure_a_verification_that_generates_a_file_is_not_evidence` | verification copy → `verification_mutated_candidate`, nothing sent |
| `test_closure_a_reviewer_that_creates_a_file_invalidates_the_review` | reviewed copy → `invalidated`; file never applied |
| `test_closure_review_only_reverification_that_generates_a_file_sends_nothing` | review-only path |
| `test_closure_first_file_write_failure_is_a_refusal_not_a_partial_apply` | outcome/stage/record/display; temp removed; repo clean |
| `test_closure_an_unremovable_temp_file_is_reported` | leftover temp recorded and shown |
| `test_closure_cli_exit_codes_distinguish_refusal_from_partial_apply` | `agent-accept` exit 1 vs 2 through Typer |
| `test_closure_review_planned_before_the_decision_is_advisory_when_run_after_it` | 2.2 end to end; history preserved |
| `test_closure_review_approval_after_the_decision_says_it_is_advisory` | approval NOTE |
| `test_closure_review_of_a_run_still_awaiting_acceptance_is_not_advisory` | no false advisory |

Results (dev `.venv`, 2026-12-02):

- closure tests: **10 passed**;
- directly affected agent suites (`test_p1_agent2.py`,
  `test_p1_agent_session.py`, `test_p1_agent_pi_guard.py`): **65 passed, 0 failed, 0 skipped (144 s)**
  (previously 55; +10). Log and JUnit in the review package.

The 6266-test full suite was **not** rerun (per instruction): the change is
confined to the agent package, and no shared module outside it was touched.

## 4. Accepted live capabilities are unchanged

- **No live run would have changed outcome.** Every live and smoke copy check
  on record has `new_untracked_files: []` (Run 3 review-only `verify/review`
  and its review result; pilot-b run `verify/r1` and its review; offline smoke
  `r1`, `r2` and review). Under the closure rule every one is still
  `consistent: true`.
- **Historical records are not reinterpreted.** `load_candidate` reads the
  recorded `candidate_consistent_after_verification`; nothing recomputes it.
  Run 3's 60 hashed records and the pilot-b run are not touched.
- **Model settings unchanged.** `pi_harness.py`, `config.py`, `prompts.py` and
  `pi_guard.js` are byte-identical to the reviewed package: both primary
  pairings (MiniMax M3 implementer + Qwen3.8 reviewer; Qwen3.8 implementer +
  MiniMax M3 reviewer), GPT-OSS-20B optional, the Qwen
  `thinking_format: qwen-chat-template` wire, `reviewer.tools`, budgets, the
  two-attempt reviewer and the terminal stall. No new parameter, fallback or
  token cap. The staged-plan `harness_changed` pin is unaffected (guard
  unchanged).

## 5. Release

### 5.1 Final Git status (dev checkout, before commit)

```text
 M docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md
 M pyproject.toml
 M src/ai_dev_orchestrator/cli.py
 M tests/test_approved_plan_handoff_models.py
 M tests/test_diff_proposal_artifact_models.py
 M tests/test_file_editing_approved_diff_models.py
 M tests/test_patch_proposal_artifact_models.py
?? docs/P1_AGENT_1_HANDOFF.md
?? docs/P1_AGENT_2_CLOSURE.md
?? docs/P1_AGENT_2_HANDOFF.md
?? experiments/p1_agent2_offline_smoke/
?? experiments/p1_agent2_pilot/
?? experiments/p1_agent_offline_smoke/
?? experiments/p1_agent_pilot/
?? src/ai_dev_orchestrator/agent/
?? tests/agent_fake_pi.py
?? tests/test_p1_agent2.py
?? tests/test_p1_agent_pi_guard.py
?? tests/test_p1_agent_session.py
```

`docs/P1_AGENT_2_CLOSURE.md` is new in this closure. The historical pilot
repositories, acceptance decisions and original evidence were not modified.

### 5.2 Proposed commit message (combined P1-AGENT-1 + P1-AGENT-2)

```text
P1-AGENT: supervised Pi agent session with reviewer-only sessions

P1-AGENT-1 (DEC-AGENT-1, policy §17): agent-start/-approve/-run/-accept/
-status. AIDO supervises the operator's Pi harness on a disposable copy of
tracked files: guard extension (path policy, aido_run_command, audit log),
AIDO verification, bounded correction rounds, an independent read-only
reviewer, and a human acceptance that applies the exact post-images
uncommitted.

P1-AGENT-2 (DEC-AGENT-2, policy §18): task/candidate/acceptance binding
(R-1), verification and review in a fresh "baseline + candidate" copy
re-checked afterwards (R-2), truthful post-apply stages (R-3), reviewer-only
sessions agent-review-start/-approve/-run (F-3), per-run/per-repository
operation locks (F-4), and truthful reasoning settings incl. Qwen
qwen-chat-template (F-5).

Closure: a verification/review copy that gains any non-cache file is no
longer consistent; a first-file write failure is apply_refused (exit 1),
not apply_partial; a review planned before the run's decision but run after
it is recorded as advisory.

Live acceptance: P1-AGENT-1 Run 3; P1-AGENT-2 live A and live B.
No Git write, commit, push or PR by AIDO.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

Stage explicitly (no `git add -A` surprises):

```powershell
git add pyproject.toml src/ai_dev_orchestrator/cli.py src/ai_dev_orchestrator/agent docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md docs/P1_AGENT_1_HANDOFF.md docs/P1_AGENT_2_HANDOFF.md docs/P1_AGENT_2_CLOSURE.md experiments/p1_agent_offline_smoke experiments/p1_agent_pilot experiments/p1_agent2_offline_smoke experiments/p1_agent2_pilot tests/agent_fake_pi.py tests/test_p1_agent_session.py tests/test_p1_agent_pi_guard.py tests/test_p1_agent2.py tests/test_approved_plan_handoff_models.py tests/test_diff_proposal_artifact_models.py tests/test_file_editing_approved_diff_models.py tests/test_patch_proposal_artifact_models.py
```

Make sure no `__pycache__` is staged (`git status --short` afterwards).

### 5.3 Installation (after PO approval, commit and push)

Same path as P0-CLOSURE. `<P1>` = the full SHA of the pushed commit. The
current official runtime is `55c4d63`; no backup named
`venv-backup-55c4d63` exists yet. Close every AIDO process first, and make
sure no agent or task run is mid-operation.

1. Advance the install source by exact SHA:

   ```powershell
   git -C "$env:LOCALAPPDATA\AIDO\source" fetch origin
   git -C "$env:LOCALAPPDATA\AIDO\source" merge --ff-only <P1>
   ```

2. Candidate side by side, and check it:

   ```powershell
   py -3.14 -I -B "$env:LOCALAPPDATA\AIDO\source\deploy\windows\install_aido.py" install --venv "$env:LOCALAPPDATA\AIDO\venv-p1-<short>"
   ```

   Then confirm the agent surface and the packaged guard (new in this
   release, added through `pyproject.toml` package-data):

   ```powershell
   & "$env:LOCALAPPDATA\AIDO\venv-p1-<short>\Scripts\ai-dev-orchestrator.exe" agent-status --help
   ```

   ```powershell
   Test-Path "$env:LOCALAPPDATA\AIDO\venv-p1-<short>\Lib\site-packages\ai_dev_orchestrator\agent\pi_guard.js"
   ```

   Optional installed regression (this has never been run against the agent
   tests in an installed venv):

   ```powershell
   py -3.14 -I -B "$env:LOCALAPPDATA\AIDO\source\deploy\windows\run_installed_acceptance.py" --venv "$env:LOCALAPPDATA\AIDO\venv-p1-<short>" --pytest-site C:\dev\ai_dev_orchestrator\.venv\Lib\site-packages --suite workflow -- tests/test_p1_agent2.py tests/test_p1_agent_session.py
   ```

3. Promote (a fresh install into the default path; never rename a candidate
   into place, because console scripts embed their venv path):

   ```powershell
   Rename-Item "$env:LOCALAPPDATA\AIDO\venv" venv-backup-55c4d63
   ```

   ```powershell
   py -3.14 -I -B "$env:LOCALAPPDATA\AIDO\source\deploy\windows\install_aido.py" install
   ```

   It ends with its own `check` (`RESULT: OK`). Repeat the two step-2 checks
   against `AIDO\venv`.

### 5.4 Rollback

```powershell
Rename-Item "$env:LOCALAPPDATA\AIDO\venv" venv-failed-<short>
```

```powershell
Rename-Item "$env:LOCALAPPDATA\AIDO\venv-backup-55c4d63" venv
```

```powershell
git -C "$env:LOCALAPPDATA\AIDO\source" reset --keep 55c4d63f18c9fd4baf86f55cdf5ce1cb53df6fc8
```

Never run a backup venv in place. Agent runs created by the P1 runtime stay
readable as files; P1 agent commands do not exist in `55c4d63`.

## 6. Source diff (closure only)

```diff
--- a/src/ai_dev_orchestrator/agent/workspace.py
+++ b/src/ai_dev_orchestrator/agent/workspace.py
@@ -11,8 +11,10 @@
 3. after the agent, compares ``workspace/`` with the baseline manifest: changes
    to editable files form the proposed change; a change, deletion or mode
    difference of any other tracked file is a **scope violation** that fails the
-   session closed; new untracked files (test caches, bytecode) are reported and
-   never applied;
+   session closed; new untracked files in the session copy are reported and
+   never applied (the candidate is the editable post-images only). In a
+   verification or review copy, any new file outside the ignored test caches
+   makes the copy inconsistent (:func:`check_copy`);
 4. only after an explicit human acceptance, applies the exact post-images to
    the real repository, each one bound to its pre-image SHA-256 and to the
    unchanged HEAD of a still wholly clean tree. Nothing is staged, committed or
@@ -285,9 +287,15 @@
     """Compare a verification/review copy with "baseline + candidate".
 
     Returns the tracked files whose bytes differ (or are gone), the new files
-    outside the ignored cache directories, and the number of ignored cache
-    files. A tracked-file difference means the copy is no longer the candidate;
-    new untracked files are ordinary generated output and never applied."""
+    outside the ignored caches (``__pycache__/``, ``.pytest_cache/``, ``*.pyc``),
+    and the number of ignored cache files.
+
+    ``consistent`` is true only when no tracked file differs AND no unexpected
+    new file exists (P1-AGENT-2 closure): a copy that gained a non-cache file is
+    no longer exactly "baseline + candidate", so its verification or review is
+    not evidence for the candidate. No policy authorizes generated files, so
+    every one refuses; the ignored caches stay allowed. Nothing in the copy is
+    ever applied either way."""
     expected = {
         rel: sha256_bytes(post_images[rel]) if rel in post_images else meta["sha256"]
         for rel, meta in manifest.items()
@@ -316,18 +324,31 @@
                 continue
             new_files.append(rel)
     return {
-        "consistent": not mutated,
+        "consistent": not mutated and not new_files,
         "mutated_tracked_files": mutated,
         "new_untracked_files": sorted(new_files),
         "ignored_cache_files": ignored,
     }
 
 
+def copy_inconsistency_text(check: dict) -> str:
+    """Why a :func:`check_copy` result is not consistent, for the human."""
+    parts = []
+    if check.get("mutated_tracked_files"):
+        parts.append("changed tracked files: " + ", ".join(m["path"] for m in check["mutated_tracked_files"]))
+    if check.get("new_untracked_files"):
+        parts.append("created unexpected new files: " + ", ".join(check["new_untracked_files"]))
+    return "; ".join(parts) or "copy not consistent"
+
+
 @dataclass
 class ApplyResult:
     applied: list[str]
     refused: str | None
     status_records: list[str]
+    # AIDO's own temp file of a failed write that could not be removed (it
+    # holds no accepted content in place of any file). Normally empty.
+    leftover_temp_files: list[str] = field(default_factory=list)
 
 
 def apply_accepted_changes(
@@ -364,18 +385,34 @@
             )
         posts[change.path] = post
     applied: list[str] = []
+    temp: Path | None = None
     try:
         for rel, data in posts.items():
             target = Path(obs.root, rel)
-            temp = target.with_name(f".{target.name}.aido-agent-tmp")
-            with open(temp, "xb") as handle:
+            temp = None
+            candidate_temp = target.with_name(f".{target.name}.aido-agent-tmp")
+            with open(candidate_temp, "xb") as handle:
+                temp = candidate_temp  # created exclusively: AIDO's own file
                 handle.write(data)
                 handle.flush()
                 os.fsync(handle.fileno())
             os.replace(temp, target)
+            temp = None
             applied.append(rel)
     except OSError as exc:
-        return ApplyResult(applied, f"write failed after {len(applied)} file(s): {type(exc).__name__}", [])
+        # Only AIDO's own, exclusively created temp file of the failed write is
+        # removed; no accepted file already written is touched (no rollback).
+        leftover: list[str] = []
+        if temp is not None:
+            try:
+                temp.unlink()
+            except FileNotFoundError:
+                pass
+            except OSError:
+                leftover.append(temp.relative_to(obs.root).as_posix())
+        return ApplyResult(
+            applied, f"write failed after {len(applied)} file(s): {type(exc).__name__}", [], leftover
+        )
     status = parse_status_porcelain(
         run_fixed_git_operation("status_porcelain", git_executable=obs.git_executable, workspace_root=obs.root).stdout
     )
--- a/src/ai_dev_orchestrator/agent/session.py
+++ b/src/ai_dev_orchestrator/agent/session.py
@@ -64,6 +64,7 @@
     ChangeSet,
     apply_accepted_changes,
     check_copy,
+    copy_inconsistency_text,
     copy_tracked_files,
     detect_changes,
     is_inside,
@@ -464,8 +465,9 @@
     A fresh copy is built from the baseline bytes (checked against the
     manifest) with the candidate post-images overlaid, the verification runs
     there, and the copy is compared again afterwards. ``passed`` is true only
-    when the command passed AND no tracked file of the copy changed. New files
-    outside the ignored caches are recorded as generated output, never applied."""
+    when the command passed AND the copy is still exactly the candidate: no
+    tracked file changed and no new file appeared outside the ignored test
+    caches. Nothing in the copy is ever applied."""
     copy_dir = run_dir / "verify" / label
     materialize_candidate(copy_dir, baseline_root, manifest, post_images)
     done = verify_in(run_dir, config, label, copy_dir, cwd_kind=cwd_kind)
@@ -821,7 +823,8 @@
         ctx.out(
             f"[verification r{rounds_used + 1}] AIDO ran {config.verification.command} in a fresh copy: "
             f"{'PASSED' if record['command_passed'] else 'FAILED'} (exit {record['return_code']})"
-            + ("" if record["candidate_consistent_after_verification"] else "; the verification CHANGED tracked files of the copy")
+            + ("" if record["candidate_consistent_after_verification"] else "; the copy is no longer the candidate: "
+               + copy_inconsistency_text(record["copy_check_after_verification"]))
         )
         if record["command_passed"] and not record["candidate_consistent_after_verification"]:
             status = "verification_mutated_candidate"
@@ -940,7 +943,7 @@
     for v in result["verifications"]:
         extra = ""
         if "candidate_consistent_after_verification" in v and not v["candidate_consistent_after_verification"]:
-            extra = "  (verification changed tracked files of the copy)"
+            extra = "  (copy no longer the candidate: " + copy_inconsistency_text(v.get("copy_check_after_verification") or {}) + ")"
         lines.append(f"  AIDO verification {v['label']}: {'PASSED' if v['passed'] else 'FAILED'} (exit {v['return_code']}) -> {v['output_file']}{extra}")
     lines.append("CHANGED FILES:")
     for c in ch["changes"]:
@@ -1056,13 +1059,31 @@
     record.update({"applied": applied.applied, "refused": applied.refused, "git_status_after_apply": applied.status_records})
     record["repository_written"] = bool(applied.applied)
     if applied.refused is not None:
+        record["leftover_temp_files"] = applied.leftover_temp_files
+        if not applied.applied:
+            # The first write failed: no accepted file was written. This is a
+            # refusal (apply_refused, exit 1), never a partial apply.
+            record["repository_written"] = bool(applied.leftover_temp_files)
+            rd.write_json_once(run_dir / rd.APPLY_FILE, record)
+            out(f"REFUSED, no accepted file was written: {applied.refused}.")
+            if applied.leftover_temp_files:
+                out(
+                    "WARNING: AIDO could not remove its own temporary file(s) in your repository: "
+                    + ", ".join(applied.leftover_temp_files) + ". Delete them yourself."
+                )
+            return rd.apply_stage(record)
         rd.write_json_once(run_dir / rd.APPLY_FILE, record)
+        if applied.leftover_temp_files:
+            out(
+                "WARNING: AIDO could not remove its own temporary file(s) in your repository: "
+                + ", ".join(applied.leftover_temp_files) + "."
+            )
         out(
             f"APPLY INCOMPLETE: {applied.refused}. Files ALREADY WRITTEN to your repository: "
             + (", ".join(applied.applied) or "none")
             + ". Nothing was rolled back; inspect with 'git status' / 'git diff'."
         )
-        return "apply_partial"
+        return rd.apply_stage(record)
     post_record: dict
     try:
         post = verify_in(run_dir, config, "post-apply", Path(config.workspace_path), cwd_kind="real_repository")
--- a/src/ai_dev_orchestrator/agent/review_session.py
+++ b/src/ai_dev_orchestrator/agent/review_session.py
@@ -28,7 +28,10 @@
 decision and apply result — are never modified. For a run still awaiting
 acceptance, a valid review-only result is shown and bound at ``agent-accept``.
 For a run already decided, the review is advisory evidence only: it cannot
-reopen or rewrite the decision. Prior reviews are never sent to the reviewer.
+reopen or rewrite the decision. That is judged again when the review runs: a
+review planned while the run awaited acceptance, whose run was decided before
+the review ran, is recorded as advisory too (``run_decided_after_review_plan``).
+Prior reviews are never sent to the reviewer.
 """
 
 from __future__ import annotations
@@ -72,7 +75,7 @@
     run_review,
     verify_candidate,
 )
-from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused, sha256_bytes
+from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused, copy_inconsistency_text, sha256_bytes
 
 REVIEW_PLAN_SCHEMA = "aido-agent-review-plan.v1"
 REVIEW_APPROVAL_SCHEMA = "aido-agent-review-approval.v1"
@@ -93,6 +96,35 @@
 )
 
 
+ADVISORY_AFTER_DECISION_NOTE = (
+    "The run awaited acceptance when this review was planned, but its human decision was recorded "
+    "before the review ran; this review is advisory evidence only and cannot reopen or change that decision."
+)
+
+
+def run_stage_now(run_dir: Path, plan: dict) -> dict:
+    """Whether the review is advisory, judged against the run's stage NOW.
+
+    A review planned while the run awaited acceptance becomes advisory when the
+    run's decision is recorded before the review runs. The plan keeps its
+    historical ``advisory_only``; the effective value and the decision record's
+    digest are reported alongside it. Both agent-accept and agent-review-run
+    hold the run lock, so under it the stage cannot change mid-review."""
+    stage = rd.derive_stage(run_dir)
+    decided_after_plan = not plan["advisory_only"] and stage != "awaiting_acceptance"
+    now = {
+        "run_stage_at_review_run": stage,
+        "advisory_only": bool(plan["advisory_only"] or decided_after_plan),
+        "run_decided_after_review_plan": decided_after_plan,
+    }
+    if decided_after_plan:
+        now["advisory_note"] = ADVISORY_AFTER_DECISION_NOTE
+        decision = run_dir / rd.DECISION_FILE
+        if decision.is_file():
+            now["run_decision_sha256"] = sha256_bytes(decision.read_bytes())
+    return now
+
+
 def _effective(run_dir: Path, review_cfg_bytes: bytes, review_cfg_path: Path):
     """The run's frozen config with the review's reviewer/harness/provider."""
     from ai_dev_orchestrator.agent.candidate import read_frozen_inputs
@@ -288,8 +320,11 @@
     if stage != "awaiting_review_approval":
         raise _refuse("wrong_stage", f"this review is at stage {stage!r}, not awaiting_review_approval")
     shown_bytes, plan = _read_review_plan(review_dir)
-    _run_dir, config, _c, cfg_bytes = _check_bindings(review_dir, plan)
+    run_dir, config, _c, cfg_bytes = _check_bindings(review_dir, plan)
     out(render_review_plan(plan))
+    now = run_stage_now(run_dir, plan)
+    if now["run_decided_after_review_plan"]:
+        out(f"\nNOTE: the run is now at stage {now['run_stage_at_review_run']!r}. {ADVISORY_AFTER_DECISION_NOTE}")
     check_base_url(config, env.get(BASE_URL_ENV))
     out(f"\n[OK] {BASE_URL_ENV} matches the endpoint above (the key is not read here).")
     ep = plan["provider"]["endpoint"]
@@ -337,6 +372,7 @@
         raise _refuse("wrong_stage", f"this review is at stage {stage!r}, not review_approved_ready_to_run")
     plan_bytes, plan = _read_review_plan(review_dir)
     run_dir, config, c, _ = _check_bindings(review_dir, plan)
+    advisory = run_stage_now(run_dir, plan)
     try:
         identity = ph.harness_identity(config)
     except ph.HarnessSetupError as exc:
@@ -350,6 +386,8 @@
         review_dir / rd.REVIEW_STARTED_FILE,
         {"started_at": rd.iso(rd.utc_now()), "review_plan_sha256": sha256_bytes(plan_bytes)},
     )
+    if advisory["run_decided_after_review_plan"]:
+        out(f"[review {plan['review_id']}] NOTE: the run is now at stage {advisory['run_stage_at_review_run']!r}. {ADVISORY_AFTER_DECISION_NOTE}")
     out(f"[review {plan['review_id']}] re-verifying the unchanged candidate of run {plan['run_id']} in a fresh copy...")
     try:
         verified = verify_candidate(
@@ -363,7 +401,8 @@
     out(
         f"[verification] AIDO ran {config.verification.command}: {'PASSED' if record['command_passed'] else 'FAILED'} "
         f"(exit {record['return_code']})"
-        + ("" if record["candidate_consistent_after_verification"] else "; the verification CHANGED tracked files of the copy")
+        + ("" if record["candidate_consistent_after_verification"] else "; the copy is no longer the candidate: "
+           + copy_inconsistency_text(record["copy_check_after_verification"]))
     )
     result = {
         "schema": REVIEW_RESULT_SCHEMA,
@@ -373,7 +412,8 @@
         "subject_sha256": rd.sha256_hex(rd.canonical_json(plan["subject"])),
         "verification": record,
         "implementer_invoked": False,
-        "advisory_only": plan["advisory_only"],
+        "advisory_only_at_plan": plan["advisory_only"],
+        **advisory,
         "orchestrator_committed": False,
         "orchestrator_pushed": False,
         "real_repository_written": False,
@@ -464,6 +504,8 @@
             text += "\n" + "\n".join(
                 render_review({"kind": "review_only", "id": plan["review_id"], "model": review["model"], "body": body})
             )
-        if plan["advisory_only"]:
+        if res.get("advisory_only", plan["advisory_only"]):
             text += "\n(advisory only: the run's recorded decision is unchanged)"
+            if res.get("run_decided_after_review_plan"):
+                text += "\n(" + ADVISORY_AFTER_DECISION_NOTE + ")"
     return text
```
