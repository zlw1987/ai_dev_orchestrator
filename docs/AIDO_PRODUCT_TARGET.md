# AIDO — Workspace-native multi-model coding agent: product target

Date: 2026-12-18
Baseline reviewed: `2cab2254632d7ce0c239484c400e9917b5b0bead`
Status: Product Owner-stated target, refined as a prospective design and implementation brief. This is not evidence that the capabilities are shipped, nor authorization for live calls, source disclosure, writes, Git actions, or promotion. The existing accepted modes and historical records remain valid; activation of changed authority semantics requires a recorded PO amendment.

## 1. Product outcome

AIDO is a daily Windows coding agent with configurable, cooperating AI roles. The user selects a project/folder, configures models and trust once, and subsequently describes work in natural language. AIDO clarifies requirements, plans, implements, runs real checks, gathers independent reviews, corrects defects and executes all necessary steps. The user handles product decisions, actual scope escalation and final disposition, not message forwarding, per-task YAML, file-path allowlists, manual workspace exports or repeated consent dialogs.

Keep the released Pi-based lifecycle, verification, progress, bounded correction, review recovery and records wherever they help. Do not make Claude Code, Codex or ChatGPT a dependency of normal AIDO use. They remain development tools for AIDO itself. Use the existing CLI and make it easy in ordinary Windows CMD; menus and an interactive project session are sufficient for the first release. A GUI is optional, not a prerequisite.

## 2. Settings: endpoints, model catalog and roles

### Endpoint catalog (global, reusable)

- The operator can add, edit, disable, remove and test multiple named endpoints. Each has stable ID, display name, base URL, supported API adapter/protocol and a credential reference. Support the current OpenAI-compatible/LiteLLM service first; do not build unrelated adapters in advance.
- Discover advertised model IDs from each enabled endpoint (e.g. `GET /v1/models` for the current compatible service). Provide refresh and manual model entries when listing is unavailable. Show endpoint/model availability, errors, and last refresh separately; one failed endpoint does not erase other models.
- Present one combined selectable catalog. Identity is **(endpoint ID, exact model ID)**, not the bare display name. Two endpoints serving the same name remain distinct selections; do not silently switch routes on error. Store only auth references, not raw keys in project files, command output, prompts or evidence.
- Discovery sends credentials only to the configured endpoint and no project source. An advertised model is not proof of tool-use support, quality, physical backend identity or qualification. Preserve per-model compatibility metadata, including context/output limits, reasoning and tool support; support the operator's existing Pi settings.

### Role assignments (global defaults, project overrides)

Show the built-in role names, responsibilities and configurable model selectors. The operator can reuse a default team or override it for a project. Freeze the effective assignments for a run; role changes apply explicitly to later runs (or a recorded recovery decision), never silently mid-run.

| Role | Responsibility | Normal authority |
|---|---|---|
| Planner | Understand the request, ask material questions, propose acceptance criteria, decompose and order steps, revise plan on execution evidence | Read-only workspace; write AIDO-managed plan records via orchestrator, not project source |
| Implementer | Implement steps, inspect code, edit/create/delete/rename within granted scope as needed, run permitted development commands, address findings | Project read/write grant and permitted commands |
| Reviewer(s) | Independent semantic assessment of requirements, changes, tests and risks; actionable findings | Read-only candidate and evidence; no production code edits |
| Tester (optional) | Independently design or strengthen tests against criteria, propose test changes and check behavior | Read source; scoped test-writing/commands when enabled; never production-code write or unilateral weakening of acceptance tests |
| AIDO orchestrator/verifier | Scheduling, authority, candidate identity, execution observations, result aggregation, recovery and transitions | Deterministic code, not an LLM role |
| Human / Product Owner | Product intent, consequential authority decisions, final disposition | Human |

Example team (not a hard-coded default): Planner `minimax-m3`, Implementer `qwen3.8-27b`, Reviewer 1 `minimax-m2.7`, optional Reviewer 2 `nemotron-3-super`. Exact IDs and compatibility must be checked at the selected endpoints, not inferred. Planner and reviewer may share a model; each reviewer required for an independent review must differ from implementation's configured model identity. Duplicate aliases may still refer to the same backend; report this limitation rather than claiming guaranteed independence.

One reviewer by default; the operator can add/remove multiple reviewers. Enable the Tester when useful; deterministic verification is always required and does not require another model. No separate permanent fixer or mandatory AI supervisor role. A reviewer merger is initially deterministic, not an extra model.

## 3. Project settings: durable workspace trust

### Folder as authority

- Select a canonical folder; grant read-only or read/write recursively, including ordinary tracked, untracked, ignored and newly created files within that folder. Read/write implies read. Normal development works with dirty repos and ordinary non-Git folders. Optional exclusions and protected files/folders can be configured; a plan's likely file list is guidance, not a granular authority list.
- Offer an explicit **whole-computer access** mode for the current OS user, with conspicuous one-time confirmation. This does not grant Administrator rights, override OS ACLs, authorize system-wide changes, or imply permission for deployments, unrelated destructive operations or arbitrary network disclosure. Folder scope is the recommended default; whole-computer access is an opt-in, not a product prerequisite.
- Persist a named project tied to its canonical folder, mode, role team, trusted endpoint(s), command policy, test preferences and exclusions. Opening the same project should restore its settings. The operator can view, change and revoke trust. Revocation or widening scope/destinations is effective before further work; do not re-ask existing decisions for every task. Do not change old Controlled Mode profiles' behavior in place.
- Read-only mode permits planning/inspection/review, not project mutation, including mutation through commands. AIDO may maintain its own operational state outside the project. Access to AIDO's control files, keys and run history is not automatically exposed to workers.
- In Workspace Mode the normal user outcome is direct work on the actual selected folder (no manually maintained sanitized repos, external export scripts, or mandatory clean-tree setup). AIDO may use appropriate internal checkpoints/snapshots to preserve existing work and verify results, without making the user operate copies. Never overwrite unrelated pre-existing or concurrent edits; record a baseline/diff even for untracked files. No automatic git clean/reset/stage/commit/push/branch/PR/deploy. Preserve Git index/history and existing changes unless expressly authorized. If cancel/reject, show which changes remain and offer safe, attributable undo only when it can preserve user edits; never imply all edits were rolled back if they were not.

### Commands and boundary

Use an enforceable Windows workspace boundary for file tools and commands, including paths resolved through junctions/symlinks, subprocess behavior and the read-only mode. Model-selected development commands must be useful (tests, builds, lint, search, normal tooling), with project-level execution policy, bounded runs, cancellation and ordinary tools/runtime dependencies. A shell with a chosen CWD or command allowlist alone is not a filesystem sandbox. If the actual child-process boundary cannot be enforced, state that limitation and distinguish a trusted-command execution grant from the confined file-tool grant. Do not claim directory confinement that commands can bypass or require broad unrestricted access as the only daily mode. External services, production access and unrelated destructive actions remain separate decisions. Prefer the simplest workable enforcement; do not require enterprise infrastructure for personal daily use.

### Model data transmission

Model inference necessarily transmits the prompt, selected source/tool results, diff and evidence to the chosen model endpoint. **Default enabled for the project's explicitly trusted configured model destinations after one-time informed project approval**; do not require a repeated transmit/plaintext prompt per role, step or task. Show destinations and use of HTTP vs HTTPS when granting trust (and when a material destination/transport/scope change occurs). Keep transmission limited to the configured role endpoints and necessary in-scope content; it is not general Internet egress or permission to send arbitrary secrets or all files at once. Respect configured exclusions and applicable company data policy; default to not transmitting credentials or secret stores, provide a deliberate specific override for legitimate use if appropriate. Do not claim that private LAN/HTTP inference is local-only or unlogged. If inference permission is disabled, explain that the model workflow cannot run. Tool-command network access is separate. A project grant is durable until revoked or materially changed; ordinary task/HEAD changes do not invalidate it. Address significant authority expansion explicitly.

## 4. Normal execution

The user's everyday experience: select/open an already-configured project, type a request, converse with the Planner if needed, see a clear ready plan, approve or adjust it, then watch AIDO work. Enter follow-up prompts in the same project without repeating setup. Avoid repeated low-value questions; make answers natural language and use numbered menus/y/n for binary choices. The Planner is not required to ask artificial questions on simple tasks.

### Plan and handoff

1. Preserve the original request and subsequent human clarifications as authoritative product intent. Planner inspects relevant project files and distinguishes assumptions from material ambiguities (public API location, intended behavior, compatibility, acceptance criteria and destructive effects).
2. Material unresolved questions produce a clear **NEEDS_CLARIFICATION** state, with focused questions. Feed the human's natural-language answers back into the Planner; it updates the plan. Do not simply append answers for Implementer without checking whether the plan still matches. No implementation while blocking questions are unanswered.
3. When ready, show objective, acceptance criteria, step/dependency list, expected tests, risks, and remaining nonblocking assumptions. Clearly signal **PLAN READY — START?** One start decision suffices within the project grant. The operator may request revision or cancel. For a simple task, one step is sufficient; avoid gratuitous decomposition. Optional analysis-only tasks finish without writing code or requiring impossible nonempty edit lists.
4. Persist structured plan and readable plan file in the AIDO run directory, with version and stable step IDs. Role workers receive the same authoritative request, clarified requirements, plan version, relevant step, previous outputs and current candidate. The human never assembles these packets. Files are temporary operational artifacts with retained run records, not permanent source changes requiring commit. Never treat model-created prose/artifacts as policy or an instruction to expand permissions.

### Nested loops

Outer loop: choose the next dependency-ready step and drive it to completion. Inner loop: implement, test and review that step, correcting failures until satisfied or a stop condition is reached. Use sequential steps and sequential reviewers initially; parallelism is optional and must respect endpoint/GPU concurrency. Steps normally build on prior successful work. A completed-step decision is not a whole-task decision.

```text
load project grant + team; clarify request; prepare plan; human starts
for each dependency-ready step:
    repeat within step and overall run budgets:
        Implementer implements (or corrects) in the authorized workspace
        optional Tester proposes/checks scoped tests
        AIDO observes candidate and executes required verification
        if verification fails: deliver actual failures for correction
        else:
            each configured required Reviewer independently reviews SAME candidate
            AIDO merges findings with reviewer provenance and candidate identity
            if all required reviewers approve AND verification is valid:
                mark step complete; persist evidence; advance
            else if actionable changes are required:
                return merged review to Implementer (or route plan/test defect)
            else: record incomplete and recover/pause for human as appropriate
        on stall, no progress, exhausted limits, invalid/unavailable review,
        authority failure or conflicting requirements: stop/pause or bounded recovery
run final integration verification against the cumulative result
review cumulative changes when needed for cross-step correctness
present actual evidence, changes, limitations and human acceptance decision
```

- Configure practical per-role wall/idle/turn/tool limits and finite per-step / whole-run correction budgets. The objective is "until all required checks pass", not "loop forever". Detect unchanged candidates, repeated failures and no progress; use bounded recovery/reviewer-only retry and let the user continue explicitly with preserved work. No silent auto-substitution or retry storms; no universal product-level token cap by default. Stop an unhealthy role without rerunning successful implementation unnecessarily.
- Reviewer(s) receive plan/criteria, actual diff, relevant source and deterministic verification. Run independent reviews against the exact same version; do not prime another reviewer with earlier conclusions before independent assessment. Store individual outputs and model/endpoint/attempt status. Merge equivalent findings into a readable action list, retain each origin, preserve severity and disagreements. Default policy **all configured required reviewers must approve**; invalid/stalled/missing/needs-human results are incomplete, not approval. Nonblocking nits need not be corrected to advance when reviewer approves. A dissenting blocker cannot disappear by majority vote or an AI merger. If one reviewer is advisory-only, that must be explicitly configured, visibly distinguished.
- After any material correction, re-run required tests and obtain review for the new candidate from all required reviewers (an old approval cannot authorize different bytes). If a reviewer-only recovery uses unchanged candidate and matching evidence, retain applicable valid reviews and rerun only the missing/failed review. Keep original verdicts, resolution context and unresolved findings visible. Do not represent a previously reviewed but changes-requested candidate as fully passed.
- Findings about the plan go to Planner; genuine requirement conflicts go to user; correct ordinary implementation defects via Implementer. The Planner may autonomously adjust execution ordering or add necessary in-grant steps without changing approved intent. Materially changed requirements, scope/destination grants or destructive operations need human decision. Re-verify affected earlier steps when changes invalidate their evidence.
- Establish/check baseline for existing test failures when relevant. Implementers can add useful tests; protected acceptance/regression criteria cannot be silently weakened. Tester output is proposed evidence, not authority. AIDO records actual exit status and output, never substitutes model claims for test results. Use focused verification per step and a final integration gate appropriate to the task; don't run the multi-hour full suite every turn. If configured tests are absent or unavailable, disclose and use an appropriate explicit alternative, never falsely report pass.
- Persist step state, candidate IDs/digests, commands/results, reviewer opinions, active role, elapsed time, limits, baseline changes and interruption/recovery checkpoints with useful progress. Resume at the correct incomplete action. Reject stale evidence on changed candidate. Prefer reusing current run-directory persistence over inventing a database/broker/control framework without need. Final success requires deterministic verification and required review(s) on the final applicable state; human final acceptance remains separate.

## 5. Current implementation review (published baseline, not Claude's local changes)

| Area | Observed in baseline | Delta |
|---|---|---|
| Provider/model setup | `agent/config.py`: one `ProviderConfig(kind="litellm")`; `projects.py` uses one environment URL/key; ModelRole has no provider binding | Named multi-endpoint registry, merged discoverable catalog, independent bindings |
| Team | `AgentSessionConfig` has planner (v3), implementer, singular reviewer; equality gate; model compatibility and role budgets | Multiple required reviewers and optional tester, configurable team; retain metadata |
| Workspace | `workspace.observe_workspace` proves clean Git, supported index, tracked files; `copy_tracked_files`; task scope derived from exact paths with expansions | Workspace-native mode with persistent read/RW grant, ordinary dirty/non-Git support, no per-path planning authorization |
| Trust | Policy §20 AG-15/16, §21: project grant for planning; per-session approval/transmit/plaintext still required | Unified durable project grant for configured role team/destinations, material change/revocation semantics |
| Planner | `planning.ModelTaskPlan`: objective/criteria/modify/create/targets/approach/questions; `plan_task` explicitly permits ok when scope problems are clear, independently of unanswered questions; clarify is appended to scope | Natural clarification loop with blocker readiness; structured step plans rather than flat approach list |
| Handoff | `planning.finalize/render_task_text`, approved scope digest and run records | Reuse; versioned plan, step and correction/merged review artifacts |
| Inner loop | `session._run_rounds`: deterministic verification + one `run_review`; v2/3 on_review auto and shared finite budget; recovery available | All-reviewer conjunction, finding aggregation/routing, recovery without repeat of good work |
| Outer loop | Roadmap §§10–20 already specify nested loops and tester, but current native agent session operates on one task and one review cycle at a time | Orchestrate multiple steps, final integration gate; reuse proven inner loop |
| Docs | Main plan still describes a much earlier single-file/GitHub issue pipeline; roadmap §19.4 explicitly excludes multiple reviewers; old requirements reflect controlled-mode phases | Add current product target and reconcile prospective sequencing; preserve historical limitations and qualifications |

Sources: [published plan](https://github.com/zlw1987/ai_dev_orchestrator/blob/2cab2254632d7ce0c239484c400e9917b5b0bead/docs/AI_DEV_ORCHESTRATOR_PLAN.md), [runtime roadmap](https://github.com/zlw1987/ai_dev_orchestrator/blob/2cab2254632d7ce0c239484c400e9917b5b0bead/docs/AIDO_RUNTIME_HARNESS_ROADMAP.md), [policy §§17–21](https://github.com/zlw1987/ai_dev_orchestrator/blob/2cab2254632d7ce0c239484c400e9917b5b0bead/docs/AIDO_PRODUCT_CLOSURE_AND_QUALIFICATION_POLICY.md). Baseline code inspection is not execution, nor review of the uncommitted Workspace Mode work currently being implemented.

The working tree's actual status against this target (WS-1 Workspace Mode, WS-A10..A19), the recorded amendments and the unfinished capabilities are tracked in [AIDO_PRODUCT_DELIVERY_PLAN.md](AIDO_PRODUCT_DELIVERY_PLAN.md).

## 6. Delivery priorities and acceptance

Implement complete vertical slices using the released lifecycle, not multiple review-only phases. Claude Code owns engineering details, investigates and fixes ordinary defects within scope, runs tests, and self-reviews. Integrate with the Workspace Mode work already in progress; do not restart or interrupt it solely because of this document.

**P1 priority — everyday usable workspace agent:** endpoint/model settings, role mapping, one-time project trust, workspace mode, meaningful planner dialogue, one reviewer and bounded inner loop. Include multi-reviewer support as part of the integrated target; build it atop the existing review-only/correction lifecycle rather than adding a new framework. Make the settings flow and execution work from CMD without an external AI.

**Next integrated extension — multi-reviewer and multi-step execution:** no repeated project setup or per-step approvals under unchanged trust; automatic independent review, merge, correction, step advancement, final integration checks and usable recovery. Tester optional after trustworthy verification/test boundaries exist. Do not delay the first useful product waiting for a GUI, expansive tester qualification system, enterprise sandbox or advanced scheduler. Reuse Pi; model/harness/backend/role remain distinct.

Acceptance scenarios (real outcomes, not test-count targets):
1. Configure two scripted endpoints (one overlapping model name); the unified model catalog distinguishes them; model refresh and errors work; planner/implementer/reviewers are actually routed to their selected endpoints; no secret leakage. Reopen a project without repeating settings.
2. In a disposable dirty Git folder with existing modified and untracked user files, complete a task involving existing and new files. No outside write/read through roles; exercise Windows junction/command boundary or explicitly scoped trusted-command limitations. Read-only denies edits and mutating commands; whole-computer mode is separately explicit. Use actual on-disk changes, no manual export.
3. Planner spots a deliberately ambiguous interface requirement, asks, receives the answer and presents a corrected ready plan before any implementation. Straightforward tasks proceed without artificial questions.
4. With two independent reviewers, first approves, second finds a real defect; AIDO preserves the dissent, routes correction, verifies changed bytes, collects fresh required approvals and passes. Invalid/stalled review must not pass; reviewer-only recovery must not rerun implementer. Nonblocking nits do not cause endless rounds.
5. A multi-step task creates a real dependency across steps. Evidence shows each step completes only when checks are satisfied, the second step sees the first's work, and the final integration check catches interaction faults. Interrupt/resume without repeating completed work or destroying original user edits. Demonstrate correction budget/exhaustion/no progress stops truthfully.
6. Enabled optional Tester cannot modify production code or rewrite frozen acceptance criteria; test failure is AIDO-observed. Disabled Tester makes no model calls and still executes verification.
7. Once independently authorized for actual data transmission, run a small real task on the authorized Product Intelligence folder rather than a manually sanitized export copy; use selected real models, inspect actual changes, tests, review and limitations. Retain separately agreed production/data restrictions. This task does not itself authorize a live run.

## 7. Contract reconciliation (proposed, not silently active)

The product direction explicitly requires revisions to the existing controlled-session assumptions in policy §§17–21: clean/tracked-only disposable copies, explicit task-path allowlists and scopes, one provider and one reviewer, per-session transmission/plaintext confirmation, and one-step execution. Introduce opt-in Workspace Mode with project-scoped authority as described above; preserve old modes, artifacts and qualifications. Keep the original justification—bounded authority, real evidence, independent assessment and human control—without retaining mechanics that obstruct the user goal.

Record the smallest prospective policy amendment needed for Workspace Mode and multi-role orchestration, including exactly which requirements change and which stay. The role binding, approval and review-completion rules in this document are design requirements, not a declaration of new runtime permissions. Seek PO confirmation of consequential amendments before activation, not approval of ordinary code changes. Do not rewrite historical reports or edit CLAUDE.md without authorization. Commit/push, runtime promotion, live model/source transmission and real project work follow applicable PO authorization.

This document is the active **prospective product destination** for future AIDO engineering. Historical phase/qualification text remains evidence of those modes, not a reason to block this direction. If an older roadmap says "not implemented", retain that as history; if it says a capability must never exist, explicitly reconcile that rule for the new mode before activation.
