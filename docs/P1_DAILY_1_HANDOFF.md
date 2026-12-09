# P1-DAILY-1 — Practical daily development workflow: review handoff

Date: 2026-12-03. Baseline: official P1 runtime `64d331351795cb1949622db99468785d41e49153`
(unchanged, not reopened). Status: **implemented in the dev tree, uncommitted;
DEC-AGENT-3 and the pilot APPROVED by the PO on 2026-12-04; the ONE authorized live pilot
RAN (2026-12-04/07) and was ACCEPTED by the PO; hidden acceptance tests 6/6 (§7).
ChatGPT's independent review (2026-12-08) ACCEPTED the core capabilities and raised one
finding, R-DAILY-1 (new-file attribution); its targeted closure is implemented
uncommitted and awaits independent acceptance (§11).**
Nothing was committed, pushed, installed or promoted. CLAUDE.md was not edited. Apart
from the pilot's approved transmission, no model was contacted.

## 1. The workflow

```text
agent-init  (once per project; offline; no key, no base URL in the file)
agent-check (read-only readiness: config, repo clean, scope, commands, Pi, endpoint, key PRESENCE)
agent-do --project <name> --transmit-approved-source --real-agent
   type the task (or --task / --task-file)
   -> plan shown: task, HEAD, editable files, CREATE scope, commands (+ allowed args),
      models, endpoint, budgets, correction budget          [human: approve, transmit, (plaintext)]
   -> implementer (Pi, disposable copy) edits/creates, runs commands; progress is printed
   -> AIDO verification in a fresh copy (fixed argv, never agent args)
   -> independent review
   -> on a valid changes_requested review (on_review: auto): ONE shared correction budget;
      findings are advice; the implementer fixes or declines (response kept);
      AIDO re-verifies; the reviewer re-reviews with the earlier review + response
   -> result: complete diff (NEW FILE /dev/null diffs), final review, earlier reviews,
      implementer responses                                  [human: accept / reject]
   -> accept: exact modify + exclusive create, post-apply verification; nothing staged/committed
```

`agent-do` is the same code as `agent-start` → `agent-approve` → `agent-run` →
`agent-accept`; an interrupted `agent-do` leaves a normal run directory that
`agent-status` / `agent-accept` continue. The advanced YAML and every existing
command remain available; `agent-start` also accepts `--project` and `--task`.

## 2. What changed (all under the opt-in schema `aido-agent-session-config.v2`)

| Area | Behaviour |
|---|---|
| Creation (AG-11) | `create.paths` (`dir/` or exact path), `max_files` 20 (≤ 200), `max_file_bytes` 512 KiB (≤ 4 MiB). Candidate = inside create scope ∧ not tracked ∧ written by the implementer's own write/edit tool (guard audit). Command-generated files are reported (`generated_in_create_scope` / untracked), never applied. Non-UTF-8 / over-limit agent-written files are a scope violation (terminal). Apply: unchanged clean-HEAD + pre-image checks, then exclusive create (`xb`), missing dirs created and recorded; any existing target (even ignored) or unsafe parent refuses with nothing written; a mid-apply OSError records `apply_partial` truthfully (applied list, reason, leftover). No delete/rename/Git add. |
| Editable directories | `editable_paths` may contain `dir/` = every tracked UTF-8 file under it (non-UTF-8 excluded and listed in the plan). |
| Command parameters (AG-12) | `parameters: {kind: pytest_node | python_module, prefixes, max_args ≤ 20, allowed_flags}`. Validated by the guard before launch and again inside the tool; refusals run nothing and are audited with the args; allowed runs audit the exact argv. Verification never takes agent args. |
| Review-driven correction (AG-13) | `correction.on_review: off|auto` (default `off`); `max_rounds` ≤ 3 shared across both triggers. Candidates kept as `candidates/c<N>` (+ `.diff`), reviews as `review`, `review-c<N>`. Fallback to the previous verified+reviewed candidate if a review-triggered round yields no new verified candidate (`correction_fallback`), except `scope_violation` / `candidate_unstable` (session fails). Reviewer failure / `needs_human_review` never starts a round. Acceptance binds `review_history` by digest. |
| Setup / entry (AG-14) | `agent-init`, `agent-projects`, `agent-check`, `agent-do` (`src/ai_dev_orchestrator/agent/projects.py`, `commands.py`). Model presets for minimax-m3, qwen3.8-27b, gpt-oss-20b (reviewer `tools: none`), mirroring the PO's Pi entries; no universal token cap. Endpoint authority typed with an explicit port. |
| Progress | Per-event lines `+Ns`: tool + path/command id/args, `BLOCKED: <reason>`, `command result: exit N (observed)` / TIMED OUT, `turn N: model reply ended (stop reason X, output tokens Y | not reported)`, Pi retry/compaction notices, heartbeat with last tool activity. Never model text; arriving tokens are never called progress. |
| Records | plan `.v3`, result `.v3`, apply `.v3`, guard policy `.v2` (guard accepts v1+v2), guard `aido-pi-guard.v2`. Modify-only `FileChange` JSON is byte-compatible (`kind` omitted for modify). |

## 3. Source diff and files

Modified (15): `src/ai_dev_orchestrator/agent/{candidate,commands,config,pi_harness,prompts,review_session,session,workspace}.py`,
`agent/pi_guard.js`, `tests/agent_fake_pi.py`, the four command-list pins
(`tests/test_{approved_plan_handoff,diff_proposal_artifact,file_editing_approved_diff,patch_proposal_artifact}_models.py`, +4 names each),
`docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md` (§19 appended).
New: `agent/projects.py`, `tests/test_p1_daily.py` (39 tests),
`experiments/p1_daily_offline_smoke/run_smoke.py`, `experiments/p1_daily_pilot/build_pilot.py`,
this file. `git diff --stat`: 15 files, +1593 −238 (plus the new files). The exact
diff is in the review ZIP (`p1-daily-1.diff` + new files).

## 4. Contract amendments and approval status

DEC-AGENT-3 = AG-11 (amends AG-2), AG-12 (AG-3), AG-13 (AG-4), AG-14 (AG-6):
policy §19. **APPROVED by the PO on 2026-12-04** ("Approve both"), recorded in §19's
approval record: (1) DEC-AGENT-3 as written and (2) the pilot transmission (§7). `v1` configs
keep exactly DEC-AGENT-1/2 behaviour; a `v1` file using any new field is refused.

## 5. Regression results (offline)

| Suite | Result |
|---|---|
| `tests/test_p1_daily.py` (new) | 39 passed (71 s) |
| existing agent suites + command pins (`test_p1_agent_session`, `test_p1_agent2`, `test_p1_agent_pi_guard`, 4 pin files) | 1003 passed; the 8 pin failures (expected: 4 new commands) fixed → pins 946 passed |
| full suite `tests/` (6315 collected) | **all passed, 0 failed, 0 errors**, in three overlapping segments: collected tests 1–3361 (first run, cut by my 50-min timeout), 3358–5351 (1994 passed, cut by a 55-min timeout) and 5308–6315 (1008 passed). An unrelated heavy workload (another project's full pytest run plus worker drivers) loaded the machine throughout, so the timeouts were budget, not a hang: `faulthandler_timeout=600` never fired. Logs and JUnit: `AIDO-p1daily\regression\` |

Guard JS: `node --check` OK; guard tests run under real node in the suites above.

## 6. Offline evidence

**Real-Pi smoke** (`experiments/p1_daily_offline_smoke/run_smoke.py`; Pi **1.8.0** +
real guard, scripted 127.0.0.1 model, dummy key): `C:\Users\LEVIN-Z\AIDO-p1daily\smoke-20261203T182628`
— **26/26 checks true** (`checks.json`): project config v2 with no secret; agent-check
OK; plan v3 with create + parameters; out-of-scope `setup.py` blocked; create in a NEW
sub-directory allowed; parameterized `test_one tests/test_stats.py -v` ran; `--rootdir=/`
refused; one review-triggered round (`{"verification": 0, "review": 1}`); cycles
`changes_requested` → `approve`; implementer response (one fixed, one declined)
preserved; re-review received the prior context; c1 + `review` + `review-c2` kept;
final candidate from cycle 2; no fallback; no model substitution; progress lines;
acceptance binds review history; applied 1 modify + 2 creates + `calc/stats` dir;
repo state exactly ` M calc/ops.py`, `?? calc/stats/__init__.py`, `?? tests/test_stats.py`;
nothing committed; dummy key never persisted.
Wire (Pi 1.8.0): M3 sent no reasoning parameter; Qwen sent
`chat_template_kwargs {enable_thinking, preserve_thinking}`; both `max_completion_tokens`
65536 — identical to the plan's 1.7.0-derived description.

**Archived runs (read-only)**: all 8 P1 run directories under `AIDO-p1agent1` /
`AIDO-p1agent2` load identically under the new code and under 64d3313 (same stage,
same candidate load, same outputs), and every file hash is unchanged. The two
P1-AGENT-2-era accepted runs recompute exactly their recorded acceptance subject;
the six older runs carry `acceptance-decision.v1` records, which predate subject binding
(same under 64d3313). Review-only plans on archived runs still bind.

## 7. Pilot (RUN 2026-12-04, ACCEPTED 2026-12-07)

**Live result** (`C:\Users\LEVIN-Z\AIDO-p1daily\pilot\live\LIVE-PILOT-REPORT.md`, run
`20261204T190834Z-e41b3069`, DEV runtime, Pi 1.8.0):
- M3 implemented the task in 1 round, using 13 tools and 1 command. It created 2 files and modified 1.
- AIDO verification passed 14/14.
- Qwen3.8 approved with 2 minor findings: an unused import, and half-even rounding. Its first, tool-using attempt
  was rejected by the strict parser (prose + JSON + a stray `]`); the compact, tool-free attempt 2 was valid.
- 0 correction rounds (no trigger).
- The `agent-do` terminal was lost before the decision. Nothing had been recorded, and the run was resumed with
  `agent-accept`, where the PO typed `accept`.
- Exclusive create + modify applied, and post-apply verification passed.
- **Hidden tests 6/6 passed.**
- Not exercised live: parameterized `test_one` (the agent only ran
  `tests`), review-driven correction, new-directory creation.

Staged setup, as built:

`C:\Users\LEVIN-Z\AIDO-p1daily\pilot` (built by `experiments/p1_daily_pilot/build_pilot.py`):
a disposable synthetic `ledger` package (non-production, no AMAX data), baseline
HEAD `f5cc919c`, stdlib unittest suite. Task: create `ledger/export.py` (CSV with
correct quoting, stable date order) + `tests/test_export.py`, and add
`monthly_totals` to `ledger/report.py`. Scope: editable `ledger/report.py`; create
`ledger/`, `tests/`; `tests` + `test_one` (python_module) profiles; 2 rounds,
`on_review: auto`; M3 implements, Qwen reviews. Hidden acceptance tests (6) live
outside the repository and are never sent; they fail on the baseline as intended.
`PILOT.md` holds the exact PO commands; `plan-preview.txt` is an offline render with a
placeholder endpoint. The PO types the real endpoint into `agent-init`.

## 8. Limitations and residual risks

- Real models are unproven on creation, arguments and review-driven correction until the pilot; the smoke is scripted.
- Pi on this machine is now **1.8.0** (was 1.7.0 at P1-RELEASE). Plans print "UNVERIFIED for Pi 1.8.0" for the reasoning derivation (code-pinned, unchanged); the smoke wire log matches the derivation.
- Created files stay untracked after accept (the human `git add`s them). A created file that `.gitignore` hides is applied but recorded as `created_files_not_listed_as_untracked` with a warning, not as a failure.
- Scope is per project; there is no per-task narrowing (use a separate project or `--agent-config`).
- The re-reviewer sees the earlier review and the implementer's response (untrusted, marked); it can anchor on them. It is the same configured reviewer model.
- A reviewer-triggered round that the implementer leaves unchanged ends as `unchanged_after_review_correction` → the reviewed candidate stands.
- Parameter validation bounds what a test command is launched with; test code is still repository-controlled and unsandboxed.
- `agent-do` keeps both consent flags (AG-6) and needs a terminal.
- `agent-check` reads `AIDO_LITELLM_BASE_URL` to compare it, never prints it; it reads only the key's presence.
- Pre-existing cosmetic (64d3313): the role line prints "thinking thinking ON via ..." for Qwen.
- Runs created from inside the Claude desktop app under `%LOCALAPPDATA%` hit MSIX virtualization (canonical-path refusal); evidence was written under `C:\Users\LEVIN-Z\AIDO-p1daily` instead. A normal terminal is unaffected.

## 9. Usage

```powershell
ai-dev-orchestrator agent-init --name myproj --workspace C:\path\repo --python C:\path\python.exe --test-runner pytest --editable src/pkg/ --create src/pkg/ --create tests/ --endpoint <scheme://host:port/base> [--allow-insecure-http]
ai-dev-orchestrator agent-check --project myproj
ai-dev-orchestrator agent-do --project myproj --transmit-approved-source --real-agent
```

Advanced YAML (`%LOCALAPPDATA%\AIDO\agent-projects\<name>.yaml`, schema `aido-agent-session-config.v2`):
`editable_paths` (files or `dir/`), `create: {paths, max_files, max_file_bytes}`,
`commands.<id>.parameters: {kind, prefixes, max_args, allowed_flags}`,
`correction: {max_rounds, on_review: off|auto}`. Keys and base URLs come only
from `AIDO_LITELLM_API_KEY` / `AIDO_LITELLM_BASE_URL`.

## 10. Decisions requested from the PO

1. ~~Approve DEC-AGENT-3 (policy §19, AG-11..AG-14) as written~~ — approved 2026-12-04.
2. ~~Approve the pilot transmission (§7)~~ — approved 2026-12-04; pilot run and accepted
   (§7). ChatGPT's independent review accepted the core capabilities (2026-12-08).
3. Independent acceptance of the R-DAILY-1 targeted closure (§11).
4. Later, separately: commit/push of this change, then the side-by-side installation and
   official runtime promotion workflow, each with its own approval.

## 11. R-DAILY-1 — new-file attribution (targeted closure, 2026-12-08)

**Finding.** The accepted code's `agent_written_paths()` took an ALLOWED `edit`/`write`
`tool_call` audit record as evidence that the implementer's tool wrote the file. An allowed
operation is not a successful one: an allowed `edit` of `tests/generated.py` that failed,
followed by an approved command that generated that file, was classified as an agent
creation (`created_files: ["tests/generated.py"]`, `generated_in_create_scope: []`, no
violation). Likewise a file the agent wrote and a command then replaced kept its creation
status with the command's bytes.

**Rule now enforced (AG-11 unchanged, not broadened).** A new file inside the create scope
becomes a candidate addition only when its final bytes are exactly what the implementer's
OWN last successful `write`/`edit` left. Everything else in the create scope is reported
(`generated_in_create_scope`; the subset the agent had written but something changed
afterwards is also listed in `changed_after_agent_write`) and never applied.

**How (smallest reliable mechanism, existing harness only).**
- Guard `aido-pi-guard.v3` (`pi_guard.js`): Pi 1.8.0's documented `tool_result` extension
  hook (fired only for calls that executed, carrying the tool's `isError`) is matched by
  `toolCallId` to an allowed `edit`/`write`, and the guard appends one `write_result`
  record: `is_error` and the SHA-256/size of the bytes the target held when the tool
  finished (`null` if absent). A blocked call never reaches `tool_result`; an unmatched
  result is ignored.
- `aido_run_command` is registered with `executionMode: "sequential"`; Pi then executes the
  whole tool batch sequentially, so a command never runs concurrently with an edit/write.
- `agent_written_paths()` (`session.py`) now returns path -> digest of the LAST successful
  `write_result` (in round order); an allowed `tool_call` alone, a failed result, a result
  without a digest, or a non-write tool is never evidence.
- `detect_changes()` (`workspace.py`) qualifies a create-scope file only if its final
  SHA-256 equals that digest; the acceptance display names both kinds of NOT-applied file.
- No new process, filesystem watcher, sandbox or provenance framework; modifications of the
  plan's editable files are unchanged (AG-11 governs additions only).

**Fail-closed consequences.** An audit without `write_result` records (a v2 guard) yields
no agent creations; a plan staged under the v2 guard is already refused at run time with
`harness_changed`. Two parallel writes of one file whose result records race can only make
a file NOT eligible, never eligible.

**Evidence** (`C:\Users\LEVIN-Z\AIDO-p1daily\rdaily1\`; closure package
`Desktop\P1-DAILY-1-RDAILY1-closure.zip`): a before/after reproduction on the accepted v2
source and on the fix; 5 new tests (`test_r_daily_1_*` and the guard `write_result` test);
the four agent test modules 109 passed and the four command-pin modules 946 passed; the
existing real-Pi smoke 26/26 with the v3 guard (real `write_result` records for every
write); a new real-Pi probe (`experiments/p1_daily_offline_smoke/run_rdaily1_probe.py`)
17/17: a failed real `edit` was recorded `is_error: true`, the project's own test command
generated that file and replaced an agent-written one, both were reported and not applied,
and only the genuine modify + create were applied. No model was contacted.
