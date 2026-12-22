# AIDO product delivery plan: from the working tree to the product target

Date: 2026-12-18, last updated 2026-12-21
Target: [AIDO_PRODUCT_TARGET.md](AIDO_PRODUCT_TARGET.md), the PO's prospective product destination.
Baseline: released `2cab225`, plus uncommitted WS-1 Workspace Mode (PO approved WS-A1..A9 on 2026-12-18), plus the work recorded here.
Status: an engineering plan and a record of prospective amendments. **The PO approved WS-A10..A13 as the prospective Workspace Mode contract on 2026-12-18, and the product direction and intended behaviour of WS-A14 and WS-A15 on 2026-12-19,** against the contract text in section 2, provided it conforms to the product target. Before recording that approval, WS-A14's text was checked against the target, and one change was made so that it conforms: the last step's review now covers the complete task diff. **On 2026-12-21 the PO approved the intended direction of WS-A16 to WS-A19, subject to their contract text (section 2) and implementation matching the product target;** section 9 compares them and lists what is unfinished. Nothing here authorizes a live call, source transmission, a commit or a promotion. The released Controlled Mode, the P1 agent session and all historical records are unchanged.

## 1. Where the product stands

"Offline" means: tested with synthetic repositories, the scripted Pi and scripted HTTP endpoints, with no real model. WS-1 and WS-A10 to WS-A15 were also exercised live on 2026-12-19 (section 8).

| Target capability | State in the working tree | Evidence |
|---|---|---|
| Released lifecycle: Pi harness, AIDO verification, bounded correction, review recovery, records, acceptance | Released (`2cab225`) | Live-accepted P1 runs |
| Workspace Mode: folder as authority, dirty tree, untracked files, exclusions, per-file apply binding, no Git writes | WS-1, implemented offline, WS-A1..A9 approved | `tests/test_ws1_workspace_mode.py` |
| One durable project authorization (session or 90 days, revocable; stale on any material change) | WS-1 | same |
| Multiple named endpoints, credential by reference, combined `model@endpoint` catalog, discovery, refresh, errors, stale lists, manual entries | **WS-A10, implemented offline (this change)** | `tests/test_ws_team.py`, evidence run |
| Per-role `model@endpoint` assignment: global default team plus per-workspace override; frozen per run | **WS-A11, implemented offline** | same |
| Multiple reviewers: independent review of the same candidate, deterministic merge with provenance, all-required gate, advisory reviewers, fresh reviews after any correction | **WS-A12, implemented offline** | same |
| Planner clarification: NEEDS CLARIFICATION blocks before implementation, the answer goes back to the planner, which re-plans; a skipped question stays UNRESOLVED | **WS-A13, implemented offline** | `tests/test_ws_team.py`, `tests/test_ws_steps.py` |
| Multi-step execution: ordered steps, each implemented, verified with its own targets, reviewed by every required reviewer and corrected before the next; final integration verification | **WS-A14, implemented offline** | `tests/test_ws_steps.py`, evidence run |
| Review recovery and resume: retry only the failed required reviewers on the same verified candidate; pause; resume an interrupted or paused run at its incomplete stage | **WS-A15, implemented offline** | same |
| Optional Tester role | **WS-A16, implemented offline** (2026-12-19) | `tests/test_ws_tester.py` |
| Child-process confinement | **WS-A17, implemented and live-exercised** (opt-in): Windows Low integrity in a kill-on-close job. Integrity-level write protection of ordinary files, NOT strict folder isolation; reads and network are not restricted | `tests/test_ws_confine.py`, live runs 3 and 3b |
| **Strict folder isolation of executed code** | **UNFINISHED, not implemented.** WS-A17 does not provide it | — |
| Non-Git folders | **WS-A19, implemented offline** (`workspace.vcs: none`) | `tests/test_ws_folders.py` |
| Whole-computer READ access | **WS-A18, implemented offline** (`workspace.access: whole_computer_read`); writes stay in AIDO's copy | `tests/test_ws_whole_computer.py` |
| **Whole-computer WRITE access** | **UNFINISHED, not implemented** | — |
| Live acceptance of A to D | **Done 2026-12-19** on a disposable synthetic project (section 8) | `experiments/ws_live_acceptance/evidence/` |

## 2. Prospective contract amendments (Workspace Mode only)

None of these changes Controlled Mode, the released P1 session or any existing artifact meaning. A single-endpoint, single-reviewer Workspace Mode profile behaves exactly as WS-1: same authorization subject, same review layout, same prompts. The planner note below is the one exception: it applies in Workspace Mode only. These amendments need PO confirmation **before live activation**, not before offline code.

**WS-A10 Named endpoints and model discovery.**
- A profile's `endpoints.<id>` holds a structured endpoint authority plus `api_key_env`, the NAME of the environment variable that holds the key. `provider` stays the endpoint `default`.
- For a named endpoint, AIDO builds the base URL from the authority. No URL string and no key is stored anywhere. A keyless endpoint gets the fixed placeholder `no_api_key`, which is never authentication.
- The machine registry (`%LOCALAPPDATA%\AIDO\endpoints.yaml`) and the catalog (`model-catalog.json`) are kept by `agent-endpoints`.
- Discovery is one `GET <base>/models` per endpoint. It sends that endpoint's own key and no project content. It follows no redirect and uses no environment proxy.
- *Changes:* a network call that is not inference, outside the four gated model commands; a base URL taken from config instead of the environment, for named endpoints only.
- *Stays:* a secret only ever comes from the environment; an advertised model proves nothing about tool support or quality.

**WS-A11 Role team.**
- Each role names an `endpoint`. The identity is the pair (endpoint, model), so a same-named model on two endpoints stays two selections, and nothing ever switches endpoints on error.
- Every Pi process receives only its own role's base URL and key.
- The workspace authorization subject binds every (endpoint, model) destination and the reviewer list, so any team change makes it stale and AIDO asks once, showing every destination. Any plaintext destination needs its own yes.
- The team is frozen into the run's config.
- *Stays:* every reviewer's model must differ from the implementer's model (stricter than the target's pair rule: a same-named model on another endpoint may be the same backend).

**WS-A12 Multiple reviewers.**
- `additional_reviewers` allows up to 3 more reviewers, each `required` (the default) or advisory.
- Every reviewer reviews the same verified candidate copy independently and sequentially, with the released prompt, two-attempt policy and strict parser.
- AIDO merges the results deterministically: findings merge only when they are exactly equivalent, keep the highest severity, and list everyone who raised them.
- The gate passes only when every required reviewer returns a valid `approve`. A missing, stalled or invalid required review is `incomplete`, never approval. A required `changes_requested` drives the released bounded correction with the merged findings as advice.
- After any correction, every reviewer reviews the new bytes.
- *Changes:* reverses, for Workspace Mode only, CLAUDE.md's "no second reviewer, no consensus" and roadmap §19.4's single-reviewer boundary.
- **Amended 2026-12-21 (reply envelope, requested by the PO).** A reviewer's reply that is, as a whole, exactly one Markdown code fence is unwrapped before the strict parser. The first line must be ` ``` ` or ` ```json `, the last line ` ``` `, and no other fence may appear.
  - The text inside goes to the **unchanged** strict parser verbatim. Truncated JSON, a missing or extra field, two objects or a contradictory verdict are still rejected.
  - Prose before or after the fence, a second fence, an unclosed fence or another language tag is **not** unwrapped. AIDO never searches a reply for JSON, because the text it would drop could contradict the verdict.
  - The attempt records `reply_envelope: json_fence`, and `final-message.txt` keeps the raw reply.
  - Workspace Mode only. Controlled Mode sessions and the 5F2E reviewer still reject a fenced reply.
- **Clarified 2026-12-21 (incomplete reviews, R-BETA-1).** An incomplete team review is evidence, never a completed review.
  - Complete means: every required reviewer, as the pair (endpoint, model), has a valid review of this exact candidate, in the run or in a reviewer-only session. An advisory review, another model, or the same model at another endpoint does not count. If one reviewer reviewed the candidate more than once, its most critical verdict counts.
  - While a required review is missing, `accept` is not offered. `review` runs only the missing required reviewers, one approved reviewer-only session each; the implementer does not run again and valid reviews are kept.
  - `accept-incomplete-review` is the labelled human override. It names the missing reviewers and needs a second, separate yes.
  - The decision record holds `review_completeness` (each required reviewer, its status, verdict and source), the count of completed reviews, and `incomplete_review_override` when it was used.
  - The rule applies to every Workspace Mode run, with one reviewer or several. A complete `changes_requested` stays advice, as released. Controlled Mode is unchanged.
- *Stays:* a verdict is advice; the final decision is the human's; there is no fallback or substitute reviewer.

**WS-A13 Planner clarification.**
- In Workspace Mode the planner's `questions` are blocking. AIDO shows NEEDS CLARIFICATION and implements nothing until the human answers, skips or cancels.
- The answer is returned to the planner, which re-plans. There are at most 5 planning rounds in Workspace Mode (3 elsewhere).
- The answer also stays in the task text as an authoritative clarification.
- The planner prompt tells the model not to ask about simple, clear requests.
- **Amended 2026-12-18 (skip rule):** a skipped question never disappears silently. It stays in the plan as UNRESOLVED; `ok` asks again, naming each one, before the plan is approved; the approved scope records it; the task text tells the implementer and the reviewers it is unresolved (state the assumption, do not guess silently). `answer <text>` resolves it later and the planner re-plans.

**WS-A14 Multi-step execution.**
- The planner may add an ordered `steps` list (2 to 8 steps), each with a title, a goal, guidance files and verification targets. Workspace Mode only. Most tasks stay one step, and a one-step task is exactly the released flow. The human sees the steps in the plan, can type `steps off` to run the task as one step, and approves once (`ok`).
- The steps are frozen into the run's config (`task_steps`). Each step's verification is a fixed argv: the project's verify-with command plus the step's targets and the mandatory ones. The task's own verification, with every target, is the integration check.
- Each step runs the released round loop unchanged: the implementer, AIDO verification of the step's candidate in a fresh copy, an independent review by every reviewer, and the bounded correction (the configured budget **per step**). The reviewers get the step's own diff on top of the approved earlier steps and can inspect the whole candidate.
- **A step advances only when every required reviewer approved that step's verified candidate.** A step that ends otherwise (verification failed, changes still requested when the budget is used, no change, scope violation) stops the run, and nothing is offered for acceptance.
- Any change to a candidate gets a new verification and new reviews; earlier ones are history.
- After the last step AIDO verifies the combined candidate once with the task's verification (integration). The human accepts or rejects the combined diff. The apply is unchanged: per-file pins against the original snapshot. There is no automatic re-planning of later steps.
- **The final approval covers the whole task (conformance change, 2026-12-19).** The last step's reviewers receive the COMPLETE task diff: every step combined, against the original snapshot, with the last step's own files named. Their approval is an approval of the cumulative change. The integration verification then runs the task's verification, with every target, on exactly those bytes. The result records `final_review_scope: cumulative_task_diff`.
- *Differs from the earlier proposal:* there is no `depends_on`; the order is the dependency. The cumulative review is the last step's own review, not an extra review round.
- *Stays:* bounded (at most 8 steps, each with the released budget), one plan approval, one final human decision, no Git writes.

**WS-A15 Review recovery and resume.**
- When a required reviewer fails, times out or returns unusable output, the verified candidate and every valid review are kept. In `agent-do` the human may choose to run **only the failed required reviewers** again on the same verified candidate (at most twice per review). AIDO never retries on its own, and it says that a timed-out request may still be running on the model server.
- In a multi-step run an incomplete review that is not retried **pauses** the run: there is no result record, and the stage stays `run_incomplete`. In a single-step run the released final decision still applies (accept without a valid review needs a second yes, or the reviewer-only session).
- Every Workspace Mode run records a write-once checkpoint of each verified candidate and each reviewer's result. `agent-do --run-dir` (or `agent-run`) resumes a paused or interrupted run at its actual stage:
  - approved steps are kept and never repeated;
  - a recorded verified candidate is verified again in a fresh copy, then only its missing reviews run, and a correction continues the same implementer session;
  - without a checkpoint, the step's implementation starts again from the approved state.
- A resume re-checks the workspace authorization (the one that approved the run, or a currently valid one), the harness and guard, and the baseline copy, before it reads any credential.
- *Changes:* an in-run, human-chosen reviewer retry, in Workspace Mode only (the released reviewer-only session stays for Controlled Mode and for decided runs); a started run can resume (Controlled Mode runs still cannot).
- **Corrected 2026-12-21 (reviewer-only destination, R-BETA-2).** A reviewer-only session has one destination: its reviewer's own endpoint and model. The plan, the consent, the plaintext question, the approval record and the request all use it, and only that endpoint's key is read.
  - A plan that shows another destination is refused before approval and before sending (`review_destination_mismatch`). A review started before this correction must be started again.
  - `--project` is refused if that project's reviewer endpoint is no longer the run's (`reviewer_endpoint_differs_from_run`), and a review config may not give a `provider` its reviewer does not use.
  - `agent-approve` on a team run now names every destination the run sends to, and asks for plaintext consent if any of them is http.
- *Stays:* reviews are never merged with or patched from failed attempts; a stall is never retried automatically; a valid review is reused only for the exact same candidate bytes.

**WS-A16 Optional Tester (implemented offline, 2026-12-19).**
- `tester: model@endpoint` (Workspace Mode, pytest projects only; set with `agent-team --tester`). Absent = no Tester and no model call; verification still runs.
- Before each implementation (each step in a multi-step run) the Tester reads the code and may only CREATE new `.py` test files under the verify command's test prefixes. The guard gives it read tools plus `write`, no `edit`, no commands, and every existing file under the test prefixes is protected; AIDO re-checks the whole copy afterwards and stops the run (`tester_scope_violation`) on any other change.
- AIDO runs the Tester's tests on the state before implementation and records the observed result (expected: FAIL). They are added as targets to every later verification of that attempt, to the integration verification and to the post-apply check. The implementer is told about them and may not change or delete them (`tester_tests_modified` stops the run).
- **Corrected 2026-12-21 (whole-task protection, R-BETA-3).** A Tester's test keeps its original bytes for the whole task, not only for its own step.
  - Every later round, correction and resumed attempt is checked against the recorded digests before anything is verified or reviewed. A changed or missing test stops the run with nothing to accept, also when the change came from a command. The guard also refuses the implementer's `write` and `edit` on these files.
  - Earlier steps' tests run in every later step's verification, in the integration check, in a reviewer-only session and after the apply. The digests are checked again on resume, before integration and at acceptance.
  - The Tester's files are recorded write-once, so an interrupted implementation continues with the original tests and does not ask the Tester again.
  - *Limit:* this protects the test files. An implementer could still try to neutralize them indirectly, for example with a new `conftest.py`. That is visible in the diff to the reviewers and the human; AIDO does not detect it.
- *Stays:* Tester output is proposed evidence, AIDO records the actual exit status; it never touches production code and cannot weaken existing tests. Its model must differ from the implementer's. It is bound into the authorization subject.

**WS-A17 Workspace command write protection (implemented, live-exercised, opt-in; wording corrected 2026-12-21).**
- `workspace.confine_commands: low_integrity` (or `agent-workspace --init --confine-commands`). Every workspace command — the implementer's `aido_run_command`, AIDO's step, integration and task verifications, and the post-apply check — runs through `ai_dev_orchestrator.agent.lowil`: a duplicate of the user's token lowered to **Low integrity**, inside a job object with **kill-on-close** and no breakaway.
- AIDO labels only its own copy and a per-run temp directory Low (granting the owner full control of AIDO's own directory first, then verifying the label; refusing to run if it is not there). The user's folder is never relabeled: the post-apply check may read it, and Windows refuses it writes there while the folder has the ordinary Medium label.
- What Windows enforces: no write to an object labelled Medium or higher, which is what ordinary files and folders are by default; every process the command starts ends when it ends.
- **What it is not: strict directory isolation.** Objects outside the workspace that accept Low-integrity writes stay writable: `AppData\LocalLow`, folders labelled Low (including the copies of AIDO's other confined runs), volumes without integrity labels such as FAT/exFAT, and whatever another program does on the command's behalf. Reads and network access are not restricted.
- No administrator right, service or second account is needed.
- *Changes:* for this opt-in mode only, AIDO uses a Windows job object (CLAUDE.md forbids job objects for 5F2D's controlled verifier, whose code is unchanged; this is a separate, explicitly requested Workspace Mode mechanism). Bound into the authorization subject.

**WS-A18 Whole-computer READ access (implemented offline, opt-in).**
- `workspace.access: whole_computer_read`. The models' `read` and `ls` tools (not `grep`/`find`) may also read files outside the workspace that the Windows user can read. Refused even so: credential, key, database and environment file names and `.ssh`/`.aws`/... directories (the snapshot exclusions), the Windows credential stores, Chrome/Edge/Firefox profiles and AIDO's own home. Writes stay confined to AIDO's copy; nothing outside it is changed.
- The authorization shows a conspicuous banner and needs the separately typed word `whole-computer`; the subject records `access: whole_computer_read`. Guard v7 implements it; v5/v6 policies decide exactly as before.
- *Not:* administrator access, any Windows permission change, writes anywhere outside the workspace, or confinement of command reads.

**WS-A19 Ordinary folders (implemented offline).**
- `workspace.vcs: none` (written automatically by `--init` / `agent-do --workspace` when the folder holds no Git metadata). The snapshot is a filesystem walk with the same exclusions; reparse points are never followed; generated directories that exist (`build/`, `dist/`, `target/`, ...) are added to `workspace.exclude`, where the human can change them. No Git command runs; HEAD shows as `not a Git folder`; apply keeps the per-file pins.

**CLAUDE.md** was synced on 2026-12-18 and 2026-12-19 under the PO's authorization. It describes WS-A10..A19 and the Workspace Mode boundary.

## 3. Shortest path to the complete product

Each slice is a working vertical slice on the existing inner loop. None adds a framework, database or scheduler.

**Slice A — endpoints, catalog, team, multiple reviewers (done offline; WS-A10..A12 approved).**

**Slice B — planner clarification (done offline; WS-A13 approved, skip rule amended).**

**Slice C — multi-step execution (done offline; WS-A14).** The released round loop runs once per step (`session._run_steps` over `_rounds_core`); records in `steps/s<k>/a<n>/`; integration verification; one final decision. See WS-A14.

**Slice D — review recovery and resume (done offline; WS-A15).** Human-chosen retry of only the failed required reviewers; pause; resume of paused or interrupted runs, multi-step and single-step. See WS-A15.

**Live acceptance of slices A to D: done 2026-12-19** (section 8).

**Slice E — optional Tester.**
- A `tester:` role that runs before the implementer's verification inside each step, and only when it is enabled.
- Guard policy: it may create or modify files only under the test prefixes; production files and frozen acceptance targets are refused.
- Its tests are proposals; AIDO runs them and records the observed result.
- A disabled Tester makes no model call.
- Proof: scenario 6.

**Slice F — breadth.**
- Non-Git folders: snapshot by filesystem walk plus a manifest; no Git index.
- Whole-computer mode: an explicit opt-in.
- A pragmatic child-process boundary: run verification and agent commands under a restricted token or a low-privilege account when one is configured; otherwise keep disclosing the limitation.
- A GUI stays optional.

**Status 2026-12-19:** slice E (WS-A16) and the slice F items (WS-A17, WS-A18 read-only, WS-A19) are implemented offline; WS-A17 was also exercised live. A GUI stays optional.

## 4. What the PO needs to decide

Done: WS-A10..A13 approved (2026-12-18); WS-A14/A15 direction approved and recorded (2026-12-19); live acceptance of A to D on a disposable project authorized and performed (section 8).

1. **WS-A16..A19:** direction approved 2026-12-21, subject to the contract text and implementation matching the target. The independent review checks that condition; section 9 has the comparison.
2. **Commit and push** by hand (the change set is listed in section 9).
3. **Promote** the runtime after commit (the release procedure; the installed AIDO is still `2cab225`).
4. **First real repository** (for example Product Intelligence): a separate decision. Recommended settings: `confine_commands: low_integrity`, folder access, two required reviewers, and an exclusion list chosen by the repository's owner.

## 5. Operator flow (Windows CMD)

```text
ai-dev-orchestrator agent-endpoints --add litellm --url https://<host>:<port>/v1 --key-env AIDO_LITELLM_API_KEY
ai-dev-orchestrator agent-endpoints --add gpu2 --url http://<host>:<port>/v1 --allow-http
ai-dev-orchestrator agent-endpoints --refresh
ai-dev-orchestrator agent-endpoints --catalog
ai-dev-orchestrator agent-team --workspace C:\path\to\project --planner minimax-m3@litellm --implementer qwen3.8-27b@litellm --reviewer minimax-m2.7@litellm --reviewer nemotron-3-super@gpu2
ai-dev-orchestrator agent-workspace --workspace C:\path\to\project --init --python C:\path\to\python.exe --confine-commands
ai-dev-orchestrator agent-team --workspace C:\path\to\project --planner minimax-m3@litellm --implementer qwen3.8-27b@litellm --reviewer minimax-m2.7@litellm --reviewer nemotron-3-super@litellm --tester gpt-oss-20b@litellm
ai-dev-orchestrator agent-workspace --workspace C:\path\to\project --check
ai-dev-orchestrator agent-do --workspace C:\path\to\project --transmit-approved-source --real-agent
ai-dev-orchestrator agent-do --run-dir <run directory printed by AIDO> --transmit-approved-source --real-agent
```

- `agent-team --workspace ...` with no role options opens a numbered menu built from the catalog.
- Without `--workspace`, it sets the machine default team for new workspaces.
- The last line resumes a paused or interrupted run; `agent-status --run-dir <run>` shows each step's state.

## 6. Evidence for slices A to D

- **Tests (offline):**
  - `tests/test_ws_team.py`, 19 tests: config refusals, routing, keys, authorization staleness, discovery, merge, dissent → correction → fresh approvals, incomplete reviews, advisory reviewers, the unchanged single-reviewer layout and clarification.
  - `tests/test_ws_steps.py`, 16 tests: steps in the plan and the frozen config, `steps off`, two steps reviewed then integration-verified and applied, the per-step gate after a correction, a step that is not approved, an integration failure, a retry of only the failed reviewer, pause and resume, interruption during implementation and during review (multi-step and single-step), the authorization re-check on resume, and the unresolved-question rule.
- **End-to-end run:** `experiments/ws_team_e2e/run_evidence.py` drives the real CLI against two local scripted endpoints, with the scripted Pi, a dirty synthetic Git workspace and an isolated `LOCALAPPDATA`. The run covers:
  - registering endpoints, discovery, and an endpoint outage that keeps a stale list;
  - the team setup and the readiness check;
  - task 1: the planner asks a question and the answer goes back to it; reviewer 1 approves, reviewer 2 finds a real defect; one correction; fresh approvals from both; applied;
  - task 2, two steps, in the same project with no settings step and no authorization prompt. A skipped question stays UNRESOLVED and is confirmed at `ok`. Reviewer 2 returns unusable output in step 1; the human stops, and the run pauses. `agent-status` shows the pause. `agent-do --run-dir` resumes it: the candidate is verified again, only reviewer 2 reviews, step 2 runs, the integration verification passes, and the combined change is applied.

  Running it again writes its transcript and the run records to `experiments/ws_team_e2e/evidence/` (generated, Git-ignored; the review package carries a copy).
- **What none of this proves:** behaviour with real models (planning quality, step decomposition, review quality, timeouts on a real server). That needs the live acceptance in section 4.

## 7. Verification results and the intermittent regression failure

- **Full offline suite on the slice C/D code:** 6508 passed, 0 failed, 1 pre-existing warning (1 h 55 min).
  - This run started before the last one-line change, the reason text for a step that is not approved.
  - After that change, `tests/test_ws_steps.py` and `tests/test_ws_team.py` were run again (35 passed), and so was the end-to-end evidence script (EVIDENCE PASS).
- **The intermittent failure was a test defect, not a product defect.**
  - The test is `tests/test_dl4b_s3_write_handoff.py`, case "an m2 observation". The previous full run showed it once: 6491 passed, 1 failed.
  - To forge a second row, the tamper replaced the first two hex characters of a random `uuid4().hex` primary key with `ff`.
  - When the random id already began with `ff`, the forged id equalled the real one. The tamper then did nothing, and the expected refusal did not happen. That is 1 run in 256.
  - Reproduced deterministically with a scratch pytest plugin that forces `ff`-prefixed ids. It failed before the fix and passed after.
  - **Fix:** the tamper now always produces a different prefix (`ff`, or `ee` when the id already starts with `ff`).
  - The same latent pattern in `tests/test_dl4b_s2_integration_store.py` ("a held ticket") was fixed the same way.
  - The S4/S5 variants of the pattern expect an integrity error either way, so they cannot flake and were left unchanged.
  - An earlier one-off `WinError 5` during an S2 rename was not reproduced. It is attributed to a file lock from a concurrent test run, and no change was made for it.

## 8. Live acceptance (2026-12-19)

**Authority:** the PO authorized live inference and the transmission of a DISPOSABLE synthetic project's source to the configured internal endpoint. No Product Intelligence or other business data was used.

**Set-up:**
- Project: `invoice-project`, a small Python invoicing package created by `experiments/ws_live_acceptance/live_driver.py`. It is a dirty Git folder with a modified README, untracked notes and a fake `.env`.
- AIDO home: isolated (`work/localappdata`).
- Team, all on the internal LiteLLM endpoint over plaintext http:
  - Planner: MiniMax M3;
  - Implementer: Qwen 3.8 27B;
  - Reviewer 1: MiniMax M2.7;
  - Reviewer 2: Nemotron 3 Super;
  - Verifier: AIDO's pytest.
- Endpoint discovery ran live: one `GET /models` call found 16 models.
- **Operator, not product acceptance:** Claude Code typed every human answer into `work/answers.txt`, after reading each prompt, acting as the operator under the PO's authorization for this disposable project. The transcript records every prompt and every answer.
  - Every "accepted" or "rejected" in the table below is therefore **Claude Code's operator decision on a disposable candidate**. It is not the Product Owner's acceptance of the product or of any change.
  - The decision records name the Windows account (`observed_local_account`), which both share. That field cannot tell the two apart, so this note does.
  - The Product Owner's own acceptance is **still open**. It starts with the PO's personal use of the released runtime.

**Evidence:** `experiments/ws_live_acceptance/evidence/` (originals in `work/`). It holds `transcript.log`, `answers.txt`, `facts.txt` (derived from the run records) and the key records of each run, including the decision records. **It names the internal endpoint, so it is Git-ignored and stays on this machine.** The review package holds a sanitized copy.

| Run | Request | What happened | Operator (Claude Code) decision |
|---|---|---|---|
| 1 | Add discount codes (deliberately vague) | Planner round 1 listed the ambiguities as assumptions. The operator answered them with `replan` and asked for two steps. Planner round 2 produced 2 steps. Step 1 passed and was approved by both reviewers. In step 2, **R1 approved and R2 found a real defect** (no Discount line when a code gives a zero discount, contrary to criterion 9). One correction round followed, then fresh approvals from both. The final step was reviewed against the **complete task diff**, integration verification passed, and the result was accepted and applied. | accepted, applied, post-apply check PASS |
| 2 | Add sales tax | **Genuine NEEDS CLARIFICATION** (2 material questions), answered in plain language. 2 steps. In step 1 **R1 (M2.7) failed for real**: fenced JSON, then a reply missing `human_notes`. The gate stayed *incomplete*, with Nemotron's valid approval kept. The operator chose `stop`, which **paused** the run. `agent-do --run-dir` **resumed** it: the candidate was verified again and only R1 reviewed. The operator then **killed the process tree during step 2's review**. A second resume kept step 1, verified step 2's checkpoint again, collected both reviews and ran the integration verification. | accepted, applied, post-apply check PASS |
| 3 | Add `Invoice.item_count()`, with WS-A17 confinement switched on | The authorization went stale (the subject changed) and was granted again. **Genuine defect found:** AIDO's AIDO home was under `C:\dev`, where the user has only Modify rights; icacls "succeeded" but set no Low label, so the implementer's confined pytest could not create a temp file. The implementer then **added `sitecustomize.py` and `pytest.ini` to work around it**. Both reviewers approved; R1 noted it only as a minor finding. | **rejected** by the operator |
| 3b | Same request, after the fix (grant owner Full control of AIDO's directory, verify the label, refuse otherwise; plus a "no workaround files" implementer rule) | One step, no questions (the right proportion for a clear request). The implementer's confined tests passed first time, 2 files changed, both reviewers approved, and the **post-apply check also ran confined** in the real folder. | accepted, applied, post-apply PASS (confined) |

**After all runs:**
- README keeps the human's work-in-progress edit.
- `.env` is untouched and was never copied into AIDO's home.
- No file contains the endpoint key value.
- AIDO made no commit.
- The user's folder was never relabeled.

**The four confirmations the PO asked for:**
1. **Material planning questions cannot be skipped silently.**
   - The planner's questions block implementation; run 2 shows this live.
   - A `skip` leaves them UNRESOLVED and needs a by-name `proceed` at `ok` (tested). They are carried to the implementer and the reviewers.
   - New since the live run: the planner's assumptions are labelled "typing ok ACCEPTS them", the acceptance is recorded, and the implementer is told they are human-accepted assumptions.
   - The planner prompt now treats an open question about intended behaviour as a question, not an uncertainty. In run 1 it was listed as an uncertainty; in run 2 it became a question.
2. **The final verification and review cover the whole task.**
   - The last step's reviewers receive the complete task diff. The live prompts are marked FINAL STEP REVIEW and list every step's files.
   - The integration verification runs the task's verification with every target on exactly those bytes.
   - The result records `final_review_scope: cumulative_task_diff`.
3. **Recovery keeps valid work and never treats missing review evidence as approval.**
   - Run 2: the gate stayed `incomplete` with one valid approval, and nothing was offered for acceptance.
   - The resume kept Nemotron's review (`kept reviews [1]`) and ran only R1.
   - After the kill, step 1 was kept (`approved (kept, not repeated)`) and step 2's checkpointed candidate was verified again before any review.
4. **Permissions and limits are disclosed accurately.**
   - The authorization screen lists every destination and its plaintext transport, what is sent, what is not covered and the execution note. With confinement on, it said during the live runs that writes outside the copy are refused and that reads and network are not limited. **That first part overstated it.** Since 2026-12-21 the screen says it is integrity-level write protection, not strict folder isolation.
   - `WS_1_WORKSPACE_MODE.md` §3 and CLAUDE.md say the same.

**Observations:**
- **MiniMax M2.7's reply format (corrected 2026-12-21 from the recorded replies).** An earlier version of this document said it fenced "almost every" first reply. The records show 8 first attempts: 4 valid as sent, 2 as one clean JSON fence, 1 with prose before a fence, and 1 with prose before bare JSON. One second attempt was missing `human_notes`, which made that review incomplete (the genuine failure in run 2).
  - Replaying the recorded replies through the amended rule (WS-A12) accepts the 2 clean fences on the first attempt. The 2 replies with prose still need the second attempt, and the reply without `human_notes` is still rejected.
  - Under the amended rule, run 2's first reply would have been accepted, so that pause would not have happened. The run is recorded as it happened.
- Run 1 finished in about 7 minutes, including a correction round.
- Reviewers approved run 3's workaround files, so a human final decision remains necessary.

## 9. Change set, limitations and readiness

**Change set** (uncommitted, on `2cab225`): the review package's `source.diff` holds the exact diff. New modules in `src/ai_dev_orchestrator/agent/`: `endpoints.py`, `review_team.py`, `workspace_mode.py`, `confine.py`, `lowil.py`. New tests: `tests/test_ws1_workspace_mode.py`, `test_ws_team.py`, `test_ws_steps.py`, `test_ws_folders.py`, `test_ws_confine.py`, `test_ws_tester.py`, `test_ws_whole_computer.py`, `test_ws_release_closure.py`. The guard is v7.

**Changes on 2026-12-21:** the reviewer reply-envelope rule (WS-A12 amendment), corrected confinement wording in code, prompts shown to the operator and documents, and a test that shows a confined command writing to a Low-labelled folder outside its copy. No new feature.

**Release closure, 2026-12-21.** The independent review accepted the candidate in principle and held it for three findings. All three were reproduced on the held candidate and fixed; the contract text is in section 2.

| Finding | On the held candidate | Now |
|---|---|---|
| R-BETA-1 incomplete team review | `accept` applied the change with a required review missing, recorded as 1 valid review | `accept` is not offered; only the missing reviewers run, or a labelled override with its own confirmation |
| R-BETA-2 reviewer-only destination | showed the default https endpoint and sent the source to the reviewer's http endpoint without the plaintext question | one destination is shown, consented to, recorded and used |
| R-BETA-3 Tester tests across steps | a step 2 implementer weakened step 1's test and the run was offered for acceptance | the run stops (`tester_tests_modified`) |

Directly related defects found and fixed with them: `agent-approve` on a team run named only the default endpoint; a missing reviewer 2 or 3 could not be recovered in a reviewer-only session; an interrupted run asked the Tester again and could get other tests; a reviewer-only session did not run the Tester's tests.

**Verification of the closure:** see the package's `3-regression/closure-summary.txt` for the exact results on the final code. The full suite below ran before the closure and was not repeated: the closure changes only the agent session's modules, and every test file that uses them ran again.

**Verification before the closure:**
- Full offline suite, 6 parallel shards: 6557 tests, **6556 passed, 0 failed, 1 setup error**. `git config` could not write its file under parallel load while a DL-4B test was being set up; all 23 cases of that test passed when run again.
- Installed runtime (candidate built and installed from the diff in a throwaway environment): **330 passed, 0 failed**. The first run had 2 failures from a test defect (the synthetic project needed an interpreter with pytest), fixed in `tests/test_ws_tester.py`.
- Promotion, rollback and the daily-use setup commands were rehearsed in throwaway folders, not on the official runtime.
- No live model run took place after 2026-12-19. The reply-envelope rule was checked against the recorded live replies instead.

**WS-A16 to WS-A19 against the product target:**

| Amendment | Matches the target | Falls short of the target |
|---|---|---|
| WS-A16 Tester | Optional; writes tests only; AIDO runs them and records the result; no model call when it is off | pytest projects only; it creates new test files and cannot strengthen an existing one |
| WS-A17 command write protection | States its limits, needs no enterprise infrastructure, ends leftover processes | Not strict folder isolation; no read or network restriction; opt-in and Windows only |
| WS-A18 whole-computer access | Separate, conspicuous, typed confirmation; no administrator rights | READ only; `read` and `ls` only |
| WS-A19 ordinary folders | Works on a folder without Git, with the same exclusions and per-file apply pins | `.gitignore` is not read; generated folders need `workspace.exclude` |

**Unfinished capabilities (in the target, not implemented):**
- **Whole-computer WRITE access.**
- **Strict folder isolation of executed code** (AppContainer, a separate low-privilege account or Windows Sandbox).
- Deleting or renaming workspace files. A deletion stops the session.
- A read-only project grant (planning and review without any change).
- Development commands other than the project's configured test command, such as builds and linters.
- Automatic re-planning of later steps, and analysis-only tasks that finish without a change.
- An undo command after acceptance; use your editor or Git.

**Other limitations:**
- WS-A16, WS-A18 and WS-A19 were exercised offline only, and so were the closure fixes.
- An implementer could try to neutralize a Tester's test indirectly (a new `conftest.py`, for example). Look for that in the diff.
- An interrupted run or a pending reviewer-only session created by an earlier candidate may be refused by this version. Start it again.
- An integration-verification failure stops the run; there is no automatic correction across steps.
- A stall is never retried automatically, and a timed-out request may still be running on the model server.
- With confinement on, test suites that write into the project folder or the user profile fail.
- Reviewers can approve a bad change: both approved run 3's workaround files. Read the diff before you accept.
- The live runs used Claude Code as the operator. The PO has not yet run Workspace Mode.

**Readiness recommendation: the three release findings are fixed; ready for the final independent review as a Daily Beta candidate.** After the review:
1. the PO commits, installs and promotes the runtime ([DAILY_BETA_INSTALL_AND_ROLLBACK.md](DAILY_BETA_INSTALL_AND_ROLLBACK.md));
2. the PO uses the released runtime personally ([DAILY_USE_CMD.md](DAILY_USE_CMD.md)) on a non-production folder, with two required reviewers, confinement on and folder access;
3. the PO decides separately on the first real Product Intelligence task.
