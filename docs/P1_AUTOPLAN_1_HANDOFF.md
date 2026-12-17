# P1-AUTOPLAN-1 — Repository-aware task planning: independent-review handoff

**Status (2026-12-14):** implemented and accepted **offline** by its own tests,
and awaiting independent review. **The Product Owner approved DEC-AGENT-4 and
the §8 live exercise on 2026-12-14** ("Approve both"); the exercise is run by
the PO at a terminal.

- Nothing is committed, pushed or promoted.
- The official runtime is unchanged at `ab8edfe`.
- **Update 2026-12-16:** the PO ran the live exercise (R1, R2 and an R2
  follow-up). The results, findings and planner-selection instructions are in
  `docs/P1_AUTOPLAN_1_CLOSURE.md`. The text below is the pre-exercise handoff;
  statements such as "no live run" in §9 describe that moment.
- The contract amendment, **DEC-AGENT-4**, is policy §20 and is **APPROVED**
  (2026-12-14), for the scope stated there.
- **Update 2026-12-16: ACCEPTED.** ChatGPT accepted the targeted closure. The
  acceptance record, the backlog of disclosed limitations, and the release
  and rollback procedure are in `docs/P1_AUTOPLAN_1_CLOSURE.md` §10–§12.
  Commit, push and promotion each still need the PO's authorization.

## 1. Git state and baseline

| Item | Value |
|---|---|
| Branch / HEAD | `main` at `9b2d956` (Task-01b, committed by the PO; 1 ahead of `origin/main`, not pushed) |
| Official runtime | `ab8edfe6f32c539bd0673e2e436a46c4a4a96198`. It was **not touched**: no install, no promotion. |
| This work | Uncommitted working-tree changes on top of `9b2d956`: 14 modified files, about 885 lines added and 35 removed, plus 3 new files (below) |
| Task-01b and operator changes | Preserved. Task-01b's files are only extended; nothing was reverted. |
| CLAUDE.md | Not edited. A sync needs separate authorization. |

## 2. The workflow it delivers

```text
one-time:  agent-init --planning ...           (registers a v3 project PROFILE: the authority ceiling)
           agent-planning-consent --project P  (optional, revocable; otherwise each task asks)
per task:  agent-do --project P --transmit-approved-source --real-agent
             -> you type the request in plain language
             -> planning authority checked (consent, or your typed per-task approval) BEFORE anything is sent
             -> the read-only planner reads a disposable copy, proposes files / new files / tests / commands
             -> AIDO validates it against the profile; you adjust it in the terminal (ok / remove / expand / test / replan ...)
             -> the released session: your one typed approval, implementer, AIDO verification in a fresh copy,
                independent review, bounded correction, your accept or reject
```

No task file, scope file, YAML edit or command profile edit is needed per
task, and no external AI prepares the task. The profile stays unchanged
between tasks; the smoke checks this with `profile_unchanged_between_tasks`.

## 3. What changed

### New files

| File | Content |
|---|---|
| `src/ai_dev_orchestrator/agent/planning.py` | Planning authority: the project consent (grant, show, revoke, stale and expiry checks) and the per-task approval. The planning copy and discovery. The read-only planner round: at most 2 attempts, with the continuation only after a completed but rejected reply. The strict plan parser. Validation of every item against the profile and the pinned tree. Rendering and terminal edits. Derivation of the task config and task text. The handoff to the unchanged `start_session_text`. |
| `tests/test_p1_autoplan.py` | 25 deterministic offline tests: fake Pi, plus one test on the real `pi_guard.js` under node. See §5. |
| `experiments/p1_autoplan_offline_smoke/run_smoke.py` | An end-to-end smoke test on the **real Pi and the real guard** against a scripted local `127.0.0.1` provider. It runs two tasks on one profile and makes 28 checks. |

### Modified files

| File | Change |
|---|---|
| `agent/config.py` | Schema `v3` adds `planner`, `planning` (`verify_with`, `mandatory_targets`, `protected_paths`, plan-size and expansion bounds) and `task_scope` (bindings and ceilings, AIDO-written only). Adds `parameters.min_args` (`v2`/`v3`). Adds static checks of target syntax. `v1`/`v2` are unchanged. A `v1` file that uses `min_args` is refused. |
| `agent/pi_guard.js` | Guard `v4`: `min_args` refuses a parameterized command with fewer non-flag targets. **The guard digest changed**, so a plan staged by an older runtime is refused as `harness_changed`. Plan the task again. |
| `agent/session.py` | The plan shows a `PLANNED TASK` block. `planned_head` is re-checked at run time. The new `planner` role is added to the harness. Scope requests during a run are decided by typed `allow` or `expand`, recorded write-once, and resume the same Pi session. The result lists the decisions and unanswered requests. |
| `agent/candidate.py` | The integrity check honours the listed scope decisions after checking each one's digest, run and plan binding. |
| `agent/prompts.py` | The planner prompt and contract. The continuation prompt. The scope-request note and the grant prompt. The released implementer text is byte-identical when no scope requests apply. |
| `agent/commands.py` | `agent-do` adds planning by default on a v3 profile, plus `--no-plan` and `--pairing`. `agent-init` adds `--planning`, `--planner`, `--mandatory-test` and `--protected`. New commands `agent-plan` and `agent-planning-consent`. |
| `agent/projects.py` | `build_project_config` writes a v3 profile when planning. `test_one` gets `min_args: 1`. `agent-check` reports the planner, the ceilings and the consent status. `agent-projects` shows the planner. |
| `tests/agent_fake_pi.py` | A new `blocked_writes` scenario step that writes guard-blocked audit records. |
| 4 CLI pin tests (`test_*_models.py`) | Add the two new command names. |
| `experiments/p1_daily_offline_smoke/run_rdaily1_probe.py` | Accepts guard `v3` or `v4`. |
| `docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md` | Appends §20, DEC-AGENT-4 (**PROPOSED**). |

### Model roles

The defaults are planner `qwen3.8-27b`, implementer `qwen3.8-27b` and
reviewer `minimax-m3`. The reverse pairing swaps the implementer and reviewer
for one task: `--pairing reverse`, or `pairing reverse` in the plan.

ROLE, HARNESS (Pi), BACKEND (LiteLLM) and MODEL are separate settings. The
harness is the existing Pi through capability checks; no Pi version is pinned.

## 4. Contract amendment (PROPOSED)

Policy §20, DEC-AGENT-4, has five rows. Each is the smallest amendment that
admits the capability:

| Row | What it admits |
|---|---|
| AG-15 | A read-only planner model call and its source disclosure, only under (a) a revocable, bound and expiring **project planning consent**, or (b) a typed **per-task planning approval** (60 min). Registration authorizes nothing. |
| AG-16 | The profile is a ceiling, and the planner derives a narrower task scope. AIDO validates it; a model cannot widen it. The original request is authoritative. |
| AG-17 | Human task-scoped expansion during a run (`allow` / `expand`), bounded, recorded and resumed in the same session. Protected paths are never grantable. |
| AG-18 | Planner-derived verification: `verify_with` plus mandatory and planned targets, all validated. `min_args` closes the Task-01b gap, where an argument-less `test_one` ran the whole suite for 600 s. |
| AG-19 | One continuation for a completed but rejected plan. This deliberately differs from the reviewer's rule, and §20 says so. The planner may share a model with another role. |

The **one-decision approval request** is at the end of §20. It covers the
amendment and the live exercise in §8.

## 5. Functional acceptance evidence (offline, deterministic)

`tests/test_p1_autoplan.py` passes all 25 tests in 73 s. Every test uses a
synthetic Git repository under `tmp_path`, and no test opens a socket.

| Required coverage | Tests |
|---|---|
| Valid plans | `test_per_task_planning_approval_then_plan_and_session`, `test_two_requests_one_profile_end_to_end` |
| Invalid plans | `test_plan_reply_is_parsed_strictly_never_repaired` (envelope, fence, two blocks, extra key, empty scope, wrong type, duplicate key, terminal control characters), `test_invalid_plan_gets_one_continuation_then_a_valid_plan_is_used`, `test_unusable_plan_twice_never_becomes_authority` (including a terminal stall) |
| Out-of-profile requests | `test_out_of_profile_items_need_an_explicit_expansion_decision`, `test_expansion_disabled_makes_out_of_profile_items_invalid`, `test_human_plan_edits_are_validated` |
| Planner tries to write or run commands | `test_real_guard_blocks_planner_writes_and_commands_and_enforces_min_args` (real `pi_guard.js` under node), `test_planner_changing_its_copy_invalidates_the_plan`, the read-only tool and policy assertions in `test_per_task_planning_approval_then_plan_and_session` |
| Missing or stale planning authority | `test_no_authority_no_transmission` (nothing is sent; also covers EOF at a prompt), `test_project_consent_grant_reuse_stale_expired_revoke`, `test_consent_revoked_between_planning_and_replan_stops_replanning` |
| Safe test selection and command defaults | `test_real_guard_..._min_args` (a zero-argument and a flags-only `test_one` are refused), `test_two_requests_one_profile_end_to_end` (the task verification argv is `verify_with` plus mandatory plus planned targets) |
| Approved and denied scope expansion | `test_scope_request_allowed_resumes_the_same_session_and_is_accepted`, `test_scope_request_for_a_new_file_on_a_task_planned_without_creations`, `test_scope_request_denied_or_unasked_never_widens`, `test_tampered_scope_decision_is_refused_at_acceptance` |
| Changed repository baseline | `test_changed_baseline_after_planning_is_refused`, `test_profile_changed_during_planning_is_refused` |
| Manual workflow compatibility | `test_manual_workflow_on_a_planning_profile_and_v2_configs_unchanged`, `test_v3_profile_loads_and_v2_v1_boundaries_hold` |
| Recovery and final acceptance | `test_recovery_a_planned_session_continues_with_the_standard_commands`, plus the acceptance steps in the end-to-end tests |
| Model pairing | `test_agent_init_planning_writes_a_v3_profile_with_the_po_pairing`, `test_human_plan_edits_are_validated` (reverse pairing) |
| CLI | `test_cli_planning_consent_show_and_revoke` |

## 6. Targeted regression (not the multi-hour full suite)

| Suite | Result |
|---|---|
| `test_p1_agent_session`, `test_p1_agent2`, `test_p1_daily`, `test_p1_daily2_cli_env`, `test_p1_agent_pi_guard`, and the 4 CLI pin files (`test_approved_plan_handoff_models`, `test_diff_proposal_artifact_models`, `test_file_editing_approved_diff_models`, `test_patch_proposal_artifact_models`) | **1058 passed** (3 min 52 s) after the final source changes |
| `test_p1_autoplan.py` | **25 passed** |
| Released daily real-Pi smoke (`experiments/p1_daily_offline_smoke/run_smoke.py`) on guard v4 | exit 0, **26/26** checks true |
| R-DAILY-1 probe (`run_rdaily1_probe.py`) on guard v4 | exit 0, **17/17** checks true |

The full multi-hour suite was **not** re-run. The change touches only the
agent package, and the suites above are the agent's and CLI's own.

## 7. Offline real-Pi integration evidence

`experiments/p1_autoplan_offline_smoke/run_smoke.py` runs the real Pi 1.9.1
(`node` plus the npm global `cli.js`) and the real guard v4 against a scripted
SSE provider on `127.0.0.1` with a dummy key that is never persisted.

**Run `offline-smoke-3`** (evidence in
`C:\Users\LEVIN-Z\AIDO-p1autoplan\offline-smoke-3\` and `offline-smoke-3.log`)
passed all **28 checks**. It does the following:

- It creates one profile with `agent-init --planning`.
- It grants the consent interactively.
- **Task A** goes from a natural-language request to a plan. Along the way:
  - the planner's first reply is unusable and is rejected; the continuation is valid;
  - the planner's attempt to use an unavailable tool does nothing;
  - a zero-argument `test_one` is refused by the guard and a targeted `test_one` runs;
  - a write outside the task scope is blocked, surfaced, `allow`ed and recorded, and the same session resumes;
  - the run is verified, reviewed, accepted and applied.
- **Task B** is a different request with a different scope and different
  verification targets, on the same unchanged profile, reusing the consent.

The checks confirm that each role used the model expected for it, and that
AIDO committed nothing.

`offline-smoke-2`, the same script one revision earlier, also passed 28/28.
`offline-smoke-1` failed 2 checks because of two bugs in the smoke script
itself, which were fixed. These are kept for the record.

## 8. Live exercise: APPROVED 2026-12-14, run by the PO

**Repository:** a fresh copy of the DEC-AGENT-3 synthetic `ledger` repository.

- Built offline by `experiments/p1_daily_pilot/build_pilot.py` at
  `C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\repo` (a baseline commit; the
  tree is clean).
- Non-production, with no AMAX data.
- Hidden acceptance tests are at `...\exercise\hidden\`, outside the
  repository, and are never sent.
- The original pilot repository (`AIDO-p1daily\pilot\repo`) is untouched.

**Offline dry-run** (placeholder endpoint, `...\exercise\dry-run\`):

- The profile below loads as v3 (`verify_with test_one`, `min_args 1`).
- The real Pi identity check passes.
- Planning **refuses with `planning_authority_missing`** before anything is
  created or sent.
- Item checks: `ledger/store.py` is accepted; `ledger/models.py` and
  `tests/test_report.py` are refused as protected; `tests.nope` is refused as
  no module.

**Two requests with different file scopes and test needs.** These are real
feature requests, not manufactured defects.

1. **R1, modify only:** "Make `Ledger.add` reject an entry whose amount is
   zero or has more than two decimal places, with a clear `ValueError`.
   Valid entries must behave exactly as before. Add tests for both
   rejections."
   Expected scope: `ledger/store.py` and `tests/test_store.py`. Target:
   `tests.test_store`, plus the mandatory `tests.test_report`.
2. **R2, create plus modify:** "Add CSV export and monthly totals to the
   ledger: a `to_csv(ledger)` that writes a `date,account,amount,memo` header
   and one row per entry sorted by date, with ISO dates, two-decimal amounts
   and correct quoting; and a `monthly_totals(ledger, account)` in the report
   module that returns month to total in month order and rejects a blank
   account. Add tests."
   Expected scope: create `ledger/export.py` and `tests/test_export.py`;
   modify `ledger/report.py`. The hidden tests judge it independently.
   **Correction 2026-12-16:** this request never names `ledger/export.py`,
   although the hidden tests import it. That mismatch is an error in the
   exercise, not a product defect; see the closure record, §2.

**Models:** planner and implementer `qwen3.8-27b`, reviewer `minimax-m3`.

It runs from the **development checkout's venv**, which has this uncommitted
code, so the official runtime stays untouched. All commands are Windows CMD.

### 8.1 One-time onboarding (CMD)

The reviewer and implementer environment variables (`AIDO_LITELLM_BASE_URL`,
`AIDO_LITELLM_API_KEY`) are the PO's existing ones. Type your endpoint
authority in place of `<scheme://host:port/base>`. Add
`--allow-insecure-http` only if it is http.

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-init --planning --name ledger-plan --workspace "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\repo" --python "C:\dev\ai_dev_orchestrator\.venv\Scripts\python.exe" --test-runner unittest --editable ledger/ --editable tests/ --create ledger/ --create tests/ --mandatory-test tests.test_report --protected tests/test_report.py --protected ledger/models.py --runs-root "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\runs" --endpoint <scheme://host:port/base> --allow-insecure-http
```

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-check --project ledger-plan
```

Then grant the optional project planning consent. You type `grant`, then
`transmit`, then `plaintext` for http. Skip this step to approve planning per
task instead.

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-planning-consent --project ledger-plan
```

### 8.2 Daily use (CMD)

Run one request:

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-do --project ledger-plan --transmit-approved-source --real-agent
```

Type the request when asked, and finish it with a line containing only `.`. (Without `--project`, AIDO lists the projects and asks which one.) At the plan, type
`ok`, or adjust it first: `help` lists `remove`, `expand`, `modify`,
`create`, `test`, `command`, `clarify`, `criterion`, `pairing` and `replan`.
Then type your session approval (`approve`, `transmit`, `plaintext`). If a
scope request appears during the run, answer `allow`, `expand` or anything
else to deny. Finish with `accept` or `reject`.

AIDO never commits. Before the next request, the PO commits the accepted
change in the exercise repository by hand, because planning needs a clean
tree:

```cmd
git -C "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\repo" add -A
```

```cmd
git -C "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\repo" commit -m "exercise: accepted R1"
```

After R2 is accepted, judge it with the hidden tests:

```cmd
set PYTHONPATH=C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\repo
```

```cmd
"C:\dev\ai_dev_orchestrator\.venv\Scripts\python.exe" -B -m unittest discover -s "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\hidden" -t "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\hidden" -v
```

```cmd
set PYTHONPATH=
```

The two requests are also saved as `...\exercise\R1.txt` and `R2.txt`; add
`--task-file "C:\Users\LEVIN-Z\AIDO-p1autoplan\exercise\R1.txt"` to `agent-do`
to use one instead of typing it.

Other commands:

- Reverse pairing for one task: add `--pairing reverse` to `agent-do`.
- Plan only, then use the standard commands: `agent-plan --project ledger-plan --transmit-approved-source --real-agent`, then `agent-approve`, `agent-run` and `agent-accept`.
- Manual workflow, using the whole profile as the scope: `agent-do ... --no-plan`.
- Show the consent: `agent-planning-consent --project ledger-plan --show`.
- Revoke the consent: `agent-planning-consent --project ledger-plan --revoke`.

## 9. Limitations and residual risks

1. **The planner discloses what it reads.** It can read any tracked file in
   the copy, not only the ceiling. The prompt also carries the profile's
   command descriptions, which include the absolute path of the test
   interpreter. Redaction is a backstop, never a guarantee.
2. **Scope requests during a run are human-only.** They are decided only
   under `agent-do` at a terminal. `agent-run` reports them but never grants
   them. A denied request is not resumed; the implementer continues within
   its scope or ends.
3. **A request is detected only from a write the guard blocked.** A need the
   implementer only describes in prose is not a scope request.
4. **The guard v4 digest change invalidates staged plans.** A session staged
   but not yet run under the old guard is refused as `harness_changed`. Plan
   it again.
5. **`agent-init` cannot express src-layout or narrowed-suite pytest
   options** (for example `-o pythonpath=src`). AIDO on its own repository
   therefore still needs a one-time profile adjustment at onboarding (as
   `aido-self-qwen.yaml` did); it does not need one per task. This is the
   reason the exercise uses the `ledger` repository.
6. **Pi refuses tools that are not in `--tools`** with "Tool … not found"
   before the guard sees the call. This is observed with Pi 1.9.1 and is
   harmless, because nothing runs.
7. **A planning consent is a local file.** A same-account process could copy
   or forge it (A-19). The consent binds the profile digest, workspace,
   planner model and endpoint, and is re-checked before every round.
8. **The planner's continuation reuses the same Pi session.** A provider-side
   context limit can still end it; that outcome is terminal.
9. **Not done:** no live run, no install into the official runtime, no
   CLAUDE.md sync, no commit, push or promotion.

## 10. Decisions requested from the Product Owner

1. ~~Approve or reject DEC-AGENT-4 (policy §20) and the §8 exercise.~~
   **Approved 2026-12-14.**
2. After the exercise, and after independent review: decide on commit, push
   and runtime promotion. The official runtime `ab8edfe` stays in place until
   then.
