# P1-AUTOPLAN-1 — Closure record: live exercise R1, R2 and the R2 follow-up

> **Later change (2026-12-16).** After this record was reviewed, five targeted
> fixes were made to the source; see §9. Sections 1 to 8 describe the source as
> reviewed, before those fixes. The live records were not touched and no live
> run was repeated.

> **ACCEPTED (2026-12-16).** ChatGPT accepted the targeted closure (§9). The
> acceptance record is §10, the disclosed limitations carried into the backlog
> are §11, and the commit, release, installed-runtime acceptance and rollback
> procedure is §12. Commit, push and promotion each still need the Product
> Owner's own authorization. The status paragraph below describes the state
> before acceptance.

**Status (2026-12-16, before acceptance):** implemented, exercised live by the
Product Owner, and awaiting ChatGPT's independent final review.

- Nothing in this repository is committed, pushed or promoted. The base is
  `9b2d956`; the official runtime is still `ab8edfe`.
- The source has not changed since before the first live run. The last source
  edit was 2026-12-14 10:39 and the first live run was 15:26 the same day. The
  guard digest (`54cc19c6…`) is the same in all six live records.
- This record adds no source change and made no live model call.
- The design, the contract amendment and the offline evidence are in
  `docs/P1_AUTOPLAN_1_HANDOFF.md`.

## 1. Result

| | R1 | R2 | R2 follow-up |
|---|---|---|---|
| Request | Reject zero amounts and amounts with more than two decimals | CSV export and monthly totals | Make `to_csv` importable from `ledger.export` |
| Planning id | `20261214T232638Z-df0755b4` | `20261215T000034Z-e4e7709a` | `20261216T182118Z-2acdb71a` |
| Run id | `20261214T235813Z-37213e96` | `20261215T225153Z-efa9866c` | `20261216T182843Z-632dad66` |
| Planned from | `0c60c72` | `3f8cf2b` | `813507f` |
| Planner (Qwen 3.8) | valid on attempt 1, 61 s | valid on attempt 1, 84 s | valid on attempt 1, 41 s |
| Human plan edits | none (`ok`) | none (`ok`) | none (`ok`) |
| Files changed | 2 modified | 1 modified, 2 created | 2 created |
| Implementer (Qwen 3.8) | 1 round, 34 s | 1 round, 79 s | 1 round, 63 s |
| AIDO verification | 6 tests passed | 21 tests passed | 34 tests passed |
| Review (MiniMax M3) | approve, 3 nits | approve, 3 nits | approve, 1 nit |
| Human decision and apply | accepted, applied, post-apply check passed | same | same |
| Hidden tests | not specifically covered | **4 of 6** | **6 of 6** |

All three tasks ran on one unchanged profile and one project planning consent.
There were no correction rounds, blocked tool calls or scope violations. AIDO
committed nothing: `3f8cf2b` (R1) and `813507f` (R2) are the Product Owner's
own commits. The follow-up is applied but not yet committed in the exercise
repository.

## 2. Why R2 scored 4 of 6

**The exercise was wrong, not the product.** The hidden tests were reused from
the DEC-AGENT-3 pilot, whose `task.md` says "Create ledger/export.py with
to_csv(ledger)". When that task was rewritten as the plain-language R2 request,
the module name was left out. The handoff (§8) still listed `ledger/export.py`
as the expected scope, so the hidden tests required an interface that the
request never stated. That error was made while preparing the exercise.

The planner put `to_csv` in `ledger/report.py`. The plan said so in its
objective, and it was approved.

Reproduced on exported copies of the commits:

| Code | Hidden tests | Result |
|---|---|---|
| R2 (`813507f`) | original | 4 passed, 2 errors: `No module named 'ledger.export'` |
| R2 (`813507f`) | only the import changed to `ledger.report` | 6 of 6 |
| After the follow-up | original | 6 of 6 |

So the CSV behaviour was already correct in R2. The follow-up added a module
that re-exports it, plus tests, and changed no existing file.

**Limit of this evidence.** The follow-up request named
`from ledger.export import to_csv` after the failure was known. Its 6 of 6
shows that AIDO can create a new source module and finish the task. It is
**not** a blind pass for the export interface. R2 should be recorded as "4 of
6, caused by an exercise mismatch", never as a clean first-time pass.

## 3. Classification of everything found

| # | Finding | Class | Action |
|---|---|---|---|
| F-1 | R2's request omitted the module that its hidden tests import | Exercise defect | Resolved by the follow-up. For future exercises, state every module and name the tests import |
| F-2 | In R2 the planner's recorded session shows it noticed that the location of `to_csv` was unspecified, but the plan did not list that under uncertainties. The planner prompt asks for this. In the follow-up it did disclose its placement choice | Model adherence, with room for a clearer prompt. Not an authority or safety defect: the human saw the location and approved it | Optional prompt improvement; not made |
| F-3 | R1 rejects very large amounts (`1E+26` and above) with the "two decimal places" message, although they were valid before and have no decimals. Found by a probe for this record; M3 called that branch unreachable for realistic amounts | Minor defect in model-written exercise code | None needed for a synthetic repository |
| F-4 | M3's R1 review says `Infinity` would be accepted. It is rejected | Reviewer inaccuracy in a residual-risk note; the verdict is unaffected | None. Reviews stay advisory |

**No AIDO product defect was found in the three live runs.** Plan validation,
the scope limits, attribution of new files, verification, review, acceptance
and apply all behaved as specified.

## 4. What the live runs did not exercise

These paths have offline evidence only (the tests and the real-Pi smoke):

- the planner's continuation after a rejected plan, and `replan`;
- human plan edits, scope requests during a run, and expansion;
- correction rounds, whether triggered by verification or by review;
- `--pairing reverse`, and per-task planning approval (the live runs used the
  project consent);
- any planner model other than Qwen 3.8.

The live runs used Pi 1.10.0; the handoff's offline smoke used 1.9.1. All runs
used one small synthetic repository, so they say nothing about large ones.

## 5. Choosing the planner, implementer and reviewer independently

**This is already supported. No code change is needed.** A planning profile has
separate `planner`, `implementer` and `reviewer` blocks, and `agent-init` has
`--planner`, `--implementer` and `--reviewer`. The one rule is that the
implementer and reviewer must differ; the planner may match either.

The choice belongs to the **project profile**. There is no per-task
`--planner` option, and `--pairing reverse` swaps only the implementer and
reviewer. To use two planners, register two projects.

### 5.1 MiniMax M3 plans, Qwen 3.8 implements, MiniMax M3 reviews (CMD)

This registers a **second** project, so the existing one and its consent are
untouched. Replace `<scheme://host:port/base>` with your endpoint. Drop
`--allow-insecure-http` if it is https.

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-init --planning --name ledger-plan-m3 --planner minimax-m3 --implementer qwen3.8-27b --reviewer minimax-m3 --workspace "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\repo" --python "C:\dev\ai_dev_orchestrator\.venv\Scripts\python.exe" --test-runner unittest --editable ledger/ --editable tests/ --create ledger/ --create tests/ --mandatory-test tests.test_report --protected tests/test_report.py --protected ledger/models.py --runs-root "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\runs-m3" --endpoint <scheme://host:port/base> --allow-insecure-http
```

Check it. The repository must be clean, so commit the follow-up first:

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-check --project ledger-plan-m3
```

The check should name planner `minimax-m3`, implementer `qwen3.8-27b` and
reviewer `minimax-m3`. Then grant the new project its own consent (optional;
otherwise each task asks):

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-planning-consent --project ledger-plan-m3
```

Run a task. **This makes live model calls:**

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-do --project ledger-plan-m3 --transmit-approved-source --real-agent
```

Use the development checkout's executable, as shown. The official runtime
(`ab8edfe`) has no planning.

### 5.2 Offline proof

- The `agent-init` command above was run from CMD with the project folder
  redirected. The generated profile differs from `ledger-plan` only in the
  planner block, the runs folder and the name comment. The real project folder
  did not change.
- The real-Pi smoke was run with M3 as planner and reviewer and Qwen 3.8 as
  implementer, against a scripted local server: **28 of 28** checks passed.
- M3 has **not** planned a live task. Its planning quality is unproven.

Two things to weigh:

- The DEC-AGENT-4 exercise approval (§20) names Qwen 3.8 as the planner. The
  contract itself (AG-15) does not fix the planner model, but a live run with
  M3 as planner should have its own Product Owner approval.
- With M3 as both planner and reviewer, the reviewer judges work against a plan
  from the same model, so a shared misreading is more likely to pass. The
  implementation is still reviewed by a different model from the one that
  wrote it.

## 6. How changing the planner affects planning consent

A consent is bound to the exact bytes of the profile file, its path, the
repository path, the planner model and the endpoint. It is checked before every
planning round. The rows below were confirmed by an offline probe of the
production code, except two: the `--pairing` row follows from the code, and the
last row is covered by `test_profile_changed_during_planning_is_refused`.

| Change | Effect on consent |
|---|---|
| Register a second project with another planner | The new project has **no consent**. The existing project's consent stays valid |
| Change the planner in the existing profile (an edit, or `agent-init --force`) | The existing consent becomes **stale** at once and authorizes nothing |
| Change only the implementer or reviewer in the profile | Also **stale**, because any byte of the profile counts |
| Use `--pairing reverse` for a task | No effect on planning consent, because the profile is not edited |
| Grant again after a change | A new consent is recorded; the old one is archived as superseded |
| Restore the profile's exact original bytes **before** granting again | The old consent becomes **valid again**, until it expires or is revoked |
| Change the profile while a task is being planned | That plan is refused (`profile_changed_since_planning`) |

A stale consent does not block work. `agent-do` says why it is stale and asks
for a per-task approval instead.

If a planner must never be used again, **revoke** its consent rather than rely
on staleness, because restoring the old file would revive it:

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-planning-consent --project ledger-plan --revoke
```

Consent covers planning only. Every task still needs its own session approval
before anything is implemented, whatever the planner.

## 7. Tests on the final source

| Suite | Result |
|---|---|
| `test_p1_autoplan`, `test_p1_agent_session`, `test_p1_agent2`, `test_p1_daily`, `test_p1_daily2_cli_env`, `test_p1_agent_pi_guard` and the 4 CLI pin files | **1083 passed** (5 min 25 s, 2026-12-16) |
| Real-Pi smoke with M3 as planner | 28 of 28 checks |
| Hidden tests after the follow-up | 6 of 6 |

The full multi-hour suite was not run for P1-AUTOPLAN-1.

## 8. Decisions left to the Product Owner

1. After ChatGPT's review: commit, push and promotion, each decided separately.
   **ChatGPT accepted 2026-12-16 (§10). The three decisions remain open; §12
   is the procedure.**
2. Whether to run a live task with M3 as planner.
3. Whether to make the F-2 prompt improvement, now or later.
4. Whether to sync CLAUDE.md with DEC-AGENT-4. It has not been edited.

## 9. Targeted closure after the independent review

Offline only. No policy text, contract, role configuration or guard change; the
guard digest is still `54cc19c6…`.

| # | Issue | Now |
|---|---|---|
| 1 | The current profile was compared only at finalize | The profile on disk, then the consent or per-task approval, is checked immediately before every planner invocation: first round, `replan` and the automatic continuation. A refused continuation still leaves a round record of what was sent |
| 2 | Protected paths were enforced only for planned items, and case-sensitively | One rule, `is_protected`, matches names as Windows does (case, trailing dots and spaces). It applies to plan validation, human edits, scope requests during a run, the editable and create scopes of every v3 session (planned, `--no-plan`, direct), and acceptance. `v1`/`v2` sessions are unchanged |
| 3 | A plan made only of items needing expansion was rejected as empty | It is shown for the human's decision. Nothing is granted without `expand`, and a scope with no authorized file is still refused |
| 4 | Output exhaustion triggered the automatic continuation | Only a completed, rejected reply qualifies (AG-19). A reply that came with a changed planning copy is also terminal |
| 5 | Pi's planner session and stderr files were not scrubbed | The existing scrubber runs at the end of every planner round, however it ends. It no longer skips a file that holds bytes that are not UTF-8 |

**Residual limit of fix 2.** The guard refuses a write to a protected *file*,
but its policy cannot express a protected *directory* inside a create directory
(for example create `pkg/`, protected `pkg/private/`). In a `--no-plan` or
direct session, a new file created there is therefore caught after the round,
and the whole session fails closed as a scope violation; it is never verified,
accepted or applied. The implementer's prompt names the protected paths. A
planned task cannot have such a create scope. Blocking it earlier needs a guard
change, which was out of scope here.

## 10. Acceptance record

| Item | Value |
|---|---|
| Decision | **ACCEPTED** by ChatGPT (independent review), 2026-12-16, for the targeted closure in §9 |
| Accepted state | The working tree on `9b2d956` as packaged for the re-review. The reviewed-to-fixed diff is `41fce9c8…98dc`, kept in `AIDO-p1autoplan\targeted-closure\targeted.diff` |
| Byte check | On 2026-12-16, before this record was written, the working tree reproduced that diff exactly, and no file outside the package had changed. The 20 paths' digests at that moment are in `AIDO-p1autoplan\release\accepted-state.sha256` |
| Changed since | Only this document and the status line of `P1_AUTOPLAN_1_HANDOFF.md`, which record the acceptance. No source, test, experiment or policy file changed |
| Review package | `Desktop\P1-AUTOPLAN-1-targeted-closure.zip` (sha `480b8e58…`) is no longer on the Desktop. The working copies it was built from are intact, and the byte check above does not depend on the ZIP |
| Regression on the accepted tree | Re-run 2026-12-16 after acceptance, on the same 10 files as §7: **1133 passed** (5 min 59 s) |
| Release procedure dry run | On 2026-12-16, in a throwaway clone, the §12.1 staging list and `COMMIT_MSG.txt` produced a commit that `verify_commit.py` passed (`RESULT: OK`, 20 paths, guard `fde8341c…`). Through the §12.3 launcher and wrapper on the dev runtime, the autoplan smoke passed **28/28** and the P1-AGENT-2 smoke **23/23**, with no foreign modules and every guard pin equal. The daily smoke (26/26) and the probe (17/17) were last run for the targeted-closure package. Nothing was installed |

Nothing was committed, pushed, installed or promoted, and no live run was
repeated. CLAUDE.md was not edited.

## 11. Backlog: disclosed limitations carried forward

None of these blocks the release. Each one needs its own authorization before
it is worked on. No new closure phase is opened for them.

**Authority and scope**

| # | Limitation | Where disclosed | Possible remedy |
|---|---|---|---|
| BL-1 | The guard cannot express a protected **directory** inside a create directory. In a `--no-plan` or direct session, a file created there is caught only after the round, and the session fails closed as a scope violation | §9 | Guard v5 with protected prefixes (a guard digest change) |
| BL-2 | An ordinary agent session that ends in an unexpected exception is not passed through the credential scrubber. Planner rounds are always scrubbed | Targeted-closure package | Run the scrubber in the session's outermost `finally` |
| BL-3 | The planner can read any tracked file in its copy, not only the ceiling. Its prompt carries the test interpreter's absolute path. Redaction is a backstop | Handoff §9.1 | None planned; disclosure is the control |
| BL-4 | A scope request is detected only from a write the guard blocked. A need stated only in prose is not one, and a denied request is not resumed | Handoff §9.2–9.3 | — |
| BL-5 | A planning consent is a local file; a same-account process could copy or forge it (A-19) | Handoff §9.7 | Outside the threat model |

**Planner and models**

| # | Limitation | Where disclosed | Possible remedy |
|---|---|---|---|
| BL-6 | F-2: the planner does not always list an unstated module location as an uncertainty | §3 | Prompt wording |
| BL-7 | MiniMax M3 has never planned a live task. A live M3-planner run needs its own PO approval. With M3 as planner and reviewer, a shared misreading is more likely to pass | §5.2 | A separately approved live task |
| BL-8 | The planner model is chosen per project profile. There is no per-task `--planner`; `--pairing reverse` swaps only the implementer and reviewer | §5 | — |
| BL-9 | The planner's continuation reuses the same Pi session, so a provider-side context limit ends it, terminally | Handoff §9.8 | — |

**Evidence gaps (offline evidence only)**

| # | Not exercised live | Where disclosed |
|---|---|---|
| BL-10 | Continuation after a rejected plan, `replan`, human plan edits, scope requests and expansion during a run, correction rounds, `--pairing reverse`, and per-task planning approval | §4 |
| BL-11 | Only one small synthetic repository was used live. The full multi-hour suite was not run for P1-AUTOPLAN-1 | §4, §7 |

**Operations**

| # | Limitation | Where disclosed |
|---|---|---|
| BL-12 | `agent-init` cannot express src-layout or narrowed-suite pytest options, so AIDO on its own repository needs a one-time profile adjustment | Handoff §9.5 |
| BL-13 | Pi refuses tools that are not in `--tools` before the guard sees the call. This is harmless, because nothing runs | Handoff §9.6 |
| BL-14 | The guard digest changes with this release, so any session staged but not run under guard v3 is refused as `harness_changed`. The dev checkout's copy of the guard has CRLF line endings (`54cc19c6…`), while Git and the installed runtime hold LF (`fde8341c…`). A session staged by one and run by the other is refused in the same way | Handoff §9.4; §12 |
| BL-15 | Still open from P1-DAILY-RELEASE §5: the reasoning-parameter derivation is code-pinned for Pi 1.7.0 and prints UNVERIFIED for later Pi versions. The serving path has a ~300 s per-attempt cutoff for long non-streaming requests | P1-DAILY-RELEASE report |
| BL-16 | CLAUDE.md is not synchronized with DEC-AGENT-4. That needs the PO's authorization | §8 |

**Closed by this release:** the `agent-init --help` crash recorded at
P1-DAILY-RELEASE. Its fix is `9b2d956` (Task-01b), which was never promoted
and ships with this release; all 14 agent commands' `--help` exit 0 on the
accepted tree.

## 12. Release procedure (each step only after the PO authorizes it)

The steps are in Windows CMD. Helper files are in
`C:\Users\LEVIN-Z\AIDO-p1autoplan\release\`:

| File | Purpose |
|---|---|
| `COMMIT_MSG.txt` | Commit message |
| `accepted-state.sha256` | Digests of the accepted tree |
| `verify_commit.py` | Proves the commit equals the accepted state |
| `verify_install.py` | Checks package files against the commit, the receipt, and the guard v4 marker and digest |
| `installed_smoke_wrapper.py` (`9add9e55…`), `installed_probe_launcher.py` (`394467e2…`), `venv_fingerprint.py` (`4b83a833…`) | Byte-identical copies of the helpers accepted at P1-DAILY-RELEASE |

**Before you start:**
- Close every AIDO process. No agent or task run may be mid-operation, and no
  session may be staged but not yet run (BL-14).
- The PO's own interactive Pi sessions may stay open.
- Run every command from a normal CMD window, not from inside the Claude
  desktop app (MSIX `%LOCALAPPDATA%` virtualization).

```cmd
set AIDO=%LOCALAPPDATA%\AIDO
set DEV=C:\dev\ai_dev_orchestrator
set REL=C:\Users\LEVIN-Z\AIDO-p1autoplan\release
```

### 12.1 Commit (PO authorization: commit)

Stage the 20 paths explicitly. Do not use `git add -A`.

```cmd
cd /d %DEV%
git add -- docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md docs/P1_AUTOPLAN_1_CLOSURE.md docs/P1_AUTOPLAN_1_HANDOFF.md experiments/p1_autoplan_offline_smoke/run_smoke.py experiments/p1_daily_offline_smoke/run_rdaily1_probe.py src/ai_dev_orchestrator/agent/candidate.py src/ai_dev_orchestrator/agent/commands.py src/ai_dev_orchestrator/agent/config.py src/ai_dev_orchestrator/agent/pi_guard.js src/ai_dev_orchestrator/agent/planning.py src/ai_dev_orchestrator/agent/projects.py src/ai_dev_orchestrator/agent/prompts.py src/ai_dev_orchestrator/agent/session.py src/ai_dev_orchestrator/agent/workspace.py tests/agent_fake_pi.py tests/test_p1_autoplan.py tests/test_approved_plan_handoff_models.py tests/test_diff_proposal_artifact_models.py tests/test_file_editing_approved_diff_models.py tests/test_patch_proposal_artifact_models.py
git status --short
```

`git status --short` must list exactly those 20 paths, all staged (`M ` or
`A `), with no `??` and no `__pycache__`. Then:

```cmd
git commit -F %REL%\COMMIT_MSG.txt
%DEV%\.venv\Scripts\python.exe -I %REL%\verify_commit.py %DEV%
```

`verify_commit.py` must print `RESULT: OK`, with the committed guard at
`fde8341c457f3369429bce66cd3f9766cfc625f90a23ea049179d96964f27a36` and only
the two recording documents listed as edited after acceptance. Record the
full SHA:

```cmd
git rev-parse HEAD
```

Below, `<NEW>` is that full SHA and `<short>` its first 7 characters.

### 12.2 Push (PO authorization: push)

`origin/main` is at `ab8edfe`. The push therefore publishes `9b2d956`
(Task-01b) and `<NEW>`.

```cmd
git push origin main
git ls-remote origin refs/heads/main
```

The second line must print `<NEW>`.

### 12.3 Candidate install and installed-runtime acceptance (PO authorization: promotion)

The official runtime `%AIDO%\venv` (`ab8edfe`) is not touched in this step.

```cmd
git -C "%AIDO%\source" fetch origin
git -C "%AIDO%\source" merge --ff-only <NEW>
py -3.14 -I -B "%AIDO%\source\deploy\windows\install_aido.py" install --venv "%AIDO%\venv-p1a-<short>"
```

The installer ends with its own check, which must print `RESULT: OK`. Then run
these checks on the candidate:

```cmd
py -3.14 -I %REL%\verify_install.py "%AIDO%\venv-p1a-<short>" "%AIDO%\source" <NEW>
for %c in (agent-init agent-projects agent-check agent-do agent-plan agent-planning-consent agent-start agent-approve agent-run agent-accept agent-status agent-review-start agent-review-approve agent-review-run) do @("%AIDO%\venv-p1a-<short>\Scripts\ai-dev-orchestrator.exe" %c --help >nul 2>&1 && echo %c OK || echo %c FAILED)
"%AIDO%\venv-p1a-<short>\Scripts\ai-dev-orchestrator.exe" agent-projects
```

| Check | Expected |
|---|---|
| `verify_install.py` | `RESULT: OK`: receipt = `<NEW>`, every package file byte-identical to the commit, none missing, no extras, guard v4 `fde8341c…`, `planning.py` present |
| `--help` loop | 14 × `OK` |
| `agent-projects` | `ledger-plan` with planner, and `p1daily-pilot`, both valid |

Installed regression. The extra test paths must be absolute:

```cmd
py -3.14 -I -B "%AIDO%\source\deploy\windows\run_installed_acceptance.py" --venv "%AIDO%\venv-p1a-<short>" --pytest-site %DEV%\.venv\Lib\site-packages --suite workflow -- "%AIDO%\source\tests\test_p1_autoplan.py" "%AIDO%\source\tests\test_p1_agent_session.py" "%AIDO%\source\tests\test_p1_agent2.py" "%AIDO%\source\tests\test_p1_daily.py" "%AIDO%\source\tests\test_p1_daily2_cli_env.py" "%AIDO%\source\tests\test_p1_agent_pi_guard.py"
```

Expected: **360 passed, 0 failed** (173 workflow + 75 autoplan + 21 session +
39 agent2 + 44 daily + 3 daily2-cli-env + 5 guard). These autoplan tests have
never run against an installed package before.

Real-Pi offline smokes. They use a scripted 127.0.0.1 model, so no real model
is called. Run them in a scratch folder (`%TEMP%\p1a-acc`):

```cmd
set PI=%APPDATA%\npm\node_modules\@earendil-works\pi-coding-agent\dist\cli.js
set NODE=C:\Program Files\nodejs\node.exe
set V=%AIDO%\venv-p1a-<short>
set OUT=%TEMP%\p1a-acc\cand
if not exist "%TEMP%\p1a-acc" mkdir "%TEMP%\p1a-acc"
"%V%\Scripts\python.exe" -I -B %REL%\installed_probe_launcher.py %DEV%\experiments\p1_autoplan_offline_smoke\run_smoke.py %DEV%\.venv\Scripts\python.exe %OUT%-autoplan.json -- --pi-cli-js "%PI%" --node "%NODE%" --out %OUT%-autoplan
"%V%\Scripts\python.exe" -I -B %REL%\installed_probe_launcher.py %DEV%\experiments\p1_daily_offline_smoke\run_smoke.py %DEV%\.venv\Scripts\python.exe %OUT%-daily.json -- --pi-cli-js "%PI%" --node "%NODE%" --out %OUT%-daily
"%V%\Scripts\python.exe" -I -B %REL%\installed_probe_launcher.py %DEV%\experiments\p1_daily_offline_smoke\run_rdaily1_probe.py %DEV%\.venv\Scripts\python.exe %OUT%-probe.json -- --pi-cli-js "%PI%" --node "%NODE%" --out %OUT%-probe
"%V%\Scripts\python.exe" -I -B %REL%\installed_probe_launcher.py %DEV%\experiments\p1_agent2_offline_smoke\run_smoke.py %DEV%\.venv\Scripts\python.exe %OUT%-agent2.json -- --pi-cli-js "%PI%" --node "%NODE%" --out %OUT%-agent2
```

| Smoke | Expected |
|---|---|
| Autoplan | 28/28 |
| Daily | 26/26 |
| R-DAILY-1 probe | 17/17 |
| P1-AGENT-2 v1 configs | 23/23 |

Each origin report (`%OUT%-*.json`) must show:
- `modules_not_from_installed_site: []`;
- `guard_source_inside_installed_site: true`;
- `guard_source_sha256` `fde8341c…`, and every guard copy and plan pin in the
  run equal to it;
- `smoke_exit: 0`.

**Stop rule.** Do not promote if any of these fails: an installer check, a
receipt or package mismatch, a guard digest, a `--help`, the regression, or a
smoke. The official runtime is untouched at this point, so there is nothing to
roll back. Keep the candidate for diagnosis.

A harness abort with no failing test, of the kind seen at P1-DAILY-RELEASE, may
be re-run once with `-v`. It is then disclosed and not counted as a pass.

### 12.4 Promotion

Install fresh into the default path. Never rename a candidate into place,
because console scripts embed their venv path.

```cmd
py -3.14 -I %REL%\venv_fingerprint.py "%AIDO%\venv" > %REL%\pre-promotion-venv.fingerprint.txt
ren "%AIDO%\venv" venv-backup-ab8edfe
py -3.14 -I %REL%\venv_fingerprint.py "%AIDO%\venv-backup-ab8edfe" > %REL%\backup-ab8edfe.fingerprint.txt
fc %REL%\pre-promotion-venv.fingerprint.txt %REL%\backup-ab8edfe.fingerprint.txt
py -3.14 -I -B "%AIDO%\source\deploy\windows\install_aido.py" install
```

`fc` must report no differences: the fingerprint holds only the file
count, byte count and digest, not the path. The install must end with
`RESULT: OK`.

### 12.5 Acceptance of the official runtime

Repeat every §12.3 check with `%AIDO%\venv` in place of
`%AIDO%\venv-p1a-<short>`, and with `set OUT=%TEMP%\p1a-acc\official`. The
expected results are the same.

Then check the PO's daily profiles. After the commit the dev repository is
clean, so both should report READY:

```cmd
"%AIDO%\venv\Scripts\ai-dev-orchestrator.exe" agent-check --project C:\Users\LEVIN-Z\AIDO-p1daily2\aido-self-qwen.yaml
"%AIDO%\venv\Scripts\ai-dev-orchestrator.exe" agent-check --project C:\Users\LEVIN-Z\AIDO-p1daily2\aido-self-m3.yaml
```

On 2026-12-16 both v2 profiles loaded under the accepted tree. Their only
failure was the then-dirty repository.

After promotion, §5.1's commands may use the official exe
(`%AIDO%\venv\Scripts\ai-dev-orchestrator.exe`) in place of the dev
checkout's.

### 12.6 Rollback

Use this if §12.5 fails, or if a defect appears after promotion. It restores
the runtime only. The Git commit and push stay as they are.

```cmd
ren "%AIDO%\venv" venv-failed-<short>
ren "%AIDO%\venv-backup-ab8edfe" venv
git -C "%AIDO%\source" reset --keep ab8edfe6f32c539bd0673e2e436a46c4a4a96198
"%AIDO%\venv\Scripts\ai-dev-orchestrator.exe" agent-projects
```

Afterwards `aido-install.json` in `%AIDO%\venv` names `ab8edfe`.

What a rollback means:
- Never run a backup venv in place under another name.
- `ab8edfe` has no `agent-plan` or `agent-planning-consent`, and its
  `agent-init --help` crashes again.
- v3 planning profiles such as `ledger-plan` are listed as `INVALID` (schema
  v1/v2 only), with exit 0. This was observed on 2026-12-16 with the current
  official runtime.
- v2 profiles (`p1daily-pilot`, `aido-self-qwen`, `aido-self-m3`) work in both
  runtimes.
- Sessions staged under guard v4 are refused there as `harness_changed`.
- Runs and planning records created by the new runtime stay on disk as files.
  Planning consents are not deleted.

Keep the older backups and candidates (`venv-backup-64d3313` and earlier,
`venv-p1d-ab8edfe`) as they are.
