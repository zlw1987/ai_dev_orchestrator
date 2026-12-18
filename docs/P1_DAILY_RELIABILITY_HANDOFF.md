# P1-DAILY-RELIABILITY — consolidated review package

Date: 2026-12-17. Base: `e20dea5` (main, the official runtime). **Every change
is uncommitted.** Nothing was committed, pushed or installed, no model was
called, and `CLAUDE.md` was not edited.

The Product Owner approved two amendments on 2026-12-17:
- **PO-AMEND-UX1**: operator prompts become menus and yes/no questions;
- **GA-1**: the `pi_guard.js` command descriptions.

Both are implemented here and recorded in policy §21.

Historical evidence, read and never modified:
- planning run `C:\Users\LEVIN-Z\AIDO-self\runs\planning\20261217T180909Z-cddedf3d`;
- implementation run `C:\Users\LEVIN-Z\AIDO-self\runs\20261217T184228Z-c73f7b9f`.

The stuck candidate is **not** recovered or accepted (PO instruction). Its
command-description change is superseded by §2.6 and GA-1.

**Nothing here is live-proven.** §9 gives the shortest live acceptance
procedure.

## 1. What the evidence showed

| # | Observation | Root cause |
|---|---|---|
| 1 | The planner's first attempt ended `turn_budget_exhausted` after 41 turns in 50 s. The reviewer ended "unavailable" after 21 turns in 17.6 s (find 2, grep 10, read 8) | The budgets were planner 40 and reviewer 20 turns. Fast models use about one tool call per turn |
| 2 | `tool read BLOCKED: AIDO policy: ${reason}…` was printed while the planner **read** `pi_guard.js`, and again while it read a test file quoting that text. A failed `rg` regex printed only `tool grep returned an error` | `describe_event` treated any result *containing* `AIDO policy:` as BLOCKED. The counters were right (audit: 0 blocked), but a genuine failure was neither named nor counted |
| 3 | Planning attempt 2 was rejected: `create.0.reason`, `approach` and `uncertainties` were over 600 characters. The bounded continuation repaired it | A 600-character cap, and no instruction to keep the plan at objective/scope/criteria level |
| 4 | The implementer ran the same six targets twice with no edit in between: `test_one` (263.9 s), then `task_verify` (264.1 s) | Nothing said AIDO verifies afterwards, or not to repeat identical runs |
| 5 | The run is stuck at `awaiting_acceptance`: verified, no valid review | The 20-turn reviewer budget. Recovery needed a hand-written review YAML, and the menu offered only `accept-without-review` |
| 6 | The candidate fixed the Python wording of `min_args` commands. Pi's tool description from `pi_guard.js` still said `optional args … no args = the full command` | `describe()` in the protected guard ignored `min_args` |
| UX | A session was lost to `accept-without-review'` (a stray trailing quote) | Each prompt compared raw text exactly, and anything else was a cancel |

## 2. Changes

### 2.1 Role budgets (item 1) — `agent/projects.py`

These are the defaults `agent-init` writes into **new** profiles. Each role's
budget stays explicit and separately editable in the profile.

| Role | max_turns | max_tool_calls | max_command_runs | wall clock / idle |
|---|---|---|---|---|
| Planner | 40 → **80** | 120 → **200** | 0 | unchanged |
| Implementer (correction rounds use these) | 80 → **100** | 200 → **250** | 20 | 3600 s / 600 s |
| Reviewer | 20 → **80** | 40 → **160** | 0 | unchanged |

- There is no separate correction budget: that would be a schema change, and
  100 ≥ 80 already.
- Wall-clock, idle and consent limits are unchanged. There is no token cap.

**No-progress signal.** A call identical to an earlier one in the same
attempt (same tool, same arguments) is marked `(identical to an earlier call;
#N)` in the progress line and counted as `repeated_tool_calls`. This is
reporting only: it stops nothing.

### 2.2 Tool progress reporting (item 2) — `agent/pi_harness.py`, `agent/session.py`

- `is_policy_refusal(event)`: a result is a guard refusal **only** when its
  text **starts with** `AIDO policy:` **and** it is either:
  - an error result, which is how Pi returns a guard block; or
  - the command tool's own `details.refused`.

  Source text that merely quotes the phrase is a successful read.
- Any other error is a **failure** with its reason:
  `tool grep FAILED: rg: regex parse error: …`, bounded to 240 characters.
- `HarnessOutcome` gains `failed_tool_calls` (Pi errors minus refusals) and
  `repeated_tool_calls`. Summaries read `blocked B, failed F[, repeated R]`.
  `blocked` still comes from the guard's own audit.
- Neither the Guard nor the planner's read-only authority is touched.

### 2.3 Planner narrative limit (item 3) — `agent/prompts.py`, `agent/planning.py`

- Narrative entries may be up to **2000** characters (was 600), including file
  and target reasons. Paths stay at 300.
- Schema, path, scope and authorization validation are unchanged.
- The planner contract now says:
  - keep the plan concise;
  - state the objective, scope, acceptance criteria, verification and
    uncertainties;
  - do not prescribe exact code, wording or line numbers.
- A plan whose rendered task text exceeds the existing 32 KiB task limit is now
  a schema error. The **existing bounded** continuation repairs it.

### 2.4 Duplicate test runs (item 4) — `agent/prompts.py`, `agent/planning.py`

- The implementer rules now say:
  - run focused tests first;
  - never repeat the same tests, under any command id, when no file changed;
  - AIDO runs the verification itself.
- The task prompt names the verification command as one not to run just to
  repeat tests.
- The planned `task_verify` description says AIDO runs it itself.
- AIDO's independent fresh-copy verification is unchanged and mandatory. No
  caching was added.

### 2.5 Reviewer-only recovery and resume (item 5) — `agent/review_session.py`, `agent/config.py`, `agent/commands.py`, `agent/session.py`

- `agent-review-start` takes **exactly one** of `--review-config <file>` (as
  before) or `--project <name>`.
  - With `--project`, the review config is that profile's reviewer role. Its
    bytes are frozen into the review directory like a file.
  - The plan records the profile's path and SHA-256 and the run's own
    reviewer. It says so when the two reviewers differ.
- The review config is parsed from the exact bytes that are hashed and frozen.
  The old second read is gone, and with it the window between read and freeze.
- The final decision on a candidate **without a valid review** offers
  `review`, which records nothing.
  - `agent-accept` prints the recovery commands.
  - `agent-do` (with `--project`) runs the recovery in place, in this order:
    1. the reviewer-only plan;
    2. its own approval;
    3. AIDO's re-verification (AG-8);
    4. the review;
    5. the final decision again.
  - The implementer is never invoked.
- **No silent substitution.** In `agent-do`, a project reviewer that differs
  from the run's reviewer is refused (`reviewer_differs_from_run`). Another
  model must be chosen explicitly with `agent-review-start`.
- `agent-do --run-dir <run>` resumes a run at `awaiting_session_approval`,
  `approved_ready_to_run` or `awaiting_acceptance`. Completed planning,
  implementation and verification are never repeated. A task, `--no-plan` or
  `--pairing` together with `--run-dir` is refused.
- **Binding is unchanged.** The review plan binds the candidate subject by
  digest. A valid review-only result binds at acceptance (DEC-AGENT-2,
  AG-7..AG-10). The run's own records are never modified.

### 2.6 Command descriptions (item 6) — `agent/session.py`, `agent/projects.py`, `agent/planning.py`, `agent/pi_guard.js` (GA-1)

- A command with `min_args > 0` is described with **one wording**:
  `(requires at least N and up to M args: …; at least N must be a target, not a flag; running it without one is refused)`.
- That wording appears in:
  - the system-prompt command list;
  - the session plan ("the agent **must** append …");
  - `agent-check`;
  - **Pi's own `aido_run_command` tool description** (GA-1, §4).
- "Target" fits non-test (`python_module`) commands too.
- A `min_args = 0` command keeps its earlier wording byte for byte.

### 2.7 Operator prompts — new `agent/interaction.py` (PO-AMEND-UX1)

One mechanism serves every agent-workflow prompt:
- planning consent and per-task planning approval;
- the session approval;
- the reviewer-only approval;
- the scope decision;
- the final decision;
- the planning `ok/edit/cancel` loop;
- the no-usable-plan prompt;
- the `agent-do` project picker.

| Requirement | Behaviour |
|---|---|
| Several actions | A **numbered menu**, each entry with its meaning. Answer by number or word |
| Binary decision | A **yes/no** question: `y`/`yes` or `n`/`no` |
| Legacy phrases | Aliases: `approve`, `reject`, `grant`, `plan`, `transmit`, `plaintext`, `allow`, `expand`, `deny`, `accept`, `accept-without-review`, `cancel` |
| Normalization | Surrounding whitespace and quote characters are removed, and case is ignored. **No** prefix, abbreviation or typo matching (`acc`, `yep`, `sure` are not answers) |
| Invalid / empty | A short message and the same question again. Nothing is recorded, and state is unchanged. Empty input is never a yes (there is no default) |
| Separate disclosures | The decision, the **source transmission** (model and host named) and, for http, the **plaintext transport** ("NOT TLS-ENCRYPTED; the source is sent unencrypted") are three separate yes/no questions |
| Acceptance without review | Choosing it is followed by a **separate** question: "NO INDEPENDENT REVIEW: no reviewer has checked this change. Apply it anyway?" `n` returns to the menu with nothing recorded. The record adds `without_review_confirmed` |
| Scope prompt (AG-17) | Invalid input is asked again with **no limit** and records **neither** allow nor deny. Only the chosen allow/expand, the chosen deny, or an interrupt ends it. An interrupt is recorded as deny (`answer: "interrupted"`): the scope is unchanged and the run continues, so completed work is kept |
| Outcomes kept apart | Reject is recorded; cancel records nothing; interrupt (Ctrl-C / EOF) records nothing; after 10 unrecognized answers the prompt stops with nothing recorded. Each record names how it was answered (`answer`: `word`, `number`, `yes_no`, `interrupted`) |
| Resume | An interrupted or cancelled run stays at its stage. `agent-do --run-dir` resumes it, and the cancel message prints that command |
| Show before deciding | The full plan, authorization details, diff and evidence are shown as before. The final decision adds `show` to display them again |
| Recovery | `review` is in the final-decision menu when there is no valid review |

Not changed: `task-approve` (ALPHA-2A, policy §11 D-2′). Its words and its
hand-typed H2 endpoint are outside this amendment, and CLAUDE.md describes
them.

## 3. Approved policy amendment (recorded in policy §21)

`docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md` gains:
- one `Amended` row in the header table;
- **§21 PO-AMEND-UX1 and GA-1**: the approval record, and the amendment rows
  UX1-1 to UX1-5 and GA-1, each naming the AG row it amends, its unchanged
  purpose, and the amendment.

§1–§20 keep their text. Released run records keep their meaning.

## 4. Guard change GA-1 — `agent/pi_guard.js`

| | |
|---|---|
| Version | `aido-pi-guard.v4` → **`aido-pi-guard.v5`** |
| Description | `min_args > 0`: `requires at least N and up to M args: …; at least N must be a target, not a flag; running it without one is refused`. This is AIDO's own wording, and a test proves they are identical |
| Refusal text | "needs at least N **target** argument(s)" (was "test target"). The hint names a "test file or test id" (pytest) or a "module or test id" (python_module) |
| Unchanged | Every allow/refuse decision, command permissions, argument validation, path enforcement, workspace confinement and budgets. The new test checks v4's exact decisions for both kinds and both counts |
| Digest (Git, LF) | `fde8341c…` → **`7a0a18d546b5a020ba587a0c8e4edf2aa200da3e5b6ab789d6945a12d3b4638b`** |
| Digest (dev checkout, CRLF) | **`2ed9671b0a71750df850e07b2b6c2edb4937423e51d3ccb8ae8c62d768d25058`** |
| Consequence | A session staged but not yet run under v4 is refused as `harness_changed` (BL-14). Run or cancel such sessions before promotion |

The guard diff is 13 insertions and 3 deletions. The other files touched for
GA-1:
- `tests/test_p1_agent_pi_guard.py` (new GA-1 regression test);
- `experiments/p1_daily_offline_smoke/run_rdaily1_probe.py` (accepts v5);
- the release pins in `verify_commit.py` and `verify_install.py` (§8).

## 5. The six verification points

| Point | Evidence (tests) |
|---|---|
| Invalid input never records an unintended approval or denial | `test_helper_reprompts_on_invalid_and_empty_input_without_deciding`, `test_helper_yes_no`, `test_acceptance_without_review_needs_a_separate_deliberate_confirmation`, `test_scope_prompt_asks_again_on_invalid_input_and_records_neither_allow_nor_deny`, `test_scope_request_denied_or_unasked_never_widens` |
| Reviewer-only recovery preserves the exact candidate and its evidence | `test_reviewer_only_recovery_uses_the_project_reviewer_and_binds_at_acceptance`. It checks that the review plan's subject equals the candidate's, that the candidate subject is unchanged afterwards, that every run record is byte-identical, that the implementer was never invoked, and the binding at acceptance. Also `test_recovery_never_substitutes_a_different_reviewer_silently` |
| Interrupted sessions resume without repeating development | `test_interrupted_planned_session_resumes_with_agent_do_run_dir_without_replanning` (the planner runs once and the implementer once, through acceptance), `test_cli_review_start_takes_exactly_one_source_and_agent_do_resumes_a_run`, `test_interrupting_or_cancelling_the_final_decision_preserves_the_run`, `test_scope_prompt_by_number_and_interrupt_is_a_labelled_deny_that_keeps_the_work` |
| Tool failures and refusals are told apart from source text | `test_reading_source_that_quotes_a_policy_refusal_is_not_blocked`, `test_genuine_refusals_and_failures_are_reported_distinctly`, `test_counters_separate_refusals_failures_and_repeats`, `test_session_summary_reports_blocked_failed_and_repeated_counts`. With real Pi: the daily smoke's genuine block still shows `BLOCKED` (§6) |
| Descriptions match the argument requirements | `test_ga1_descriptions_state_min_args_like_aido_and_refusals_are_unchanged` (real Node, both kinds, against the enforcement), `test_min_args_is_stated_wherever_arguments_are_described` |
| Authorization and execution boundaries intact | The full agent regression, unchanged except for tests updated for the approved prompt change (below). The guard's decisions are checked unchanged. Transmission and plaintext stay separate questions in every consent path |

**Existing tests changed:**
- `_answers` helpers now raise `EOFError` when exhausted (the real end of
  input).
- Three tests located the transmit prompt by its old text and now use call
  order.
- Three acceptance-without-review tests add the new `y` confirmation.
- `test_scope_request_denied_or_unasked_never_widens` now shows that a wrong
  word is asked again and then denied explicitly (UX1-4).

## 6. Test evidence (offline, dev `.venv`, fake Pi, synthetic repositories)

| Run | Result |
|---|---|
| All eight agent test files + `tests/test_cli.py`, final tree | **218 passed, 0 failed (421 s)** |
| New: `test_p1_daily_reliability.py` (20) + `test_p1_daily_reliability_planning.py` (8) | included above |
| `test_p1_agent_pi_guard.py` (real Node; GA-1) | included above |
| Real-Pi offline smokes (scripted 127.0.0.1 model, no real model): daily, R-DAILY-1 probe, autoplan, P1-AGENT-2 | **daily 26/26, R-DAILY-1 probe 17/17, autoplan 28/28, P1-AGENT-2 23/23 (all exit 0; guard v5 loaded in every audit)** |

The smokes' scripted server records a summary of each request, not the tool
descriptions Pi sent. GA-1's wording is therefore proven by the real-Node
guard test, and the smokes prove that guard v5 loads and enforces under real
Pi. The full repository suite (hours) was not run. Logs are in the review ZIP.

## 7. `aido-self` profile update (prepared; run by the PO after promotion)

Files are in `C:\Users\LEVIN-Z\AIDO-self\reliability\`:

| File | Purpose |
|---|---|
| `build_profile_update.py` | Starts from the registered profile's exact bytes (`9daa7015…`) and changes **only** six budget values. It proves nothing else changed and validates the result with AIDO's config model |
| `aido-self.yaml.v2.staged` | The result, sha256 `30875edc3f816247ee0d15814e5aa3eb7d52b0e0a26b17d019db93e98a475f82` (built and validated offline with the dev tree) |
| `update-profile.ps1` | Registers it with these checks: the official runtime is the expected commit; the registered file is exactly `9daa7015…`; it is backed up first. It then runs `agent-projects` and `agent-check`, and checks the other five profile files are byte-identical. `-Rollback` restores the backup |

The six budget changes:

| Role | max_turns | max_tool_calls |
|---|---|---|
| planner | 40 → 80 | 120 → 200 |
| implementer (and correction rounds) | 80 → 100 | 200 → 250 |
| reviewer | 20 → 80 | 40 → 160 |

Other profiles (`aido-self-qwen.yaml`, `aido-self-m3.yaml`, `ledger-plan`,
`p1daily-pilot`) are not changed. `aido-self` has no planning consent, so
nothing goes stale.

## 8. Release procedure (each step only after the PO authorizes it)

Run in a normal CMD window, not inside the Claude desktop app. Helper files
are in `C:\Users\LEVIN-Z\AIDO-p1reliability\release\`:

| File | Purpose |
|---|---|
| `COMMIT_MSG.txt` | Commit message |
| `accepted-state.sha256` | Digests of the reviewed tree (20 paths) |
| `verify_commit.py` | Proves the commit equals the reviewed state and pins guard v5 `7a0a18d5…` |
| `verify_install.py` | Checks package files against the commit, the receipt, the guard v5 marker and digest, and that `interaction.py` is present |
| `installed_smoke_wrapper.py`, `installed_probe_launcher.py`, `venv_fingerprint.py` | Byte-identical copies of the accepted helpers |

**Before you start:**
- Close every AIDO process.
- No session may be staged but not yet run (guard v5 makes it
  `harness_changed`).

```cmd
set AIDO=%LOCALAPPDATA%\AIDO
set DEV=C:\dev\ai_dev_orchestrator
set REL=C:\Users\LEVIN-Z\AIDO-p1reliability\release
```

### 8.1 Commit (authorization: commit)

Stage exactly these paths. Do not use `git add -A`:

```cmd
cd /d %DEV%
git add -- docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md docs/P1_DAILY_RELIABILITY_HANDOFF.md experiments/p1_daily_offline_smoke/run_rdaily1_probe.py src/ai_dev_orchestrator/agent/commands.py src/ai_dev_orchestrator/agent/config.py src/ai_dev_orchestrator/agent/interaction.py src/ai_dev_orchestrator/agent/pi_guard.js src/ai_dev_orchestrator/agent/pi_harness.py src/ai_dev_orchestrator/agent/planning.py src/ai_dev_orchestrator/agent/projects.py src/ai_dev_orchestrator/agent/prompts.py src/ai_dev_orchestrator/agent/review_session.py src/ai_dev_orchestrator/agent/session.py tests/test_p1_agent2.py tests/test_p1_agent_pi_guard.py tests/test_p1_agent_session.py tests/test_p1_autoplan.py tests/test_p1_daily.py tests/test_p1_daily_reliability.py tests/test_p1_daily_reliability_planning.py
git status --short
```

`git status --short` must list exactly those 20 paths, all staged,
with no `??`. Then:

```cmd
git commit -F %REL%\COMMIT_MSG.txt
%DEV%\.venv\Scripts\python.exe -I %REL%\verify_commit.py %DEV%
git rev-parse HEAD
```

`verify_commit.py` must print `RESULT: OK`. Below, `<NEW>` is the full SHA and
`<short>` its first 7 characters.

### 8.2 Push (authorization: push)

```cmd
git push origin main
git ls-remote origin refs/heads/main
```

The second command must print `<NEW>`.

### 8.3 Candidate install and installed acceptance (authorization: promotion)

This does not touch the official runtime.

```cmd
git -C "%AIDO%\source" fetch origin
git -C "%AIDO%\source" merge --ff-only <NEW>
py -3.14 -I -B "%AIDO%\source\deploy\windows\install_aido.py" install --venv "%AIDO%\venv-rel-<short>"
py -3.14 -I %REL%\verify_install.py "%AIDO%\venv-rel-<short>" "%AIDO%\source" <NEW>
for %c in (agent-init agent-projects agent-check agent-do agent-plan agent-planning-consent agent-start agent-approve agent-run agent-accept agent-status agent-review-start agent-review-approve agent-review-run) do @("%AIDO%\venv-rel-<short>\Scripts\ai-dev-orchestrator.exe" %c --help >nul 2>&1 && echo %c OK || echo %c FAILED)
py -3.14 -I -B "%AIDO%\source\deploy\windows\run_installed_acceptance.py" --venv "%AIDO%\venv-rel-<short>" --pytest-site %DEV%\.venv\Lib\site-packages --suite workflow -- "%AIDO%\source\tests\test_p1_autoplan.py" "%AIDO%\source\tests\test_p1_agent_session.py" "%AIDO%\source\tests\test_p1_agent2.py" "%AIDO%\source\tests\test_p1_daily.py" "%AIDO%\source\tests\test_p1_daily2_cli_env.py" "%AIDO%\source\tests\test_p1_agent_pi_guard.py" "%AIDO%\source\tests\test_p1_daily_reliability.py" "%AIDO%\source\tests\test_p1_daily_reliability_planning.py"
```

**Expected:**
- the installer and `verify_install.py` end with `RESULT: OK`, guard v5
  `7a0a18d5…`;
- the `--help` loop prints 14 × `OK`;
- the installed regression has 0 failures.

Then run the four real-Pi offline smokes exactly as in
`docs/P1_AUTOPLAN_1_CLOSURE.md` §12.3:
- replace `venv-p1a-<short>` with `venv-rel-<short>` and `%REL%` with this
  release folder;
- each smoke must pass, and its origin report must show `guard_source_sha256`
  `7a0a18d5…` and `smoke_exit: 0`.

**Stop rule:** any failure means no promotion. Nothing is rolled back,
because the official runtime is untouched.

### 8.4 Promotion

```cmd
py -3.14 -I %REL%\venv_fingerprint.py "%AIDO%\venv" > %REL%\pre-promotion-venv.fingerprint.txt
ren "%AIDO%\venv" venv-backup-e20dea5
py -3.14 -I %REL%\venv_fingerprint.py "%AIDO%\venv-backup-e20dea5" > %REL%\backup-e20dea5.fingerprint.txt
fc %REL%\pre-promotion-venv.fingerprint.txt %REL%\backup-e20dea5.fingerprint.txt
py -3.14 -I -B "%AIDO%\source\deploy\windows\install_aido.py" install
```

`fc` must report no differences, and the install must end with `RESULT: OK`.

### 8.5 Official-runtime acceptance and profile update

1. Repeat §8.3's checks with `%AIDO%\venv`.
2. Update the profile (§7):

```cmd
cd /d C:\Users\LEVIN-Z\AIDO-self\reliability
powershell -NoProfile -ExecutionPolicy Bypass -File update-profile.ps1 -ExpectedCommit <NEW>
```

It must end with `DONE`, `agent-check` exit 0, and the other profiles
unchanged (5/5).

### 8.6 Rollback

Restores the runtime and the profile. The commit and push stay.

```cmd
cd /d C:\Users\LEVIN-Z\AIDO-self\reliability
powershell -NoProfile -ExecutionPolicy Bypass -File update-profile.ps1 -Rollback
ren "%AIDO%\venv" venv-failed-<short>
ren "%AIDO%\venv-backup-e20dea5" venv
git -C "%AIDO%\source" reset --keep e20dea5dd47011d484d2b3e9a155052ec3aa5c9f
"%AIDO%\venv\Scripts\ai-dev-orchestrator.exe" agent-projects
```

Afterwards `aido-install.json` names `e20dea5`. Roll the profile back
**before** the runtime, or `e20dea5` will run with the larger budgets. That
would be harmless, but it is not the state that was accepted.

## 9. Shortest live acceptance procedure (separate authorization: live calls)

After §8.5, one small real task on `aido-self` covers every changed path:

```cmd
"%LOCALAPPDATA%\AIDO\venv\Scripts\ai-dev-orchestrator.exe" agent-do --project aido-self --transmit-approved-source --real-agent --task "<small real task>"
```

It sends source to the configured models over plaintext http.

**Pass if:**
1. **Prompts:**
   - planning approval, the session approval, transmission and plaintext are
     each asked separately and answered with numbers or `y`;
   - a deliberately wrong answer (for example `yep`) is asked again with
     nothing recorded.
2. The planner finishes in attempt 1, or with its one bounded repair. No plan
   entry is rejected at 600 characters.
3. No false `BLOCKED` line. Any `FAILED` line names its reason, and the summary
   shows `blocked B, failed F`.
4. Pi's tool description and the plan say `test_one` *requires* a target. No
   argument-less `test_one` is attempted, or it is refused with the "target"
   wording.
5. The implementer does not repeat an identical test run (no `repeated` in the
   summary, or a small count).
6. The review completes within the 80-turn budget.
7. At the final decision, `show` displays the evidence again, and then `1`
   accepts (reviewed).

**Optional recovery check, on the same or a later run.** If a run ends without
a valid review:
1. choose `review` at the final decision;
2. answer the review approval (`1`, `y`, `y`);
3. check that the candidate is re-verified and reviewed without the implementer
   running again;
4. accept by number.

## 10. Known limitations

- **Live behaviour is unproven:**
  - whether 80/100/80 turns suffice for M3/Qwen on this repository;
  - whether the implementer follows the no-repeat rule (a prompt rule; the
    `repeated` counter only reports);
  - whether the planner stays under 2000 characters without repair.
- Reviewer-only recovery re-verifies in a fresh copy (AG-8, mandatory). For a
  long suite that costs its runtime again (about 264 s for the stuck run).
- An interrupt at the scope prompt is recorded as a deny, which leaves the
  scope unchanged. The session cannot wait indefinitely for an absent human.
- After 10 unrecognized answers in a row, other prompts stop with nothing
  recorded. The run stays resumable.
- The planning edit loop (`ok`, `help`, `cancel`, plan commands) stays a
  command line, not a menu: it edits a plan rather than deciding.
- An interrupt **during planning review** cancels that planning (as before),
  and its records are kept. There is no planning resume: a new `agent-do`
  plans again. Resume (`agent-do --run-dir`) starts once a run exists, after
  the plan is approved.
- `task-approve` (ALPHA-2A) keeps its exact words and its hand-typed H2
  endpoint.
- `C:\Users\LEVIN-Z\AIDO-self\DAILY-USE.md` still describes typed words. It
  should be updated after promotion; the old words still work as aliases.
- The stuck run `20261217T184228Z-c73f7b9f` stays at `awaiting_acceptance`,
  unreviewed and undecided, as historical evidence. If it is ever decided
  later, note that its workspace is this dev tree. Accepting it would need a
  clean tree at `e20dea5`, and its change is superseded.
- The guard is a policy layer, not a sandbox (unchanged).

## 11. Authorizations still required

1. Commit (§8.1) and push (§8.2).
2. Runtime promotion (§8.3–§8.5), including the `aido-self` profile update.
3. Live calls for the acceptance task (§9).

No further policy amendment is needed for this package.
