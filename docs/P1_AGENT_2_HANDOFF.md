# P1-AGENT-2 — Reliable Dual-Model Coding Agent and Independent Review Lifecycle

**Handoff for one independent ChatGPT review. Date 2026-12-02. Lead Engineer: Claude Code.**

Status: **offline implementation complete and tested. The PO approved DEC-AGENT-2 and
live A and B on 2026-12-02 ("Approve all three"). Both live exercises have run:
A passed, and B passed and was accepted by the PO** (§10). No commit, no push,
no runtime promotion. CLAUDE.md is not edited.

The work sits **uncommitted on top of the uncommitted, accepted P1-AGENT-1
change set** (base commit `55c4d63`). P1-AGENT-1's evidence (its review ZIP,
sha `39fe6fc2…74332`, and every pilot run record) is unmodified.

---

## 1. Results at a glance

| Item | Result |
|---|---|
| F-3 reviewer-only lifecycle | Implemented: `agent-review-start`, `agent-review-approve`, `agent-review-run`, status via `agent-status --review-dir` |
| R-1 lifecycle integrity | Implemented: task/config SHA bound and rechecked at approval, run and acceptance; diff re-derived from bytes; post-prompt revalidation |
| R-2 one candidate | Implemented: verification in a fresh copy (baseline + post-images), candidate re-checked after verification **and** after review; candidate snapshot written once |
| R-3 accurate stages | Implemented: `accepted_applied_verified` / `_verification_failed` / `_unverified`, `apply_refused`, `apply_partial`, `apply_interrupted`; exit codes distinguish them; no rollback |
| F-4 workspace lock | Implemented: OS byte-range lock per repository and per run, released by the OS when the holder dies |
| F-5 thinking truthfulness | Implemented: plan shows configured level → what Pi 1.7.0 actually sends; `UNVERIFIED` for other Pi versions |
| F-1/F-2 GPT-OSS | Unchanged: no `reasoning_effort`, `tools: none` (re-checked on the wire) |
| Qwen compat | `thinking_format: qwen-chat-template` preserved from the PO's Pi entry |
| DEC-AGENT-1 amendment | **DEC-AGENT-2 APPROVED by the PO 2026-12-02** (policy §18, AG-7..AG-10) |
| Targeted tests | 55 passed in 126 s (`test_p1_agent2.py` 29 new + `test_p1_agent_session.py` + `test_p1_agent_pi_guard.py`) |
| Full suite | **6266 passed, 0 failed**, 1 pre-existing warning, 7364 s (2:02:44) |
| Offline real-Pi smoke | 23/23 checks (real Pi 1.7.0, scripted local SSE server) |
| Live A (Qwen reviews Run 3) | **PASS**: re-verified 17/17; valid review on attempt 1 in 48.5 s; `approve`, 2 accurate nits; found the OrderTotals compatibility break **independently**, but only as a residual risk; Run 3's 60 records unchanged |
| Live B (new task, Qwen → M3) | **PASS, accepted**: Qwen done in 67 s; verification 19/19 on round 1 (0 correction rounds); M3 `approve` on attempt 1 in 42 s; PO typed `accept` → `accepted_applied_verified` (post-apply tests passed, uncommitted) |

---

## 2. F-3 — reviewer-only workflow

Commands (all under `ai-dev-orchestrator`):

```text
agent-review-start   --run-dir <run> --review-config <review.yaml>   (offline; writes a plan)
agent-review-approve --review-dir <run>/reviews/<id>                  (interactive: approve, transmit, plaintext)
agent-review-run     --review-dir <...> --transmit-approved-source --real-agent
agent-status         --review-dir <...>
```

- **Review config** `aido-agent-review-config.v1`: `reviewer` is required;
  `harness` and `provider` are optional and inherited from the run's frozen
  config (the plan says which were inherited). The effective config is
  re-validated as a whole, so the reviewer must still differ from the run's
  implementer (AG-10). It may equal an earlier reviewer (a second opinion).
- **What a review is bound to** (`01-review-plan.json`, SHA-256 each): task,
  run plan, run config, run result, baseline manifest, every pre-image and
  post-image, the complete diff, the run's verification record and its output.
  The candidate is reloaded and re-derived from bytes at start, approve and run
  (`agent/candidate.py`); any difference refuses (`candidate_changed`,
  `baseline_changed`, `diff_changed`, `diff_inconsistent`, `task_changed`,
  `config_changed`, `candidate_not_verified`).
- **No inherited verification** (AG-8). Before anything is sent, the run's own
  verification argv runs in a fresh copy built from the run's baseline plus the
  candidate post-images (`<review>/verify/review`), and the copy is checked
  afterwards. A failed or mutated re-verification sends nothing
  (`verification_failed` / `verification_mutated_candidate`).
- **Independence.** The reviewer receives the task, the diff and AIDO's fresh
  verification output. **Prior reviews are never sent** (the plan records
  `prior_reviews_sent_to_reviewer: false`; tested).
- **History is never rewritten** (AG-9). A review session writes only under
  `<run>/reviews/<id>/` (`00-review-config.yaml` … `04-review-result.json`,
  all write-once). The run's result, original review, decision and apply
  records are not touched (tested; and for Live A the Run 3 records were
  hash-snapshotted before staging and re-checked after `agent-review-start`).
- **Advisory on decided runs.** For a run already accepted/rejected, the plan
  says so and the result is evidence only. For a run awaiting acceptance, valid
  review-only results are shown at `agent-accept` and bound into the
  acceptance subject digest.
- **Reused, unchanged:** the Pi harness and guard (`pi_guard.js` byte-identical
  to P1-AGENT-1), the strict `ModelReviewResult` parser, at most 2 attempts,
  a stall is terminal, the 60-minute approval TTL, single use by exclusive
  create, endpoint authority checked at approval and at run.
- **Legacy runs.** A P1-AGENT-1 (result v1) run is reviewable: its post-images
  come from the session copy, the re-derived diff must equal the recorded
  diff byte-exactly, and the plan prints a note that the original
  verification predates the R-2 check. Run 3 validates this way (diff sha
  `5b801ada…`, stage `accepted_applied_verified`).

## 3. R-1 — lifecycle integrity

- `agent-start` records `task_sha256` and `agent_config_sha256` in plan v2.
- `agent-approve` re-reads plan, task and config **after** the interactive
  prompts and refuses (`subject_changed_during_prompt`) if any changed; the
  approval record (v2) binds plan, task and config SHA-256.
- `agent-run` rechecks the approval's task and config digests.
- `agent-accept` loads the candidate from bytes, re-derives the diff, checks
  every binding, displays a **Decision subject SHA-256** that covers the
  candidate, the diff, the verification and the bound reviews, and reloads
  after the prompt; any change → `subject_changed_during_prompt` (inner
  category reported), nothing recorded. Decision v2 stores the subject and its
  digest.
- Tests: modified task (before approval, during the approval prompt),
  changed diff, stale candidate data, changed review evidence, change during
  the acceptance prompt, decision binds the exact displayed subject.

## 4. R-2 — the verified, reviewed and accepted candidate is one candidate

- AIDO verification (each round, the review-only re-verification and
  post-apply) runs in `verify/<label>`, a **fresh** copy = baseline + post-images
  (`materialize_candidate`, which also refuses a baseline that no longer
  matches its manifest).
- After verification, `check_copy` compares every tracked file and lists new
  untracked files. **Ignored test caches** (`__pycache__/`, `.pytest_cache/`,
  `*.pyc`) are listed but do not fail the check. Any tracked change or other new
  file makes the verification non-evidence (`verification_mutated_candidate`);
  the round's verification is recorded with `passed = command_passed AND consistent`.
- The reviewer runs with its cwd in the verified copy, and the copy is checked
  again afterwards; a valid review over a copy that changed becomes
  `invalidated` (status `candidate_unstable`).
- When a round verifies, the candidate post-images are snapshotted once to
  `candidate/` and acceptance reads from there, not from the agent's session copy.
- No sandbox framework was added. This is a **detection** guarantee for the
  copy only: it does not observe anything a process does outside the copy.

## 5. R-3 — accurate outcomes after accept

| Derived stage | Meaning | `agent-accept` exit |
|---|---|---|
| `accepted_applied_verified` | written; post-apply verification passed and repository is consistent | 0 |
| `accepted_applied_verification_failed` | written; post-apply verification ran and failed (or repo inconsistent) | 2 |
| `accepted_applied_unverified` | written; post-apply verification could not run | 2 |
| `apply_refused` | refused before any write (repository not in the bound state) | 1 |
| `apply_partial` | a write failed after at least one file was written | 2 |
| `apply_interrupted` | decision recorded, apply record missing (process died) | — (derived) |

No rollback in any case: the human sees exactly which files were written.
The post-apply consistency check compares the written bytes and the
`git status` rows (allowing unrelated `??` rows).

## 6. F-4 — workspace concurrency lock

- `agent/locks.py`: one lock file per key under `%LOCALAPPDATA%\AIDO\agent-locks`
  (key = SHA-256 of the normalized real path), locked with
  `msvcrt.locking(LK_NBLCK)` (POSIX `fcntl` fallback). The OS releases it when
  the holding process exits or is killed, so there is no stale-lock cleanup.
- A busy lock refuses at once with `operation_in_progress` and shows the
  holder (operation, pid, start time, run) from a sidecar file.
- Held by: `agent-start` (repository), `agent-run` (run; repository around the
  observe → copy → re-observe window), `agent-accept` (run and repository),
  `agent-review-start` / `agent-review-run` (run). Order is always run → repository.
- Tests: two competing operations on one repository; a holder subprocess killed
  mid-hold releases the lock.
- **Scope:** it serializes AIDO agent commands only. It does not stop a human,
  an editor, the task coordinator (`task-*`), or another account from touching
  the repository; the existing clean-tree/HEAD re-observation still catches
  those at the boundaries.

## 7. Tests and smoke

### 7.1 New offline tests — `tests/test_p1_agent2.py` (29)

R-1 ×8, R-2 ×3, R-3 ×3, F-4 ×2, F-5 ×3, F-3 ×10. All use synthetic repos under
`tmp_path`, the fake Pi (`tests/agent_fake_pi.py`), no socket and no key.
`tests/test_p1_agent_session.py` was updated for the intended changes (stage
name `accepted_applied_verified`; reviewer cwd is the verified copy) and an
autouse fixture redirects the lock root. The four pinned CLI-list tests gained
the three `agent-review-*` commands.

### 7.2 Full suite

`tests/` full run on the dev venv (2026-12-02, after every source change in
this package): **6266 passed, 0 failed, 0 errors, 0 skipped, 1 warning**
(pre-existing Pydantic serializer warning in `test_supervised_implementer.py`),
7364 s. Log `tests/full-suite.log`, JUnit `tests/full-suite.junit.xml`. P1-AGENT-1
had 6237; the +29 are `test_p1_agent2.py`. The handoff doc and the package
README were edited afterwards; no source or test file was.

### 7.3 Offline real-Pi smoke — `experiments/p1_agent2_offline_smoke/run_smoke.py`

Real Pi 1.7.0 + guard against a scripted local SSE server. Qwen implementer
(one correction round), M3 reviewer, then a review-only second opinion by
GPT-OSS (`tools: none`), then acceptance. **23/23 checks**, including:
Qwen wire carries `chat_template_kwargs {enable_thinking: true, preserve_thinking: true}`
and no `reasoning_effort`; M3 and GPT-OSS carry no reasoning parameter;
GPT-OSS carries no tools; `max_completion_tokens` equals each model's
`max_output_tokens`; all requests stream; the review-only session issued
exactly one model request and no implementer request; acceptance bound both
reviews; nothing committed; dummy key not persisted.

## 8. Model compatibility (Section 6)

Inspected (non-secret fields only) the PO's working Pi `models.json`, provider
`amax` (`openai-completions`):

| Model | PO entry `compat` | AIDO role config | What Pi 1.7.0 sends (verified offline) |
|---|---|---|---|
| `qwen3.8-27b` | `thinkingFormat: qwen-chat-template`, `supportsReasoningEffort: true` | `thinking_format: qwen-chat-template`, `supports_reasoning_effort: true`, ctx 1000000, max 65536 | `chat_template_kwargs {enable_thinking, preserve_thinking: true}`; **no `reasoning_effort`** — the level is not transmitted (on/off only) |
| `minimax-m3` | `supportsReasoningEffort: false`, `supportsStore: false` | same, ctx 1048576, max 65536 | no reasoning parameter; served model's default applies |
| `gpt-oss-20b` | `supportsReasoningEffort: false` | same, `tools: none` | no reasoning parameter, no tools |

- No universal reasoning parameter: `thinking_format` is per role, matched
  exactly (`openai` | `qwen-chat-template`); anything else fails closed.
- ROLE / HARNESS / BACKEND / MODEL stay separate; no substitution or fallback.
- `reasoning_wire()` derives the wire behaviour only for Pi versions in
  `REASONING_DERIVATION_PI_VERSIONS = ("1.7.0",)`; any other version prints
  `UNVERIFIED` rather than a claim.
- Progress: `agent-run` / `agent-review-run` print a heartbeat to stderr every
  60 s (elapsed, turns, tool calls, last event). Bounds unchanged; no universal
  token cap (each model's own `max_output_tokens` is what Pi sends).
- **Disclosed deviation D-1 (`store`).** For the `amax` base URL Pi
  auto-detects `supportsStore = true`, so the PO's interactive Pi sends
  `store: false` for Qwen and GPT-OSS. AIDO configs set
  `supports_store: false`, so AIDO's requests **omit** `store` (as they did for
  every P1-AGENT-1 live request). Not observed to matter; mirroring it exactly
  needs `supports_store: true` in the two live configs and re-staging both plans.
- **Not observed:** whether the backend honours `chat_template_kwargs`. AIDO
  records what it requested, never what the server did with it.

## 9. Amendment — DEC-AGENT-2 (policy §18, APPROVED 2026-12-02)

Only F-3 needs one: it adds model-calling commands outside the approved
session. R-1, R-2, R-3, F-4, F-5 and the Qwen format tighten DEC-AGENT-1
behaviour and need no contract change.

- **AG-7** three review commands, bound plan, fresh interactive approval
  (approve / transmit / plaintext), 60-min TTL, single use, endpoint authority.
- **AG-8** fresh re-verification before anything is sent; a changed candidate
  never inherits verification or review.
- **AG-9** write only under `reviews/<id>/`; never modify run records; advisory
  on decided runs.
- **AG-10** reviewer ≠ implementer; prior reviews never sent; parser, 2
  attempts, terminal stall unchanged.

**The PO approved it in writing in this session on 2026-12-02 ("Approve all
three"), together with live A and live B.** The approval record is in policy §18.

## 10. Live acceptance — run 2026-12-02

The PO typed every approval (approve / transmit / plaintext) and B's `accept`
at the terminal; Claude Code launched the commands and never typed an answer.
Full assessments: `C:\Users\LEVIN-Z\AIDO-p1agent2\live-a\assessment.md` and
`C:\Users\LEVIN-Z\AIDO-p1agent2\pilot-b\assessment.md` (both in the package
under `live/`).

### 10.1 Live A result — Qwen3.8 reviewer-only on Run 3

| Check | Result |
|---|---|
| Re-verification before sending | PASSED, 17 tests, in fresh copy `verify/review` |
| Completion / parser | `completed`, `last_stop_reason: stop`, not killed; valid `ModelReviewResult` on attempt 1 of 2 |
| Effort | 48.5 s; 5 turns; 6 `read` + 2 `ls`; 0 blocked; 0 commands; input 34,024 / output 4,644 tokens |
| Independence | prompt held no GPT-OSS review and no compatibility hint (grep-checked) |
| History | all 60 Run 3 records byte-identical to `run3-before.sha256`; wrote only under `reviews/<id>/` |
| Verdict | `approve`, 2 nits, 2 residual risks |

Accuracy: both nits accurate (`receipt.py:28` redundant `coupon is not None`;
`pricing.py:31` no type checks). Residual risk R1 is **the known OrderTotals
positional-constructor break, found without a hint**; R2 (whitespace codes kept
verbatim) is accurate. No false positives. **Weakness:** Qwen called the break
"the intended spec-driven change" and approved. That is partly wrong: the spec
requires a `discount` field, not its position — a trailing defaulted field would
have kept compatibility. GPT-OSS rated the same issue `major` /
`changes_requested`. (Two other original GPT-OSS points were themselves
inaccurate.)

### 10.2 Live B result — Qwen3.8 implements, MiniMax-M3 reviews

| Check | Result |
|---|---|
| Implementer | `completed`, `stop`, not killed; 66.6 s; 9 turns; 10 `read`, 3 `ls`, 3 `edit`, 1 test command; 0 blocked; input 59,365 / output 5,060 tokens |
| AIDO verification r1 | fresh copy: **PASSED**, 19 tests; 0 of 2 correction rounds used |
| Changed files | exactly `errors.py` +13, `report.py` +7 −4, `store.py` +53 −3 |
| Reviewer | `completed`, `stop`; valid on attempt 1; 42.3 s; 5 turns; 8 `read`, 1 `ls`; 0 commands; input 30,622 / output 6,710 tokens |
| Verdict | `approve`, 2 nits, 3 residual risks |
| Acceptance | PO typed `accept` (`06-acceptance-decision.json`, subject `65b2e9e3…`); `07-apply-result.json`: 3 files applied, post-apply tests PASSED in the real repo, `orchestrator_committed: false`; stage `accepted_applied_verified` |
| Repository | HEAD still `b5af2e7`; 3 files modified, uncommitted; bytes equal the candidate snapshot |

Candidate correctness: independently probed beyond the 19 tests (validation,
duplicate/insufficient errors, `available`, `release`, `fulfil`, reserved-aware
`ship`, report columns, `low_stock`) — all 7 spec items correct, no defect found.

M3 accuracy: verdict correct; the 3 residual risks are accurate. Finding 1 is
true but attributes `stock_table` to `store.py` (it is in `report.py`).
**Finding 2 is a false positive**: it describes a repeat reservation of an
unknown SKU, which cannot exist because the first call raises `UnknownSku`
before storing anything. Both are nits; nothing was missed.

### 10.3 Commands used (as staged)

Run from the dev venv: `C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe`,
in a terminal (the approvals are interactive). `AIDO_LITELLM_BASE_URL` /
`AIDO_LITELLM_API_KEY` come from the environment.

#### A. Qwen3.8 reviews P1-AGENT-1 Run 3 (M3 NOT called)

- Review dir: `C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\20261202T024114Z-b8e3adf3\reviews\20261202T185323Z-92f0b6d5`
- Config: `C:\Users\LEVIN-Z\AIDO-p1agent2\live-a\review-qwen.yaml` (read_only
  tools; 1800 s wall, 600 s idle, 20 turns, 40 tool calls, 0 commands).
- Sent to `qwen3.8-27b` over plaintext http (AMAX): the coupon task text, the
  complete diff of `shop/pricing.py` and `shop/receipt.py`, fresh verification
  output; read-only access to the fresh candidate copy. **Not sent:** the GPT-OSS
  review or any hint of the OrderTotals constructor compatibility defect.
- Run 3 record hashes before staging: `live-a\run3-before.sha256` (60 files).

```powershell
& "C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-review-approve --review-dir "C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\20261202T024114Z-b8e3adf3\reviews\20261202T185323Z-92f0b6d5"
```

```powershell
& "C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-review-run --review-dir "C:\Users\LEVIN-Z\AIDO-p1agent1\pilot\runs\20261202T024114Z-b8e3adf3\reviews\20261202T185323Z-92f0b6d5" --transmit-approved-source --real-agent
```

Assessment after the run: completion, parser validity, whether Qwen finds the
constructor defect independently, accuracy of every finding, duration, tools
used, usage reported, termination reason; Run 3 hashes re-checked.

#### B. New multi-file task, Qwen implementer → M3 reviewer

- Fixture: `C:\Users\LEVIN-Z\AIDO-p1agent2\pilot-b` (built by
  `experiments/p1_agent2_pilot/build_pilot.py`): inventory **stock
  reservations**, 3 editable files (`errors.py`, `store.py`, `report.py`),
  19 frozen tests, reference + alternative solutions pass, 11 mutants all
  caught; 7/7 freeze checks. HEAD `b5af2e7e…`. Not the coupon task; no
  deliberate bug.
- Run: `C:\Users\LEVIN-Z\AIDO-p1agent2\pilot-b\runs\20261202T185336Z-40d8f25c`
  (staged at `awaiting_session_approval`; now `accepted_applied_verified`).
  Config `pilot-b\agent-pilot-b.yaml`.
- Sent: the task; Qwen may read any tracked file of the disposable copy and run
  the fixed test argv (≤ 20 times); M3 receives the task, diff, verification
  output and read-only access to the verified copy. Up to 2 correction rounds
  on a genuine verification failure; no restart, no model switch.
- `agent-run` must start within 60 minutes of `agent-approve`.

```powershell
& "C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-approve --run-dir "C:\Users\LEVIN-Z\AIDO-p1agent2\pilot-b\runs\20261202T185336Z-40d8f25c"
```

```powershell
& "C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-run --run-dir "C:\Users\LEVIN-Z\AIDO-p1agent2\pilot-b\runs\20261202T185336Z-40d8f25c" --transmit-approved-source --real-agent
```

```powershell
& "C:\dev\ai_dev_orchestrator\.venv\Scripts\ai-dev-orchestrator.exe" agent-accept --run-dir "C:\Users\LEVIN-Z\AIDO-p1agent2\pilot-b\runs\20261202T185336Z-40d8f25c"
```

Changing `pi_guard.js`, either config, or the task invalidates the staged plan
(it refuses; re-run `agent-start` / `agent-review-start`).

## 11. Limitations

1. Live evidence is one run each (A and B). B's task was passed on the first
   round, so the correction-round path was **not exercised live** in this
   assignment. Reviewer quality is a sample of two: Qwen under-weighted a real
   compatibility break (A), and M3 produced one unreachable nit (B).
2. Re-verification, the guard and Pi are **not a sandbox**; the copy checks
   detect changes inside the copy only.
3. The lock covers AIDO agent commands only (§6).
4. Thinking derivation is verified only for Pi 1.7.0 and only on the request
   side; backend handling is not observed. Qwen's level is on/off only.
5. D-1 `store` omission (§8).
6. A review of a decided run is advisory; it cannot change the decision, and
   there is no command to act on it.
7. AIDO's deadline ends AIDO's wait; it does not cancel backend inference.
8. Redaction/selection is a backstop; the material sent is not claimed secret-free.
9. Same-account processes can forge records (A-19 unchanged).
10. CLAUDE.md is not synced with DEC-AGENT-1/2 (needs separate authorization).
