# P0-CLOSURE / P1-AGENT-1 — Consolidated Handoff

| | |
|---|---|
| Lead engineer | Claude Code |
| Architect / independent final reviewer | ChatGPT |
| Product Owner | Human operator |
| Date | 2026-11-30 |
| Baseline | `55c4d63f18c9fd4baf86f55cdf5ce1cb53df6fc8` (main = origin/main) |
| P1 source state | **Uncommitted** in the working tree (not committed, not pushed, not installed) |
| Live model calls made | **Yes, after PO approval (2026-12-01/02):** three pilot sessions on the disposable pilot repository only (§8A) |
| CLAUDE.md | **Unchanged** |

## 1. Results at a glance

| Item | Result |
|---|---|
| Runtime promotion of 55c4d63 | **DONE.** Official `AIDO\venv` = 55c4d63; installer `check` RESULT OK; previous runtime kept as `venv-backup-55239e1` (§2) |
| Release exception / Alpha closure | Recorded in policy §16; historical P0-FINAL-RELEASE outcome unchanged (PARTIAL, no packet) |
| Harness integration | The operator's installed **Pi 1.7.0** runs under AIDO supervision, with an AIDO guard extension and an isolated agent dir (§3) |
| Vertical slice | `agent-start` / `agent-approve` / `agent-run` / `agent-accept` / `agent-status`, implemented (§4) |
| Offline tests | Full `tests/` suite **6237 passed, 0 failed** (1 h 51 min); includes 21 session + 5 guard (real Node) tests |
| Offline real-harness smoke | **16/16 checks** through the real Pi binary and real guard against a scripted local model server (§7.3) |
| Contract decision | **DEC-AGENT-1 APPROVED** by the PO 2026-11-30 (policy §17 approval record; item 4 superseded 2026-12-01). CLAUDE.md not synced |
| Live pilot | **Complete vertical slice achieved in run 3** (§8A): M3 implemented the 2-file change in 43 s, AIDO verification 17/17, gpt-oss-20b valid review (`changes_requested`, 4 findings, 1 substantive), PO typed `accept`, post-apply verification 17/17. Runs 1 and 2 ended with an unavailable review (reviewer configuration, not implementer) |

## 2. Runtime promotion (P0-CLOSURE)

Done with the accepted procedure (P0-RELEASE-1 / P0-UX2B). Evidence:
`C:\Users\LEVIN-Z\AIDO-p0closure\` (`REPORT.md`, `preflight.txt`, `promotion.log`,
`install.log`, `official-check.log`, `official-probe.txt`,
`compare-official-vs-candidate.txt`, `fp-before.json`, `fp-after.json`, `fp-compare.txt`).

- `AIDO\source`: fast-forwarded by exact SHA from 55239e1 to 55c4d63; no tracked modification.
- `AIDO\venv` was renamed to `AIDO\venv-backup-55239e1`. The fingerprint is
  identical to the pre-promotion official venv.
- Fresh install from the source checkout:
  - receipt `source_commit` 55c4d63, receipt sha256 `46c51fbd…ce4c`;
  - wheel `afc49edf…93f8`.
- `check`: RESULT OK, covering:
  - commit match;
  - import origin `AIDO\venv\Lib\site-packages`;
  - non-editable install, no `.pth`, exact lock;
  - `pip check` clean;
  - offline doctor/start/status smoke.
- Identity with the accepted candidate `venv-release1-55c4d63`: 1734/1758 files
  are byte-identical. The 24 that differ are the known install-path class.
  **0 AIDO package source files differ.**
- Untouched: `venv-release1-55c4d63`, `venv-backup-c6e992c4` and
  `venv-backup-dc2222d` keep the same fingerprints.
- No inference request was made. The suite was not rerun. The historical Cron
  reviewer was not retried.
- Rollback (verified possible, not exercised):
  `ren AIDO\venv venv-failed-55c4d63`, `ren AIDO\venv-backup-55239e1 venv`,
  `git -C AIDO\source reset --keep 55239e1ac035e0c280ed309a6b55bace4f413d4f`.

The release exception and the closure of the supervised single-file Personal
Alpha milestone are recorded in policy §16, without rewriting the historical
outcome.

## 3. Agent-harness integration: approach and rationale

**What exists.** Phases 5F3A/5F3B built a large Pi containment apparatus. It
lives in `experiments/pi_harness_cfg1` and related directories:
- confinement design;
- profile qualification;
- runtime provisioning;
- named-pipe brokers;
- a qualification corpus.

It never reached a model, and it is on HOLD behind authority requirements
(PPS service, TPC-1/2) that this brief explicitly does not want. Meanwhile the
PO's own Pi 1.7.0 works with MiniMax M3 through the AMAX LiteLLM endpoint.

**Decision: reuse the operator's installed Pi as the harness, unchanged, and
make AIDO the supervisor around it.** That is the shortest viable path, for
three reasons:

1. AIDO writes no agent loop, tool protocol or model client for the agent. Pi
   provides read/edit/write/ls/grep/find, multi-turn tool use, streaming,
   sessions and continuation.
2. Pi exposes exactly the integration surfaces AIDO needs:
   - `--mode json`, a strict JSONL event stream with turns, tool executions,
     stop reasons and usage;
   - `--agent-dir`, for an isolated per-session configuration;
   - `-e` extension loading, where a `tool_call` hook can block and
     `registerTool` adds a custom tool;
   - `--tools` allow-lists;
   - `--session` continuation;
   - settings that switch off its own retry, cache warming and compaction, and
     that never trust project-local files.
3. A no-model feasibility run proved every surface on this machine before any
   AIDO code was written.

Earlier experiments' **ideas** carry over (outcome taxonomy, "a stall is
terminal", fixture freeze with reference/alternative/mutants). Their **code**
does not: it was built for an isolation threat model the PO has now set aside
for the Personal Alpha/Beta.

**ROLE / HARNESS / BACKEND / MODEL stay distinct** in the config and in every
record:

| Concept | Where it lives |
|---|---|
| Role | `implementer` / `reviewer` blocks |
| Harness | `harness: {kind: pi, node_executable, pi_cli_js}`, pinned by SHA-256 together with the guard |
| Backend | `provider: {kind: litellm, endpoint}` |
| Model | `implementer.model` / `reviewer.model`; the two must differ (enforced) |

Nothing here qualifies a model. MiniMax M3's earlier supervised qualification
is not reused as evidence for Pi + M3; the pilot is the first harness-specific
evidence.

## 4. Implemented capability

New package `src/ai_dev_orchestrator/agent/`, plus five CLI commands.

```text
agent-start   (offline)     prove clean repo @HEAD, pin harness, write session plan
agent-approve (interactive) ONE human decision for the whole bounded session
agent-run     (--transmit-approved-source --real-agent)
                implementer Pi session in a disposable copy
                → AIDO scope check → AIDO frozen verification
                → up to N correction rounds (Pi session continued with AIDO-observed failure)
                → independent review by a different model (Pi, read-only, streaming)
agent-accept  (interactive) final human decision: apply exact post-images (uncommitted) or reject
agent-status  (read-only)   derived stage, result, next command
```

**Workspace and writes** (`workspace.py`).
- The repository is proven wholly clean at a bound HEAD with the accepted 5F2C
  **read-only** Git gates. No Git operation was added.
- Every tracked file is copied into `baseline/` (AIDO's reference) and
  `workspace/` (the agent's copy). The agent never touches the real repository.
- After the agent finishes:
  - changes to editable files form the proposal;
  - any change or deletion of another tracked file is a `scope_violation`, and
    the session fails closed;
  - new untracked files are reported and never applied.
- `agent-accept` writes each accepted post-image atomically. Each write is
  bound to its pre-image SHA-256 and to the same HEAD on a still-clean tree;
  otherwise it is `apply_refused` and nothing is written.
- AIDO then re-runs verification in the real repository. Nothing is staged or
  committed.

**Harness supervision** (`pi_harness.py`).
- One `node cli.js --mode json` process per round, with:
  - an isolated agent dir (temporary, deleted afterwards);
  - `models.json` holding `apiKey: "$AIDO_LITELLM_API_KEY"`, so no key is
    written to disk;
  - every discovery source off, plus `--offline` and `-na`;
  - a minimal environment, never `os.environ`;
  - the prompt sent on stdin.
- AIDO reads the event stream continuously. It owns a monotonic wall-clock
  deadline, an idle (no-event) timeout and a turn budget, and kills the direct
  Pi process when one expires. The policy text travels with each outcome:
  AIDO's wait ending is not cancellation, and a stall is terminal.
- Outcomes are classified from observable facts only:
  - `completed`;
  - `provider_output_exhausted` (provider-native length finish);
  - `provider_error`;
  - `aborted`;
  - `stalled` (no event for the idle bound);
  - `deadline_exceeded`;
  - `turn_budget_exhausted`;
  - `tool_budget_exhausted`;
  - `harness_failed` (no clean settle, or the guard not proven loaded with this
    exact policy).
- Usage is recorded only when the provider reported it; otherwise it is
  **unknown, never zero**.

**Guard extension** (`pi_guard.js`, plain JavaScript; tested under real Node).
- Blocks:
  - any tool not on the allow-list;
  - reads outside the copy (after realpath; `~`, `..`, absolute paths and links
    are resolved first);
  - edit/write unless the path is exactly an editable file.
- Registers one tool, `aido_run_command`. It runs only a plan-named profile:
  fixed argv, `shell:false`, cwd = copy, environment rebuilt from a name
  allow-list (no `AIDO_*`), a timeout and an output cap.
- Enforces tool-call and command-run budgets (block + terminate).
- Writes an audit JSONL. Its first record (`guard_loaded`, bound to the policy
  SHA-256) is required.

**Correction.**
- Rounds are triggered only by AIDO's own failed verification.
- The fed-back prompt carries AIDO-observed facts only: the exit code and the
  redacted output tail.
- Continuation uses Pi's own session (`--session`).
- Bounded by `correction.max_rounds` (≤ 3). Budgets apply per round.
- No human restore and no per-round approval.

**Review** (`session.py` `_review`).
- A different model, through the same harness:
  - read-only tools, optional (`tools: none` is available);
  - streaming;
  - an explicit thinking level, sent as `reasoning_effort` where the model
    supports it;
  - focused, efficiency-oriented instructions.
- The final message goes through the **unchanged** strict `ModelReviewResult`
  parser.
- At most 2 attempts. The second is a fresh, tool-less session, and it runs only
  after a completed-but-unusable reply or a provider length finish. A stall or
  error is terminal.
- If no valid review exists, acceptance requires typing `accept-without-review`.

**Evidence** lives under `<runs_root>/<run-id>/`:

| Path | Contents |
|---|---|
| `00-agent-config.yaml`, `01-task.md`, `02-session-plan.json` | Frozen inputs |
| `03-session-approval.json` | The human decision |
| `04-run-started.json` | Consumes the approval |
| `rounds/rN-implementer/` | prompt, system-append, argv, guard-policy, `events.jsonl`, `audit.jsonl`, `stderr.txt`, `outcome.json`, final message |
| `verification/` | AIDO's verification records |
| `review/attempt-N/`, `review/review.json` | Review attempts and the parsed review |
| `05-session-result.json`, `05-changes.diff` | Result and complete diff |
| `06-acceptance-decision.json`, `07-apply-result.json` | Final decision and apply result |
| `pi-sessions/` | Pi's own session transcripts |

All AIDO records are write-once (`O_EXCL`). The stage is derived from these
files every time. The key and base URL are scrubbed from events as they are
written, and from Pi-written files at the end; tests prove neither persists.

## 5. Reviewer strategy

- The pilot reviewer is **gpt-oss-20b**, a different model from the M3
  implementer.
- The observed failure (`review_output_budget_exhausted` after ~290 s) is
  addressed with practical controls, not a universal cap:
  - **streaming** through Pi, which also sidesteps the serving path's ~300 s
    response-start cutoff that stalled earlier non-streaming Qwen reviews;
  - an **explicit reasoning level**: `thinking: low` is sent as
    `reasoning_effort: low`, verified on the wire in the smoke;
  - **focused instructions**: a findings cap, "do not restate the diff",
    targeted reads only;
  - a **per-model `max_completion_tokens`** mirroring the PO's working Pi
    entry. Pi requires one; this is model metadata, not a product-wide cap.
- **Idle and deadline supervision** separates a stall from slow but productive
  work, because thinking, text and tool deltas all count as progress.
- **Open:** the PO's own Pi entry sets `supportsReasoningEffort: false` for
  gpt-oss-20b. The pilot config sets it true, to test the control. If AMAX
  rejects the field, the review ends as a visible `provider_error`, with no
  silent fallback.
- **Qwen3.8 and MiniMax M3 as reviewers.** They can be evaluated with no code
  change: set `reviewer.model`. The proposed evaluation is in §10. No reviewer
  qualification is claimed.

## 6. Source changes (uncommitted)

New:
- `src/ai_dev_orchestrator/agent/__init__.py`
- `src/ai_dev_orchestrator/agent/config.py`
- `src/ai_dev_orchestrator/agent/workspace.py`
- `src/ai_dev_orchestrator/agent/pi_harness.py`
- `src/ai_dev_orchestrator/agent/pi_guard.js`
- `src/ai_dev_orchestrator/agent/prompts.py`
- `src/ai_dev_orchestrator/agent/run_dir.py`
- `src/ai_dev_orchestrator/agent/session.py`
- `src/ai_dev_orchestrator/agent/commands.py`
- `tests/agent_fake_pi.py`
- `tests/test_p1_agent_session.py`
- `tests/test_p1_agent_pi_guard.py`
- `experiments/p1_agent_offline_smoke/run_smoke.py`
- `experiments/p1_agent_pilot/build_pilot.py`
- `docs/P1_AGENT_1_HANDOFF.md`

Modified:
- `src/ai_dev_orchestrator/cli.py`: +5 lines registering the agent commands.
- `pyproject.toml`: package-data for `pi_guard.js`.
- `docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md`: §16 and §17 appended.
- Four tests that pin the exact CLI command list gain the five `agent-*` names,
  each with a P1-AGENT-1 comment:
  - `test_approved_plan_handoff_models.py`
  - `test_diff_proposal_artifact_models.py`
  - `test_file_editing_approved_diff_models.py`
  - `test_patch_proposal_artifact_models.py`

No existing command, gate, parser, packet or config field changed. The project
config (`ProjectConfig`) is untouched: the agent session has its own config
file.

## 7. Test results

### 7.1 New offline tests

- `tests/test_p1_agent_session.py`: **21 passed**.
  - Synthetic Git repositories.
  - A scripted fake Pi, launched through the real production launch,
    environment, stdin and supervision path.
  - No model, no socket.
  - Covers:
    - config refusals: same model, plaintext without acknowledgement, glob,
      unknown key, relative executable;
    - start binding and dirty-repo refusal;
    - approval endpoint check, cancel and write-once;
    - the happy path through acceptance, with the repo untouched until accept,
      nothing staged or committed, and post-apply verification;
    - isolation of the harness launch: no key in `models.json`, no extra
      `AIDO_*`, retry/cache warming off, untrusted project files, temporary
      agent dir removed;
    - a correction round fed AIDO-observed output, continuing the session;
    - the correction bound;
    - scope violation;
    - a terminal stall with no correction or review;
    - provider error, and a guard not proven loaded;
    - one compact reviewer retry without tools;
    - a reviewer stall followed by `accept-without-review`;
    - reject;
    - apply refused after the repository moved;
    - single-use approval, and HEAD binding;
    - key and base URL never persisted;
    - tool-budget termination.
- `tests/test_p1_agent_pi_guard.py`: **5 passed**, under real Node v24.
  - Path decisions, including `..`, absolute paths, `~`, `@`, case variants,
    backslashes and non-editable targets.
  - Unknown tools.
  - The reviewer cannot write or run commands.
  - Budgets terminate.
  - Commands get the fixed argv, no `AIDO_*` in the child environment, the
    output cap and the timeout.
- The CLI-surface pin files plus `test_supervised_implementer.py`: 1048 passed
  after the updates. Two help-text words ("uncommitted", "supervised") tripped
  older wording guards and were reworded.

### 7.2 Full suite

`tests/` full run on the dev venv (2026-11-30): **6237 passed, 0 failed, 1 warning (pre-existing), 6650 s**. Log: `AIDO-p1agent1ull-suite.log` + junit XML.

The run started before one later edit (pinning `rg.exe`/`fd.exe` digests in the harness identity). The two agent test files were re-run after that edit: **26 passed** (`agent-tests.log`).

### 7.3 Offline real-harness smoke

Script: `experiments/p1_agent_offline_smoke/run_smoke.py`.
- It runs the whole `start → approve → run → accept` flow with the **real** Pi
  1.7.0 and the **real** guard.
- A scripted OpenAI-compatible SSE server on 127.0.0.1 stands in for the model.
  A dummy key is used.

Final run `C:\Users\LEVIN-Z\AIDO-p1agent1\offline-smoke-3`: **16/16 checks**.
- The guard loaded in both roles.
- The agent's write to the frozen test file was blocked.
- The agent ran the tests through `aido_run_command`.
- AIDO's verification failed in round 1; a correction round continued the Pi
  session; verification passed in round 2.
- The reviewer's write was refused (the tool was not even declared). The review
  was valid (`approve`).
- Accept applied exactly 2 files; post-apply verification passed; nothing was
  committed or staged.
- The dummy key never persisted.
- On the wire:
  - the implementer got tools `read,ls,edit,write,aido_run_command` and no
    `store`;
  - the reviewer got tools `read,ls` and `reasoning_effort: low`;
  - each request carried `max_completion_tokens` = the configured per-model
    value.

**Disclosed earlier attempts** (kept in place):
- `offline-smoke-1`: **my fixture's** test command used `python -I`, so `calc`
  was not importable. AIDO correctly failed verification three times, stopped
  at the 2-round correction bound, ended `failed`, and skipped review.
- `offline-smoke-2`: all functional checks passed. One check was mis-specified
  (it expected a guard audit for a reviewer `write` that Pi refuses before the
  guard), and usage displayed as "0" instead of "unknown". Both were fixed.


## 8. Pilot: preparation (as staged before the live runs)

Area: `C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\`.
- Built by `experiments/p1_agent_pilot/build_pilot.py`.
- The fixture report is `fixture-report.json`, with SHA-256 freeze values.

**Task** (`task.md`): add coupon support to the `shop` package.
- A `Coupon` type with validation.
- The discount is applied before tax, with a minimum subtotal, half-up rounding
  and a cap at the subtotal.
- A `Discount (CODE)` receipt line.
- The agent needs context from `money.py`, `cart.py`, `catalog.py` and the tests,
  and coordinated edits to **two existing files**: `shop/pricing.py` and
  `shop/receipt.py`.
- The frozen suite is 17 unittest tests, run by the base Python 3.14 with no
  third-party dependency.

**Freeze proof** (all 6 checks pass):
- On the baseline, the 5 existing tests pass and exactly the 11 new-behavior
  tests fail.
- A reference solution passes 17/17.
- An independently structured fair alternative passes 17/17.
- **All 9 mutants fail**:
  - discount after tax;
  - min-subtotal ignored;
  - min-subtotal strict;
  - percent truncated;
  - no cap;
  - no validation;
  - discount line always shown;
  - positive discount line;
  - coupon ignored.

No deliberate bug was planted in what the agent sees. Whether a correction round
happens depends only on whether the model's first attempt actually fails.

**Session plan created offline:** run
`C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\20261130T203134Z-44834498`, stage
`awaiting_session_approval`. Its rendered plan is `session-plan-rendered.txt`.
- Implementer: `minimax-m3`, 2400 s wall clock / 600 s idle per round, up to 2
  correction rounds.
- Reviewer: `gpt-oss-20b`, `thinking: low`, read-only tools, 900 s / 300 s.
- Endpoint: the AMAX LiteLLM route (plaintext http).

**PO approvals needed before the live pilot:**
1. **DEC-AGENT-1** (policy §17): accept the proposed amendment AG-1..AG-6.
2. **Pilot task and scope:** the coupon task, the two editable files, and the one
   `tests` command profile (base Python, `unittest`).
3. **Source transmission:** the disposable repository's 12 tracked files to
   `minimax-m3` and `gpt-oss-20b` at the AMAX endpoint, over **plaintext HTTP**.
4. **Reviewer reasoning control:** `reasoning_effort: low` for gpt-oss-20b
   (your own Pi entry disables it).

**Then the PO runs** these commands, from the dev venv: the P1 code is not
installed in the official runtime because it is uncommitted.

```powershell
C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe agent-approve --run-dir "C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\20261130T203134Z-44834498"
C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe agent-run --run-dir "C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\20261130T203134Z-44834498" --transmit-approved-source --real-agent
C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe agent-accept --run-dir "C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\20261130T203134Z-44834498"
```

`agent-run` must start within 60 minutes of `agent-approve`. If it does not,
`agent-start` makes a fresh plan.

## 8A. Live pilot results (2026-12-01/02)

All three sessions ran from the dev venv against the disposable pilot repository
(HEAD `6b453ad5…`) under the approved plan, each with its own `agent-start` and
its own PO-typed `agent-approve` (`approve`, `transmit`, `plaintext`). Run
directories are under `C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\`; console
logs are `pilot\agent-run*.console.txt`; the per-run configs are
`agent-pilot.run1.yaml`, `agent-pilot.run2.yaml` and `agent-pilot.yaml` (run 3).

| Run | Reviewer config | Implementer (minimax-m3) | AIDO verification | Review (gpt-oss-20b) | PO decision |
|---|---|---|---|---|---|
| 1 `20261130T203134Z-44834498` | read-only tools, `reasoning_effort: low` | completed, 17 turns, 17 tool calls (0 blocked), 2 command runs, 71 s, 13 117 output tokens | PASSED 17/17, round 1 | **unavailable**: `provider_error` in 0.9 s, HTTP 400 `UnsupportedParamsError` (`reasoning_effort` not accepted for gpt-oss-20b by the LiteLLM route); terminal, no retry, no fallback | `accept-without-review`; post-apply verification PASSED. Later undone by the operator on PO instruction (`git restore shop`; diff saved as `run1-applied-before-restore.diff`) so run 3 could start clean |
| 2 `20261201T231125Z-beb47107` | read-only tools, no `reasoning_effort` | completed, 11 turns, 19 tool calls (0 blocked), 2 command runs, 56 s | PASSED 17/17, round 1 | **unavailable**: `turn_budget_exhausted` (12 turns) after 5.8 s. 8 of 12 tool calls were malformed or non-existent tool names (`find<\|channel\|>commentary`, `ls<\|channel\|>commentary`, `search`) | `reject` |
| 3 `20261202T024114Z-b8e3adf3` | **`tools: none`**, no `reasoning_effort` | completed, 10 turns, 17 tool calls (0 blocked), 2 command runs, 43 s, 7 901 output tokens | PASSED 17/17, round 1 | **valid**, attempt 1, 1 turn, 6.9 s: `changes_requested`, 4 findings (1 major) | **`accept`**; post-apply verification in the real repository PASSED 17/17; ` M shop/pricing.py`, ` M shop/receipt.py`, nothing staged or committed |

**Implementer behaviour (all three runs).** Each time M3 listed the tree, read
`pricing.py`, `receipt.py`, `money.py`, `cart.py`, `catalog.py` and both test
files, ran the `tests` profile (failing as expected), wrote both editable files,
re-ran the tests (passing) and stopped. No guard block, no scope violation, no
correction round was needed. The three solutions differ in structure; all pass
the frozen suite. No correction round has therefore been exercised live yet (it
was exercised offline and in the real-Pi smoke).

**Run 3 review, assessed by the lead engineer against the diff:**
1. *major/scope — `OrderTotals` now requires `discount`.* Substantive: code that
   constructs `OrderTotals` positionally would break. Within the task's wording
   ("gains a `discount` field"); a default would need the field moved last.
2. *minor — unused `Optional` import in receipt.py.* **False**: it is used in the
   new signature.
3. *minor — double rounding.* True but harmless (both operands are already cents).
4. *minor — non-Decimal inputs not coerced.* Plausible hardening, out of task.

**Findings from the live pilot.**
- **F-1 AMAX/LiteLLM rejects `reasoning_effort` for gpt-oss-20b** (HTTP 400). The
  operator's own Pi entry already disables it. AIDO surfaced it as a terminal
  `provider_error` with the provider's message; nothing fell back.
- **F-2 gpt-oss-20b tool calling is unreliable on this route.** Tool names arrive
  with harmony channel markers appended. A tool-free reviewer (`tools: none`)
  produced a valid review in one turn. Until the serving path is fixed, use
  `tools: none` for gpt-oss-20b.
- **F-3 No review-only re-run.** Each reviewer configuration change required a
  whole new session (new plan, new approval, implementer re-run). A small
  `agent-review` that re-reviews a verified run's recorded diff under a new,
  separately approved reviewer config would remove that.
- **F-4 Concurrent runs on one repository are not serialized.** Run 2's
  `agent-run` started in the same second the PO accepted run 1. Run 2's copy is
  byte-identical to the planned baseline (its manifest hashes match the plan),
  and any later acceptance of run 2 would have been refused by the pre-image
  check, so nothing was corrupted; but there is no lock across runs. Worth a
  per-workspace lock or an "another run is awaiting acceptance" refusal.
- **F-5 Plan display.** With `supports_reasoning_effort: false` the plan still
  shows "thinking medium" although nothing is sent; the display should say so.

## 9. Remaining functional limitations

- **Existing files only.** No file creation, deletion or rename, and no binary
  files. Editable paths are an exact list; there are no globs.
- **One backend.** Only the `litellm` provider is supported (one
  OpenAI-compatible endpoint for both roles). There is no direct vLLM path for
  the agent yet.
- **Commands are fixed profiles.** The model cannot pass arguments; for example,
  it cannot run a single test. That is enough for test-suite-driven work, and
  per-profile argument patterns are the next extension.
- **Tracked files only.** The session copy holds tracked files. Untracked
  ignored inputs (local venvs, data files) are absent, and repositories needing
  them may fail verification.
- **Budgets are per round.** The total bound is (rounds + 1) × per-round budget.
  Killing Pi does not stop a command child the guard started (documented, as
  with 5F2D).
- **Not a sandbox.** The guard is an in-harness policy layer. AIDO's scope check
  and verification are the authority. Pi, its tools and the commands run as the
  operator's account.
- **Runs from the dev venv.** Installing into the official runtime needs a
  commit (the installer `git archive`s HEAD).
- **Live evidence is one task.** M3 through Pi was reliable in 3/3 runs on one
  small task; no live correction round occurred. gpt-oss-20b reviews only
  without tools and without `reasoning_effort` on this route (§8A F-1, F-2).

## 10. Shortest next step toward everyday development use

1. ~~Live pilot.~~ **Done** (§8A): run 3 completed the whole slice. Fix F-3
   (review-only re-run), F-4 (per-workspace run lock) and F-5 (plan display),
   and default gpt-oss-20b to `tools: none` (F-2).
2. Reviewer evaluation, if the PO wants it. Run the same frozen pilot diff
   through `qwen3.8-27b`, `gpt-oss-20b` and, only for a non-M3 implementation,
   `minimax-m3`, by changing `reviewer.model`. Compare validity, verdict and
   findings against the known mutants. Streaming should also resolve Qwen's
   ~300 s response-start cutoff.
3. After the pilot is accepted:
   - commit P1 (PO-authorized);
   - install it as a side-by-side candidate, then promote it;
   - add new-file creation and per-profile test arguments;
   - point it at a real but non-production repository of the PO's choosing.
