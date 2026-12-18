# AIDO Product Closure and Qualification Policy

> **STABLE GOVERNANCE POLICY — DOCUMENTATION ONLY.**
>
> This document is **not** a phase authorization and **not** a
> qualification-policy revision. It authorizes nothing to execute.
>
> It does **not**:
>
> - modify any frozen qualification hard bar;
> - modify any frozen evidence semantics;
> - add a model to `CANDIDATE_MODEL_IDS`;
> - authorize any live run;
> - authorize any real-workspace write;
> - reinterpret any historical candidate result;
> - modify any role qualification policy;
> - modify, delete or overrule any frozen design, authorization or roadmap
>   dependency.

| | |
|---|---|
| Kind | Governance policy (stable) |
| Recorded | 2026-09-24 |
| Recorded after | CFG1 FU1 implementation ACCEPTED / FROZEN at `7f31217580b21027556b2061d5e765c7eef162c0` |
| Authorizes | **Nothing** |
| Amended | 2026-10-14 — §8 DEC-SUP: opens the supervised-implementer branch (`SUP-D`, no qualification credit). Offline, library-only ALPHA-P1A only; nothing live |
| Amended | 2026-10-15 — §9 DEC-SUP-LIVE: authorizes the two live supervised-implementer commands (ALPHA-P1B), implemented and tested offline only. No live request is authorized by this amendment; the first one needs a separate AUTH-PILOT decision |
| Amended | 2026-11-10 — §10 ALPHA-2B: PO-1/PO-2/PO-3, one human-initiated correction round (ALPHA-2B-T1), implemented and tested offline only. No live correction round is authorized |
| Amended | 2026-11-18 — §12 P0-RECOVERY-T2: the supervised implementer's reply may use one of exactly two envelopes, the default `json_content_text` or the opt-in `delimited_file`; PO-2's byte-identity applies to the default. Prospective, implemented and tested offline only. No live request is authorized |
| Amended | 2026-12-17 — §21 PO-AMEND-UX1 and GA-1: agent-workflow decisions by numbered menu or yes/no (legacy words kept as aliases; separate confirmations for transmission, plaintext and acceptance without review; invalid input asked again), and the guard's command descriptions state `min_args` (guard v5, wording only). Prospective; no live call authorized

## 1. Closure discipline

AIDO optimizes for **project closure and end-to-end product progress**, not
maximum local proof depth.

A newly discovered issue **blocks an active phase** only when it can materially:

- falsify authoritative evidence;
- violate an authority/trust boundary;
- leak or corrupt a real workspace or sensitive state;
- cause uncontrolled execution; or
- make a required lifecycle/correctness claim mechanically false.

Y-6 and FU1-AUTH-1 / FU1-AUTH-2 were correct blockers because they met those
conditions.

Defense-in-depth improvements, diagnostics, speculative/theoretical hardening and
unrelated safety enhancements **normally go to backlog** rather than expanding the
active phase.

**This rule never permits weakening** a frozen safety invariant, a frozen
authority boundary, a frozen hard bar, required mechanical evidence, or lifecycle
truthfulness. It governs only what is *added* to an active phase.

Once a candidate clears the frozen autonomous implementer hard bar, priority
shifts to authoritative selection, bounded real-workspace authority, and a
human-supervised end-to-end Alpha — rather than continued candidate hunting or
endless refinement of the qualification harness before Alpha.

## 2. Model-candidate history is append-only

Historical candidates and their outcomes remain frozen. New candidates are
appended; nothing already recorded is rewritten.

| Candidate | Exact model id | Status |
|---|---|---|
| A | `qwen3-coder-next` | IMPLEMENTER NOT_QUALIFIED / historical frozen. Separately, Category-B runtime compatibility QUALIFIED / FROZEN (compatibility only; not implementer role capability) |
| B | `minimax-m2.7` | IMPLEMENTER NOT_QUALIFIED / historical frozen. Separately, Category-B runtime compatibility QUALIFIED / FROZEN (compatibility only; not implementer role capability) |
| C | `qwen3.6-27b` | Identity/design named by the existing Q3 design; live qualification requires separate authorization; currently **NO-GO** (not currently authorized); production candidate registry **not changed** by this document |
| D | `qwen3.8-27b` | **NEW PLANNED candidate.** No qualification credit. No live authorization. Not in the production candidate registry. Requires its own future design, implementation and live authorization |

The exact currently planned served model id for D is `qwen3.8-27b`. Do not infer
from it: weight identity with any other Qwen model, context size, backend
deployment identity, provider id, performance score, or qualification status.

The operator's successful use of `qwen3.8-27b` on Product Intelligence and B300
Forecast is **motivating operational experience only**. It is rationale for
testing order, not AIDO qualification evidence, and belongs in no authoritative
qualification table. Candidate D is neither qualified nor implemented.

## 3. Implementer sequencing

1. Complete the current CFG1 / pre-A4 chain.
2. Candidate C remains the next planned implementer qualification candidate.
3. If **C PASSES** the frozen autonomous implementer hard bar: D is **not** a
   prerequisite for Alpha. Proceed toward authoritative selection, bounded
   real-workspace authority and a human-supervised Alpha. D may still be
   qualified later as an alternate implementer.
4. If **C FAILS** the frozen hard bar: D is the next planned implementer
   candidate.
5. If **C and D both FAIL**: the hard bar is **not lowered**. A separate
   supervised-implementer policy/design decision is opened.

"C and D both fail → supervised policy" **only selects the next design branch**.
It does not itself authorize real-workspace execution and does not bypass the
existing M4/M5 authority graph.

## 4. Implementer and reviewer authority are independent

`qwen3.8-27b` is also added to the **future reviewer** qualification candidate
pool. Nevertheless:

- an implementer PASS gives **zero** reviewer authority;
- a reviewer PASS gives **zero** implementer authority;
- reviewer qualification uses its own role-capability policy, corpus and hard
  bar;
- evidence from Product Intelligence, B300 Forecast, subjective operator
  preference, or any other role may choose testing order but grants **zero**
  qualification credit.

ROLE / HARNESS / BACKEND / MODEL separation is preserved.

## 5. Alpha definition

The first meaningful Alpha is defined narrowly:

- one real, low-risk repository/project;
- one bounded implementation step;
- explicit real-workspace authority;
- deterministic verification;
- independent review;
- explicit human approval at the required boundary;
- mechanically proven final/cleanup state.

Alpha does **not** require first completing every future role, harness
plurality, dynamic routing, full multi-step autonomy, advanced stall
supervision, or a complete generalized autonomous-project framework.

**Existing frozen authority does not already permit this Alpha.** Reaching it
requires the separately authorized steps in the roadmap.

## 6. Control-plane / persistence closure rule

The roadmap's larger Project Contract / Step Contract / persistent-state
architecture is **not deleted or overruled** by this policy.

The closure principle: do not expand pre-Alpha implementation scope merely to
maximize completeness of a generalized control plane. Implement only the minimum
authority/state the accepted Alpha path needs, while preserving every frozen
dependency that is actually required.

If a frozen roadmap explicitly makes a component a prerequisite (for example the
M5A authority model that M5 consumes), **this policy alone does not remove that
prerequisite.** Changing a frozen dependency requires a separate, explicit
architecture decision.

## 7. Explicit non-authorizations

This document does not authorize: any live run; qualification of any candidate;
any addition to `CANDIDATE_MODEL_IDS`; any real-workspace write; A4; Stage 2; AR2
live; any change to a hard bar, evidence semantic, or role qualification policy;
or any removal of a frozen roadmap prerequisite.

## 8. DEC-SUP amendment (2026-10-14) — supervised implementer branch

> **Appended amendment. §1–§7 above are unchanged and still in force.** This
> section records a human/architect decision, DEC-SUP option A, taken on the
> proposal
> [ALPHA_P1A_DEC_SUP_DECISION_PROPOSAL.md](ALPHA_P1A_DEC_SUP_DECISION_PROPOSAL.md).

**What changes in §3.** §3 opened the supervised-implementer branch only after
C and D had both failed the frozen hard bar. DEC-SUP opens **one** supervised
branch now, **in parallel** with that sequence and without replacing it. §3's
autonomous sequencing (C next, then D, and the hard bar never lowered) is
otherwise unchanged.

**The supervised role.**

- Role `supervised_implementer` is distinct from the autonomous (Pi)
  implementer role. Its output is **untrusted proposed content only**, and it
  reaches a workspace only through the unchanged L2 chain: deterministic diff,
  exact human diff approval (H6), then the single 5F2C writer.
- Candidate `SUP-D` is bound to the exact model id `qwen3.8-27b`. `SUP-D` is
  **not** added to `CANDIDATE_MODEL_IDS`, carries **no** qualification credit
  in either direction, and is not Candidate D's autonomous qualification. A
  supervised result is never evidence for the §16 hard bar, and no
  autonomous-qualification record may reference it.
- Role, harness, backend and model separation (§4) is unchanged. A supervised
  PASS of any kind grants zero autonomous-implementer and zero reviewer
  authority.

**Item answers (proposal §6).** Items 2–7 and 9 adopt the recommended
options. Item 8 was **not decided**: the proposal offered it with no
recommended option, and the operator gave no separate answer.

| # | Decision |
|---|---|
| 2 | Role `supervised_implementer`; candidate `SUP-D` = `qwen3.8-27b`, outside `CANDIDATE_MODEL_IDS`, no credit |
| 3 | One in-scope, unredacted, cap-bounded file per request, announced before transmission; multi-file and repository-wide transmission stay forbidden |
| 4 | The Phase 5D2 bounded read runs **in-process**; a saved packet is never transmission authority |
| 5 | Plaintext HTTP requires an explicit acknowledgement opt-in for **every** provider, shipping `false`, worded as an acknowledgement and never as a security claim |
| 6 | A separate implementer-provenance record; AIDO-fixed rationale prose in the diff artifact, never model prose |
| 7 | Zero semantic retries and zero transport retries |
| 8 | **Not authorized.** No permission to modify `CLAUDE.md` was given. Its existing non-goal wording ("no model-backed implementer", "nothing else may call a model") is acknowledged as stale relative to the authorized offline supervised library. Updating `CLAUDE.md` requires a separate, explicit operator authorization |
| 9 | ALPHA-P1A is **offline and library-only**: no CLI command, no real client construction, no live request |

**Still not authorized:** any live Qwen 3.8 request; any real-source
transmission; any real-workspace execution; a CLI command for the supervised
implementer; a fixer; a review/fix loop; a fallback model; or provider
failover. The first live supervised pilot requires its own separate
authorization (proposal §7).

## 9. DEC-SUP-LIVE amendment (2026-10-15) — live supervised implementer authority

> **Appended amendment. §1–§8 above are unchanged and still in force**,
> including every DEC-SUP item answer in §8. This section does not retroactively
> alter any P1A decision. It records the operator's decisions D-1 to D-10 on
> [PHASE_ALPHA_P1B_LIVE_IMPLEMENTER_AUTHORITY_DESIGN.md](PHASE_ALPHA_P1B_LIVE_IMPLEMENTER_AUTHORITY_DESIGN.md)
> (§11 there is authoritative).

**What it authorizes.** The two ALPHA-P1B commands,
`l2-supervised-implementer-prepare` and `l2-supervised-implementer-run`, as
designed, **implemented and tested offline only**. That narrows §8's "Still not
authorized" item "a CLI command for the supervised implementer" to exactly these
two commands. §8 item 8 (`CLAUDE.md`) is now answered by D-1 for the P1B entry
point only: a narrow `CLAUDE.md` update that distinguishes the supervised,
proposal-only implementer from the still-absent autonomous one.

**Decisions.**

| # | Decision |
|---|---|
| D-1 | Narrow `CLAUDE.md` update for the supervised entry point; no unrelated operating rule changes |
| D-2 | The live path uses the existing `litellm` provider contract only |
| D-3 | It reads the existing `AIDO_LITELLM_*` environment family only |
| D-4 | An explicitly configured wait deadline is required; there is no default |
| D-5 | The request and an accepted response are retained as local evidence; no secret or authorization header is ever retained |
| D-6 | Workspace and source state must be independently verified by AIDO at the live consumption boundary; an operator's clean-clone claim alone is insufficient |
| D-7 | A per-run authorization expires 60 minutes after it is prepared |
| D-8 | The maximum buffered response is 16 MiB, a transport safety limit and not a product token budget |
| D-9 | Structured output is disabled for the initial pilot until its exact supported mode is established and separately authorized; the strict local response contract is always enforced |
| D-10 | The pilot repository, clone and file are selected by a separate live-pilot authorization |

**Unchanged.** `SUP-D` = `qwen3.8-27b` stays outside `CANDIDATE_MODEL_IDS` and
earns no qualification credit, in either direction. §3's frozen C → D
autonomous sequencing, every hard bar, and every historical candidate record
are unchanged. Nothing here implies that Qwen 3.8 is qualified for any role.

**Still not authorized:** any live model request; any real source
transmission; any real-workspace access by the live commands; any H6 approval,
write, verification, commit or push following a supervised proposal; an
autonomous model-backed implementer; a fixer; a review/fix loop; a fallback
model; provider failover; a live `vllm` provider; structured output on the live
path. The first live supervised run needs a separate AUTH-PILOT decision (D-10)
**and** a human-completed per-run consent.

## 10. ALPHA-2B amendment (2026-11-10) — one human-supervised bounded correction round

> **Appended amendment. §1–§9 above are unchanged and still in force**,
> including every DEC-SUP (§8) and DEC-SUP-LIVE (§9) decision, except for the
> three narrow, Alpha 2B-specific exceptions recorded here. It records the
> Product Owner's acceptance of ALPHA-2B-D1 Option C, at baseline
> `0ebd9f65034686c4fdc05b39713cd315e0a39b87`, and its decisions PO-1 to PO-3.
> Implementation: ALPHA-2B-T1 (`docs/ALPHA_2A_TASK_COORDINATOR.md` §9),
> implemented and tested offline only.

| # | Decision | What it narrows |
|---|---|---|
| PO-1 | Exactly **one** human-initiated correction round after an eligible round-1 result: a valid `changes_requested` review packet, or verification exit 2 with a valid `verification-failed` report and a trusted workspace. A reviewer verdict may make the round available; it never authorizes a model call, a file modification or a human approval. | §8's and §9's "Still not authorized: … a fixer; a review/fix loop", for this one round only |
| PO-2 | The supervised implementer request may carry one optional, bounded `correction` data object: the previous approved diff, AIDO-observed verification facts and the reviewer's findings, labelled untrusted data, never instructions or authority. Absent, the request is byte-identical to Alpha 2A. Round 2 needs a NEW, independently consented, single-use authorization; reusing the original is forbidden. | DEC-SUP item 3 / the P1A request contract (one file per request still holds: the correction describes the same one file) |
| PO-3 | The human operator may restore the one target file to its original Git baseline between rounds. AIDO never restores. AIDO preserves the round-1 evidence, explains that `git restore` discards uncommitted changes to the target, and independently verifies the clean workspace, original HEAD and original source bytes before preparing the next authorization. | the writer's "no rollback / restore" rules, which stay AIDO-scoped |

**Unchanged.** No autonomous approval, consent or write; no automatic retry
after a completed verdict; no third implementer round; DEC-SUP item 7 (zero
semantic and transport retries per authorization) still holds, because round
2 is a separately consented request, not a retry; one HTTP request per
authorization; the P1B ledger alone decides single use; the authorization,
writer, verifier, reviewer and RS1 contracts are unchanged; `SUP-D` earns no
qualification credit. No automatic Git write, commit, push, branch, reset,
stash, clone or deployment is authorized.

**Still not authorized:** a fixer that runs without a human decision; any
review/fix loop beyond the one round; patch generation by AIDO from findings;
an AIDO-performed restore; a second reviewer or fallback model; any live
correction round, which needs its own separately authorized live acceptance.


## 11. P0-UX amendment (D-2′) — interactive approval and consent

> **Appended amendment. §1–§10 above are unchanged and still in force,**
> except for the narrow exceptions recorded here.
>
> It records the Product Owner's acceptance of D-2′ (P0-UX1-FU1), subject to
> the H2 rule that the operator independently types the expected endpoint, at
> baseline `dc2222d2cebdf504a0362f7e7fb8e5457ab35090`.
>
> Implementation: P0-UX1-T1 (`docs/ALPHA_2A_TASK_COORDINATOR.md` §10). It is
> implemented and tested offline only.

| # | Decision | What it narrows |
|---|---|---|
| PO-UX-1 | The per-run consent may be made interactively at `task-approve` (D-2′).<br><br>**What the human does.** The human types `approve`, then the endpoint they expect as `scheme://host:port`. AIDO never displays it, prefills it, or derives it from the environment. `task-approve` reads exactly one environment value, `AIDO_LITELLM_BASE_URL`. It never reads the key and never displays the URL. It compares the typed value with P1B's own `check_live_endpoint`, and a mismatch records nothing.<br><br>**What AIDO serializes.** Only after every confirmation succeeds, and only inside `task-continue`, AIDO serializes the consent block:<br>- `consented_by`: the observed local account, not an authenticated identity;<br>- `consented_at`: AIDO's clock at the decision;<br>- `source: "manual"`;<br>- `binding_sha256`: from the bound section displayed, replacing the human echo;<br>- `consent_text`: the fixed phrase;<br>- the human-typed endpoint;<br>- `plaintext_acknowledgement`: if and only if it was separately confirmed. | §9 (P1B design §11): "human-completed consent", the typed consent phrase and the echoed binding digest. The endpoint stays typed by the human (A-2 unchanged). |
| PO-UX-2 | H2 needs separate explicit confirmations, in order:<br>- the consent decision, made on a disclosure of provider, model, the one file's path, size, digest and HEAD, the request's contents (including round-2 correction data), the request digest and the expiry;<br>- the typed endpoint;<br>- `transmit`, after the resolved destination and TLS status are shown;<br>- for `http`, `plaintext`, under a `NOT TLS-ENCRYPTED` banner.<br><br>Cancelling any of them records nothing. Transmission still happens only in `task-continue --transmit-approved-source --real-implementer`. | — |
| PO-UX-3 | Plan (H2 in DEC-SUP numbering, H1 in the coordinator) and diff (H6 / H3) approvals may be decided the same way. AIDO serializes `approved_by` (the observed account), `approved_at` (AIDO's clock), the fixed `approval_text` and `source: "manual"`.<br><br>`reject` is a recorded decision. It ends the task in round 1, or the correction round in round 2. Cancel records nothing. | D-2 ("approval stays a human file edit") and the docstring sentence "the orchestrator does not write this block" |

**Unchanged:**
- every strict parser, `Literal` and phrase constant;
- P1B's single environment read at run, and its run-time comparison of the
  endpoint with the consented one, which refuses before consumption;
- the 60-minute TTL and the `consented_at` window;
- single use, decided by the ledger;
- one request per authorization;
- `allow_insecure_http`;
- every PO-1 to PO-3 rule. Round 2 needs its own fresh authorization and its
  own decisions;
- the manual file-edit path;
- each stage's `task-continue` flags.

Decision records are write-once. They are bound to the run, the config, the
round, the stage and the exact draft bytes displayed, and they are
re-validated before any consequential action. A stale, mismatched, replayed
or unreadable record fails closed.

**Not claimed:**
- that the account name identifies a person;
- that a TTY proves a human is present;
- that a same-account process cannot forge a decision (A-19).


## 12. P0-RECOVERY-T2 amendment (2026-11-18) — supervised implementer reply envelope

> **Appended, prospective amendment. §1–§11 above are unchanged and still in
> force,** except for the narrow output-format exception recorded here. It
> records the Product Owner's approval, given with the P0-RECOVERY-T2 task at
> baseline `c6e992c4c4989118cabd0ebcd3e2e28b2df31e5d`, after the P0-RECOVERY-T1
> diagnosis. A1 was rejected as `post_image_unreachable`, but its exact cause
> is unknown because the rejected response content was not retained. A2
> produced an applicable diff containing a missing closing quote. The
> JSON-escaped full-file envelope is a plausible contributor, not a confirmed
> common root cause. Restoring the missing quote in A2 allowed its logic to
> pass the independent tests.
>
> Implementation: P0-RECOVERY-T2
> ([PHASE_ALPHA_P1B_SUPERVISED_IMPLEMENTER_LIVE.md](PHASE_ALPHA_P1B_SUPERVISED_IMPLEMENTER_LIVE.md)
> §"Reply envelope"). It is implemented and tested offline only.
>
> It rewrites no historical result: the A1/A2 runs, every qualification record
> and every earlier decision keep their recorded meaning.

| # | Decision | What it narrows |
|---|---|---|
| REC-1 | The supervised implementer's reply may use one of **exactly two** envelopes, chosen only by the project config field `supervised_implementer.output_envelope`. The match is exact and case-sensitive.<br>- `json_content_text` (default when absent) is the accepted one-key JSON object.<br>- `delimited_file` (opt-in) is the complete file as plain text between two fixed AIDO marker lines.<br><br>Both are strictly parsed and **rejected, never repaired**. The delimited parser trims, normalizes and appends nothing inside the markers. It tolerates whitespace only outside them, as the JSON parser does around its object.<br><br>The extracted text must end in the target's own uniform line ending, so an LF file needs its final LF. `delimited_file` cannot be combined with `structured_output`. A marker already present in the request refuses the run before anything is sent. | the DEC-SUP / P1A output contract ("exactly `{"content_text": ...}`") |
| REC-2 | PO-2's guarantee ("absent, the request is byte-identical to Alpha 2A") applies to the **default** `json_content_text` envelope. In that mode the JSON-mode instructions, the golden request digests and the default project-config serialization are unchanged. So the P1B project-config digest, and every authorization binding derived from it, is unchanged too.<br><br>The `delimited_file` envelope is explicitly identified and separately authorized:<br>- by the project config;<br>- through the existing H2 binding, since both `project_config_sha256` and `request_sha256` cover it;<br>- by the H2 display and the run banner, which name it;<br>- by the provenance, which records it. | §10 PO-2 (scope clarification only) |
| REC-3 | Evidence change is the smallest truthful one. Both provenance records gain one field, `output_envelope`: offline v1 at top level, and live v2 under `aido_requested`. The field is serialized **only** when it is not the default, so a default-mode record is byte-identical to its pre-amendment form, and an absent field means `json_content_text`.<br><br>No schema version is bumped. The run-outcome record is unchanged. A rejected reply is still recorded by digest and length only, with its failure category. | DEC-SUP item 6 / D-5 records |

**Unchanged:**
- `SUP-D` = `qwen3.8-27b` and its zero qualification credit;
- one request per authorization;
- zero semantic and transport retries, and no fallback;
- no token cap by default;
- D-9: no structured output on the live path;
- `SupervisedImplementerOutput`, the 5E3 diff generator, the post-image reachability proof, the 5F2C writer and every human approval (H1, H2, H3, and round 2's own);
- the ledger, the TTL and every PO-1 to PO-3 and PO-UX rule.

**Still not authorized:** any live request, including a smoke test; a new P0-UX3 run; a new model candidate or model substitution; retries, fallback or automatic code repair; output normalization; a third envelope; a CLI option for the envelope; structured output on the live path.


## 13. P0-MODEL-1 amendment (2026-11-23) — a second supervised candidate and explicit reviewer choice

> **Appended, prospective amendment. §1–§12 above are unchanged and still in
> force,** except for the narrow identity exception recorded here. It records
> the Product Owner's P0-MODEL-1 assignment at baseline
> `55239e1ac035e0c280ed309a6b55bace4f413d4f`. That assignment asked for
> MiniMax M3 as a separately identified implementer candidate and a separately
> selectable reviewer, with no automatic fallback or substitution.
>
> Implementation:
> [PHASE_ALPHA_P1B_SUPERVISED_IMPLEMENTER_LIVE.md](PHASE_ALPHA_P1B_SUPERVISED_IMPLEMENTER_LIVE.md)
> §10, with the handoff in [P0_MODEL_1_HANDOFF.md](P0_MODEL_1_HANDOFF.md). It is
> implemented and tested offline only.
>
> It rewrites no historical result. §2's autonomous candidate table, every
> qualification record and every earlier run keep their recorded meaning.

| # | Decision | What it narrows |
|---|---|---|
| MOD-1 | The supervised candidate registry is **append-only**. It now holds `SUP-D` = `qwen3.8-27b` (unchanged) and `SUP-M3` = `minimax-m3` (exact served id, matched exactly and case-sensitively).<br><br>`SUP-M3`:<br>- is outside `CANDIDATE_MODEL_IDS`;<br>- earns no qualification credit in either direction;<br>- is never an alias, substitute or fallback for `SUP-D`. | §8 item 2 and §9 "Unchanged" (`SUP-D` as the only supervised candidate) |
| MOD-2 | A project selects exactly one candidate by naming both `candidate` and `model` in its own `supervised_implementer` block. A mixed pair is refused.<br><br>The pair is bound at H2, through `project_config_sha256`, the bound `candidate`/`model` and `request_sha256`, and it is the `model` the one request carries.<br><br>Every strict record (authorization, offline and live provenance) refuses a mixed pair. A reply naming another model is rejected as `model_substitution`. | — |
| MOD-3 | The reviewer may be explicitly configured as `minimax-m3` through the existing `controlled_review.model`. Nothing about the reviewer contract changes, including its strict parser, RS1 and egress authority. `gpt-oss-20b` stays the operational default until role evidence supports a change. | — |

**Unchanged:**
- every DEC-SUP, DEC-SUP-LIVE, PO, PO-UX and REC decision;
- the `litellm`-only live provider (D-2);
- D-9: no structured output on the live path;
- one request per authorization, with zero semantic and transport retries;
- no token cap by default;
- the ledger and the TTL;
- every human approval;
- every schema version.

A `SUP-D` config, request or record serializes byte-identically.

**Not claimed:**
- that `minimax-m3` is qualified for any role;
- that listing an alias proves the backend's weights, quantization or
  reasoning configuration.

**Still not authorized:**
- any live request with either model;
- using one model as both implementer and reviewer on an initial acceptance
  task;
- automatic model selection, fallback, failover or substitution;
- a CLI model option;
- streaming;
- any change to LiteLLM, Run:AI or cluster settings.


## 14. P0-UX-H2-SIMPLE amendment (2026-11-24) — one-confirmation H2 consent

> **Appended, prospective amendment. §1–§13 above are unchanged and still in
> force,** except for the narrow, opt-in H2 exception recorded here. It records
> the Product Owner's P0-UX-H2-SIMPLE assignment at baseline
> `7c63544f7e33a3a392095a4bfab695974c0af790`, which amends DEC-SUP-LIVE A-2
> and PO-UX-1/PO-UX-2 for projects that pin their implementer destination.
>
> Implementation: `docs/ALPHA_2A_TASK_COORDINATOR.md` §11. It is implemented
> and tested offline only.
>
> It rewrites no historical result: every earlier decision record, consent,
> run and evidence file keeps its recorded meaning and its typed contract.

| # | Decision | What it narrows |
|---|---|---|
| H2S-1 | A project may pin its implementer destination in trusted project config as `supervised_implementer.endpoint` (scheme, host, explicit port, base path), in the same representation as `controlled_review.endpoint`. It is an **authorization**, not a connection setting: the base URL still comes only from `AIDO_LITELLM_BASE_URL`. A pinned `http` destination requires `allow_insecure_http: true`; the live gate refuses the mismatch (`endpoint_plaintext_not_permitted`). The pin is bound into every authorization through `project_config_sha256`. Absent, the config serializes byte-identically to its pre-amendment form. | P1B's "no endpoint field" rule for the supervised implementer block |
| H2S-2 | **Presence of the pin is the opt-in.** For a run whose pinned config carries it, H2 is **one** informed decision. Before showing anything, `task-approve` reads exactly `AIDO_LITELLM_BASE_URL` (never the key) and requires it to resolve, by P1B's `check_live_endpoint` and the reviewer's accepted egress comparison, to exactly the pinned scheme, host, effective port and path `<base_path>/chat/completions`. A mismatch refuses with nothing shown or recorded, and the URL is never echoed. The screen then shows the complete destination, its environment match, its TLS state (with a `NOT TLS-ENCRYPTED` banner for `http`), the candidate, model, the one file with its size, digest and HEAD, what the one request carries (including round-2 correction data), the request digest and the one-time authorization's expiry. The human types `approve` once, which consents to that whole disclosed transmission including a displayed plaintext risk, or `reject`. Anything else cancels and records nothing. The environment is checked again before the decision is recorded. | DEC-SUP-LIVE A-2 and PO-UX-1 ("the human types the endpoint; AIDO never displays it") and PO-UX-2 (separate `transmit` and `plaintext` confirmations), for pinned projects only |
| H2S-3 | **Truthful audit.** The write-once decision record carries `confirmation: "single_approval"`, the pinned destination with `endpoint_source: "project_config.supervised_implementer.endpoint"`, `transport_tls`, `endpoint_matched_environment: true`, and the exact screen shown with its SHA-256. It claims no separately typed `transmit`, `plaintext` or endpoint. At `task-continue`, AIDO serializes the unchanged P1B consent block from that record: the pinned endpoint, the fixed consent phrase and, for `http`, the fixed plaintext acknowledgement phrase, which is P1B's schema representation of the risk the screen showed and the one approval accepted. The decision record, not the consent block, is the audit of how consent was given. | PO-UX-1's "plaintext_acknowledgement: if and only if it was separately confirmed", for pinned projects only |
| H2S-4 | **Transmission stays separate and re-checked.** `task-approve` sends nothing. Only `task-continue --transmit-approved-source --real-implementer` sends, and P1B's run checks the environment against the pinned destination in full (`endpoint_not_authorized`), in addition to its unchanged comparison with the consented scheme, host and port, before anything is consumed or sent. | — |

**The mode belongs to the run's pinned config, never to a record.** A run
started under a config without the pin keeps the typed contract (PO-UX-1/2)
from start to end; a typed record is refused in a pinned run and a
single-approval record in an unpinned one. A changed config refuses every later
step, as before.

**Unchanged:**
- every DEC-SUP, DEC-SUP-LIVE, PO, PO-UX, REC and MOD decision for projects
  without the pin, including the typed endpoint and the separate `transmit`
  and `plaintext` confirmations;
- H1 and H3 as separate human decisions, and round 2's own H2 and H3;
- every strict parser, phrase constant and schema version, including
  `supervised-implementer-authorization.v1` and `aido-task-decision.v1`;
- the 60-minute TTL, the `consented_at` window, single use by the ledger, one
  request per authorization with zero semantic and transport retries;
- `SUP-D` and `SUP-M3`, model selection, generation parameters, transport
  retry behaviour and every reviewer rule;
- the manual file-edit path. In a pinned project a hand-edited consent is still
  accepted, and P1B still requires the environment to match the pin.

**Not claimed:**
- that the account name identifies a person, that a TTY proves a human is
  present, or that a same-account process cannot forge a decision (A-19);
- that the destination host is authenticated over `http`, or that DNS,
  routing or name resolution is observed: the host is authorized as text;
- that a pinned config makes a destination secure, private or approved.

**Still not authorized:** automatic or inferred consent; deriving the
authorized destination from the environment value being checked (including
writing the pin from `task-doctor` or at run time); a fallback to another
destination or to weaker checks; any live request or real source transmission
as part of this amendment.

## 15. P0-STABILIZATION-FINAL amendment (2026-11-24) — verification evidence and correction paths

> **Appended, prospective amendment. §1–§14 above are unchanged and still in
> force.** It records the Product Owner's P0-STABILIZATION-FINAL assignment at
> baseline `76f6ccb54df27257caa8240dbc74ac0ba84b7bc3`, which authorizes the
> implementation and offline testing of FU-A and FU-B observed in
> P0-M3-LIVE-1 round 2.
>
> Implementation: `docs/ALPHA_2A_TASK_COORDINATOR.md` §12. It is implemented
> and tested offline only.
>
> It rewrites no historical result. P0-M3-LIVE-1 stays `round2_review_failed`,
> its empty exit-4 record stays what it is, and no earlier correction request,
> authorization or packet is reinterpreted.

| # | Decision | What it narrows |
|---|---|---|
| STB-1 | **Verification evidence is independent of the reviewer's outcome.** Once the verifier returns `verified`, `l2-review-approved-file-edit` keeps the verifier's own report object and, if the reviewer stage then fails (exit 4), prints that report on stdout with the serializer exit 2 and 3 use. stdout is a review packet on exit 0 only, and the verification-result report on exit 2, 3 and 4. A stderr line states that the report is not a review packet. The report is never rebuilt from an exception message or a later run. | The 5F2E/RS1 statement that exit 4 emits nothing on stdout. It still emits **no packet** |
| STB-2 | **Ordering and exit semantics are unchanged.** The report is handed over before the reviewer environment is read, so no credential exists at that point. Exit codes, the terminal stall, the RS1 attempt bounds, strict parsing, correction eligibility (exit 0 `changes_requested` or exit 2 only) and every coordinator stage and action are unchanged. A passed verification is never presented as a passed review. | — |
| STB-3 | **The coordinator says whether an exit-4 record is attributable**, from recorded files only: it follows the round's successful write (round 2: and its integrity record matches), parses, says `verified`, names the round's frozen diff approval and target, matches the written post-image size and re-established the workspace state. This is display only and grants nothing. | — |
| STB-4 | **The correction copy also removes configured local paths.** Besides the workspace path, the round-2 transmission copy replaces the directories of the configured verification executable and of drive-absolute verification arguments (outside the workspace) and the `X:\Users\<account>` root of those paths. All of these come from trusted project config only. They are replaced in backslash, forward-slash and doubled-backslash spellings, case-insensitively, and only directories are replaced. P1B refuses a copy that still names one (`correction_contains_local_path`). The copy's schema is `supervised-implementer-correction.v2`. | ALPHA-2B-T1's "workspace-path spellings replaced" rule, widened |
| STB-5 | **No silent reuse.** The prepare and the run boundary derive the copy from the same pinned config. A round-2 authorization prepared under the earlier derivation binds a different `request_sha256`; P1B refuses it as `authorization_mismatch` before consumption, nothing is sent, and fresh preparation and consent are required. `40-correction.json` pins the raw evidence and stays valid. | — |

**Recommended pilot configuration (not a default).** For the next supervised
Personal Alpha pilot in a newly authorized disposable project:

- implementer `SUP-M3` / `minimax-m3` over `litellm`, with
  `output_envelope: delimited_file`;
- reviewer `gpt-oss-20b` over `litellm`;
- `supervised_implementer.endpoint` pinned, which gives one-confirmation H2
  (§14).

Nothing changes a default. `SUP-D` / `qwen3.8-27b` and every model-selection
rule stay as they are, and there is no fallback model. The Qwen 3.8
non-streaming ~300 s cutoff remains a separate operational backlog item.

**Not claimed:**
- that the transmitted correction is secret-free or free of every local path.
  Paths the config does not name and that sit outside a named profile root
  pass through: other drives, 8.3 short names, UNC paths, bare account names;
- that the reviewer request is path-scrubbed beyond its accepted 5F2E rules;
- that the verification report carries digests. It states that identities
  matched (5F2D).

**Still not authorized:** reconstructing a lost historical report; re-running
or re-reviewing P0-M3-LIVE-1; a general data-loss-prevention framework;
environment-derived redaction; any live request as part of this amendment.

## 16. P0-CLOSURE release record (2026-11-30) — narrow release exception

> **Appended record. §1–§15 are unchanged.** It records the Product Owner's
> P0-CLOSURE release decision. It rewrites no historical result.

- **Decision.** The PO explicitly approved promoting the stabilized runtime at
  `55c4d63f18c9fd4baf86f55cdf5ce1cb53df6fc8` to the official AIDO
  installation, after ChatGPT's independent evidence review. That review covered:
  - 127/127 manifest entries;
  - both approved diffs reconstructed;
  - the final Cron implementation passing all 22 frozen tests;
  - 458 installed-package regression tests;
  - real single-confirmation H2, real FU-A and real FU-B;
  - the real MiniMax M3 bounded correction.
- **Narrow release exception.** The P0-FINAL-RELEASE reviewer stage failed with
  `review_output_budget_exhausted` (gpt-oss-20b). That run
  `20261125T182640Z-041d8603` **remains terminal and PARTIAL with no valid review
  packet**. The exception says only that this reviewer failure does not block
  promotion of the independently accepted stabilization improvements. It does
  **not** claim that all eight original release criteria passed. The historical
  reviewer run was not retried.
- **Promotion performed (2026-11-30).** The previous official runtime
  (55239e1) was preserved by rename as `AIDO\venv-backup-55239e1`. A fresh
  install at 55c4d63 passed the installer `check`, and its package files are
  byte-identical to the accepted candidate `venv-release1-55c4d63`. No inference
  request was made, and the regression suite was not repeated. Evidence and the
  rollback commands are in the operator area report `AIDO-p0closure\REPORT.md`.
- **Milestone.** The supervised single-file Personal Alpha milestone is
  **closed**.
- **Active limitation.** Reviewer reliability remains an active product
  limitation.

## 17. DEC-AGENT-1 (PROPOSED, 2026-11-30; APPROVED by the PO 2026-11-30) — one supervised multi-file agent session

> **Approval record (2026-11-30).** The Product Owner approved, in writing in
> the P1-AGENT-1 session ("Approve all, run pilot"):
> 1. DEC-AGENT-1, AG-1 to AG-6 below, as written;
> 2. the pilot task and scope: the coupon task, editable `shop/pricing.py` and
>    `shop/receipt.py`, and the one `tests` command profile;
> 3. transmission of the disposable pilot repository's tracked files to
>    `minimax-m3` (implementer) and `gpt-oss-20b` (reviewer) at the configured
>    LiteLLM endpoint over **plaintext HTTP** (not TLS-encrypted);
> 4. `reasoning_effort: low` for the `gpt-oss-20b` reviewer.
>
> **Item 4 superseded (2026-12-01).** In pilot run `20261130T203134Z-44834498`
> the LiteLLM proxy rejected `reasoning_effort` for `gpt-oss-20b` (HTTP 400
> `UnsupportedParamsError`); the review was recorded as `provider_error`,
> terminal, with no retry or fallback. The PO chose to re-run the pilot as a
> fresh session with the reviewer's `supports_reasoning_effort: false` (no
> `reasoning_effort` sent, as in the PO's own Pi entry).
>
> The approval covers this pilot's disposable repository only. The "still not
> authorized" list below is unchanged. CLAUDE.md was not edited; a CLAUDE.md
> sync still needs its own explicit authorization. The session-level approval
> itself is still typed by the PO at `agent-approve`, and acceptance at
> `agent-accept`.

> **PROPOSED prospective amendment. NOT IN FORCE until the Product Owner
> approves it in writing.** §1–§16 are unchanged. The P1-AGENT-1 assignment
> authorized offline implementation and testing only. This amendment is what a
> **live** agent session needs, because several standing contracts (CLAUDE.md
> "current non-goals" and the per-command "do not add" lists) were written for
> the single-file pipeline and would otherwise forbid it. It does not edit
> CLAUDE.md; a CLAUDE.md sync needs its own explicit authorization.

Each standing rule below keeps its purpose. The amendment admits one new,
separately gated path, `agent-start` / `agent-approve` / `agent-run` /
`agent-accept`, and leaves every existing command unchanged.

| # | Standing rule | Its purpose | Smallest amendment |
|---|---|---|---|
| AG-1 | No autonomous model-backed implementer; no agent logic beyond the reviewer role | No model acting without a human-bounded scope | Admit ONE supervised agent session. Its scope is fixed by one human approval of a written plan: task, repository HEAD, exact editable files, fixed command argv list, models, endpoint, budgets and correction bound. It ends at a mandatory human acceptance. The agent loop is the operator's own Pi harness, not AIDO code |
| AG-2 | Writer: one file, `modify` only | No unreviewed, multi-file or out-of-scope writes | The agent writes only an AIDO-owned disposable copy, so the real repository is untouched while the agent works. Accepting writes the exact accepted post-images of the editable files. Each is bound to its pre-image SHA-256 and to an unchanged, wholly clean HEAD. Still no create, delete, rename or Git write |
| AG-3 | No command engine; one verification command; no multiple command profiles | No model-chosen command or shell | The agent may run only named profiles of fixed absolute argv from the approved plan, with no shell, no arguments the model can add, a minimal environment, a timeout and an output cap. It runs them in the disposable copy. Controlled invocation, not a sandbox |
| AG-4 | No fixer / review-fix loop (except ALPHA-2B's one human round) | No unbounded self-repair | Allow up to `correction.max_rounds` (≤ 3) correction rounds inside the approved session. They trigger only on AIDO's own failed verification, are fed only AIDO-observed facts, and need no per-round human approval. A stall, deadline, provider error or scope violation is terminal |
| AG-5 | The reviewer sends only one diff; the reviewer client is AIDO's | Minimal source disclosure | The approved plan discloses that both models may read the tracked files of the disposable copy read-only (the reviewer optionally, `tools: none`). The reviewer runs through the same Pi harness, with streaming, read-only tools and an explicit reasoning level. Its final reply is still parsed by the **unchanged** strict `ModelReviewResult` parser: rejected, never repaired. At most 2 attempts: the second only after a completed-but-unusable reply, never after a stall |
| AG-6 | Model calls only behind four gated commands | No ambient model access | Add `agent-run`. It needs a recorded, plan-bound approval (60-min TTL, consumed once by an exclusive create), both `--transmit-approved-source` and `--real-agent`, and `AIDO_LITELLM_BASE_URL` matching the configured endpoint authority, both at approval and at run time |

**Not claimed:**
- that the guard extension, Pi or the launched commands are a sandbox. The guard
  is an in-process policy layer that also records an audit log. AIDO's
  post-session scope check (against the baseline manifest) and its own
  verification are the authority;
- that AIDO's deadline stops backend inference;
- that the material sent is secret-free.

**Still not authorized:** an agent session against a real AMAX or production
repository; file creation, deletion or rename; Git writes; automatic acceptance;
a fallback or second implementer model; unlimited rounds; a shell tool.

## 18. DEC-AGENT-2 (PROPOSED, 2026-12-02; APPROVED by the PO 2026-12-02) — reviewer-only session on a verified candidate

> **Approval record (2026-12-02).** The Product Owner approved, in writing in
> the P1-AGENT-2 session ("Approve all three"):
> 1. DEC-AGENT-2, AG-7 to AG-10 below, as written;
> 2. live acceptance A: a reviewer-only session on P1-AGENT-1 Run 3 with
>    `qwen3.8-27b` as reviewer (the implementer is not invoked), transmitting
>    the run's task, complete diff and fresh verification output, with
>    read-only access to the fresh candidate copy, to the configured LiteLLM
>    endpoint over **plaintext HTTP** (not TLS-encrypted);
> 3. live acceptance B: the stock-reservations task on the disposable
>    `pilot-b` repository (editable `inventory/errors.py`, `inventory/store.py`,
>    `inventory/report.py`; the one `tests` command profile; up to 2
>    correction rounds), transmitting its tracked files to `qwen3.8-27b`
>    (implementer) and `minimax-m3` (reviewer) at the same endpoint over
>    plaintext HTTP.
>
> Each live run still needs the PO's own interactive approval at the terminal
> (`approve`, `transmit`, `plaintext`) and, for B, the PO's own acceptance
> decision. §1–§17 are unchanged, including DEC-AGENT-1 and its approval
> record. CLAUDE.md is not edited; a CLAUDE.md sync needs its own explicit
> authorization.

DEC-AGENT-1 admits ONE model-calling agent command, `agent-run`, and places the
independent review inside the approved session (AG-5, AG-6). P1-AGENT-2 F-3
needs a review of an existing, verified candidate **without** invoking the
implementer again. That is a new model-calling command, so it needs this
amendment. Everything else in P1-AGENT-2 (R-1, R-2, R-3, F-4, F-5, the Qwen
`thinking_format`) tightens existing behaviour inside DEC-AGENT-1 and needs no
contract change.

| # | Standing rule | Its purpose | Smallest amendment |
|---|---|---|---|
| AG-7 | Model calls only behind the gated commands; the review belongs to the approved session (AG-5/AG-6) | No ambient model access; no source sent without a bound human approval | Add `agent-review-start` (offline plan), `agent-review-approve` (one fresh interactive approval: `approve`, `transmit`, and `plaintext` for http) and `agent-review-run` (`--transmit-approved-source --real-agent`). The review plan is bound by SHA-256 to the run's exact task, plan, config, result, baseline manifest, candidate pre/post-images, complete diff and verification record. The approval has a 60-min TTL and is consumed once by an exclusive create. The base URL must match the endpoint authority at approval and at run |
| AG-8 | A verification result is evidence only for what was verified | No inherited verification | Before anything is sent, `agent-review-run` rebuilds a fresh disposable copy from the run's baseline plus the candidate post-images, runs the run's own approved verification argv there (controlled invocation, not a sandbox), and checks that no tracked file changed. Anything else transmits nothing. A changed candidate refuses: it never inherits an earlier verification or review |
| AG-9 | A human decision is final and is never rewritten | Historical integrity | A review-only session writes only under `<run>/reviews/<id>/`; the run's result, original review, acceptance decision and apply records are never modified. For a run awaiting acceptance, a valid review-only result is shown and bound (by digest) at `agent-accept`. For a decided run it is **advisory evidence only** |
| AG-10 | Reviewer independence (AG-5) | The review must come from a different model | The reviewer must differ from the run's implementer (re-validated). It may equal an earlier reviewer (a second opinion). Prior reviews are never sent to it. The unchanged strict `ModelReviewResult` parser, at most 2 attempts and "a stall is terminal" apply unchanged |

**Not claimed:** that the re-verification, the guard or Pi is a sandbox; that
AIDO's deadline stops backend inference; that the material sent is
secret-free; that a review-only result changes a recorded decision.

**Still not authorized:** everything in §17's list; re-running the implementer
from a review session; a review of an unverified or changed candidate;
automatic acceptance from any review verdict; a fallback reviewer.

## 19. DEC-AGENT-3 (PROPOSED, 2026-12-03; APPROVED by the PO 2026-12-04) — daily development workflow

> **Approval record (2026-12-04).** The Product Owner approved, in writing in
> the P1-DAILY-1 session ("Approve both"), the one-decision request at the end
> of this section:
> 1. DEC-AGENT-3, AG-11 to AG-14 below, as written;
> 2. the P1-DAILY-1 pilot on the disposable synthetic `ledger` repository, with
>    the scope and transmission described in the approval request below.
>
> Each live run still needs the PO's own interactive approval at the terminal
> (`approve`, `transmit`, and `plaintext` for http) and the PO's own
> acceptance decision. Commit, push and promotion of this implementation are
> **not** part of this approval and need their own PO decision.

> **Prospective amendment.** §1–§18 are unchanged, including DEC-AGENT-1,
> DEC-AGENT-2 and their approval records. The P1-DAILY-1 assignment authorized
> offline implementation and testing; this amendment is what a **live** daily
> session needs. It amends AG-2, AG-3, AG-4 and AG-6 only for configs that opt
> in with the new schema `aido-agent-session-config.v2`. A `v1` config keeps
> exactly the DEC-AGENT-1/2 behaviour, and a `v1` file that uses any new field
> is refused. CLAUDE.md is not edited; a CLAUDE.md sync needs its own explicit
> authorization. Released run records are not rewritten: a modify-only result
> serializes as before, and the P1-AGENT-2-era acceptance decisions still
> recompute to their recorded subject digests.

| # | Amends | Its purpose | Smallest amendment |
|---|---|---|---|
| AG-11 | AG-2 (no create) | No unreviewed or out-of-scope writes; no silent overwrite | A `v2` plan may name a **create scope** (`create.paths`: `dir/` or an exact repo-relative path; no `..`, no absolute path, no `.git`, no cache location; at most `max_files` (default 20, ≤ 200) new files of at most `max_file_bytes` (default 512 KiB) each). The plan shows it and the human approves it with the rest of the plan. A new file is a candidate change only if it is (a) inside the create scope, (b) absent from the baseline's tracked files, and (c) written by the implementer's own write/edit tool according to the guard audit. Such a file that is not UTF-8 or exceeds the byte or count limit is a scope violation, which fails the session (terminal, as before). Every other new file (for example one a command generated) is reported as `generated_in_create_scope` or untracked and is **never applied**. Verification, every review and acceptance see the same candidate, including created files and their complete `/dev/null` diffs. Acceptance creates each file exclusively (`O_EXCL`), after the unchanged clean-HEAD and pre-image checks, and refuses (writing nothing) if any target already exists, even an ignored file, or if any parent is not a plain directory. It creates missing directories and records them. A failure part-way is recorded truthfully as `apply_partial`, with what was applied, the reason and any leftover. Still no delete, rename, mode change, Git add or any Git write: new files are left untracked |
| AG-12 | AG-3 (no arguments the model can add) | No model-chosen program, shell or flag | A command profile may declare `parameters` of exactly one fixed kind: `pytest_node` (paths or node ids under configured prefixes) or `python_module` (dotted unittest ids under configured prefixes), plus at most `max_args` (≤ 20) arguments and an exact list of allowed flags. The guard validates every argument before launch and again inside the tool: a path or node id must be a plain repo-relative path under a configured prefix that exists inside the workspace (no `..`, no absolute path, no drive), a module id must be a plain dotted name under a configured prefix, no control characters, and a flag must equal one of the listed flags exactly (a listed flag may carry a fixed value, such as `--tb=short`). A refused argument runs nothing and is audited. Executable, base argv, cwd, environment, timeout and output cap stay in trusted config. Agent arguments are appended to the fixed argv, with no shell and no general policy language. **AIDO's verification never receives agent arguments**; it runs the configured argv in a fresh copy, as before |
| AG-13 | AG-4 (rounds only on AIDO's failed verification) | No unbounded self-repair; reviewer findings are not authority | With `correction.on_review: auto` (default `off`), a **valid** `changes_requested` review may start a correction round. It is fed the review as untrusted ADVICE: the implementer may decline a finding, and its response is preserved for the human. The total budget is still `correction.max_rounds` (≤ 3), shared by both triggers. Each corrected candidate is verified again in a fresh copy and reviewed again by the same configured reviewer, which also receives the earlier review and the response as untrusted context. Every candidate, verification and review is kept (`candidates/c<N>`, `review`, `review-c<N>`). If a reviewer-driven round produces no new verified candidate, the previous verified and reviewed candidate stands (recorded as `correction_fallback`), except after a scope violation or an unstable candidate, which fail the session. A reviewer failure (stall, provider error, unusable output, `needs_human_review`) never starts a round. No fallback model, no automatic acceptance; the session still ends at the human decision, which binds the complete review history by digest |
| AG-14 | AG-6 (the gated commands) | No ambient model access; every human decision typed | Add `agent-do`, one terminal session over the **same** `agent-start` → `agent-approve` → `agent-run` → `agent-accept` code. It needs both `--transmit-approved-source` and `--real-agent` and a terminal, and every human decision (`approve`, `transmit`, `plaintext`, `accept`) is still typed. Add offline `agent-init` (writes one validated project config: no key, no base URL, the endpoint authority typed by the operator with an explicit port), `agent-projects` (list) and read-only `agent-check` (key **presence** only; the base URL is compared, never printed). `agent-start` also accepts `--project` and `--task`. No new model-calling path and no new consent |

**Runtime progress (no contract change).** The run prints observed events
only: tool starts with their path, command id and arguments; guard blocks with
the reason; observed command exit codes and timeouts; each model reply's end,
with the stop reason and the output tokens *if the provider reported them*;
Pi's retry and compaction notices; and the elapsed time. It never prints model
text and never treats arriving tokens as progress.

**Approval request (one decision).** The PO is asked to approve, in writing:
1. DEC-AGENT-3, AG-11 to AG-14, as written;
2. the P1-DAILY-1 pilot: the disposable synthetic `ledger` repository built
   by `experiments/p1_daily_pilot/build_pilot.py` (non-production, no AMAX
   data). Scope: editable `ledger/report.py`; create `ledger/` and `tests/`;
   the `tests` and `test_one` unittest profiles; 2 correction rounds in total
   with `on_review: auto`. It transmits that repository's tracked files to
   `minimax-m3` (implementer) and `qwen3.8-27b` (reviewer) at the configured
   LiteLLM endpoint, over **plaintext HTTP** if that endpoint is http. The
   hidden acceptance tests stay outside the repository and are never sent.

Each live run still needs the PO's own interactive approval at the terminal and
the PO's own acceptance decision.

**Not claimed:** that the guard, Pi or the launched commands are a sandbox;
that argument validation makes a test command side-effect free; that AIDO's
deadline stops backend inference; that the material sent is secret-free; that
a reviewer's or implementer's finding text is correct.

**Still not authorized:** everything in §17's and §18's lists except file
creation inside an approved create scope; deletion, rename or mode change; Git
add, commit, push, branch or PR; arguments for AIDO's verification command;
arbitrary flags or a shell; more than 3 correction rounds; a second or fallback
model; automatic acceptance; an agent session against a real AMAX or
production repository.

## 20. DEC-AGENT-4 (PROPOSED, 2026-12-14; APPROVED by the PO 2026-12-14) — repository-aware task planning

> **Approval record (2026-12-14).** The Product Owner approved, in writing in
> the P1-AUTOPLAN-1 session ("Approve both"), the one-decision request at the
> end of this section:
> 1. DEC-AGENT-4, AG-15 to AG-19 below, as written;
> 2. the P1-AUTOPLAN-1 live exercise on a fresh copy of the synthetic `ledger`
>    repository, as described in `docs/P1_AUTOPLAN_1_HANDOFF.md` §8.
>
> Each live task still needs the PO's own typed decisions at the terminal
> (planning consent or per-task planning approval, the session approval, and
> `plaintext` for http) and the PO's own acceptance. The exercise runs from the
> development checkout's virtual environment; the official runtime stays at
> `ab8edfe`. Commit, push and promotion of this implementation are **not** part
> of this approval and need their own PO decision.

> **Prospective amendment.** §1–§19 are unchanged, including DEC-AGENT-1, -2
> and -3 and their approval records. It applies only to configs that opt in
> with the new schema `aido-agent-session-config.v3`. A `v1` or `v2` config
> keeps exactly the DEC-AGENT-1/2/3 behaviour, and the manual `agent-start` /
> `agent-do --no-plan` workflow is unchanged. CLAUDE.md is not edited; a
> CLAUDE.md sync needs its own explicit authorization. Released run records
> are not rewritten.

| # | Amends | Its purpose | Smallest amendment |
|---|---|---|---|
| AG-15 | AG-5 and AG-6 (source disclosure; model calls only behind gated commands) | No model call or source disclosure without a human decision; registration authorizes nothing | Add a third model role, **planner**, that may only READ. It runs through the same Pi harness and guard as the other roles, in an AIDO-owned disposable copy of the tracked files at a pinned HEAD. It has read-only tools (`read`, `ls`, and `grep`/`find` when available), no edit or write tool, no command tool, and a guard policy with no editable, create or command entries and 0 command runs. After it ends, AIDO checks the copy; any change makes the plan invalid. The planner receives the request text, a file listing, the profile's ceilings and command descriptions, and whatever tracked files it chooses to read. **Authority comes before any transmission** and is one of two things. (a) A **project planning consent**, granted interactively with `agent-planning-consent` (typed `grant`, then `transmit`, then `plaintext` for http). It is bound to the exact profile bytes (SHA-256), the profile path, the workspace, the planner model and the endpoint authority. It expires after 90 days by default (1–365), is revoked with `--revoke` (the record is archived, never deleted), and becomes **stale** on any change to what it binds. (b) A **per-task planning approval**, typed at the terminal (`plan`, `transmit`, and `plaintext` for http), valid for 60 minutes. Either is re-checked before every planner round. Registering a project (`agent-init --planning`) authorizes nothing. `agent-plan` and a planning `agent-do` also need `--transmit-approved-source` and `--real-agent`. Every task shows the disclosure again |
| AG-16 | AG-1 and AG-11 (scope fixed in the approved plan) | A model can never widen its own authority | A `v3` **project profile** is a ceiling: editable paths, create paths, protected paths, command profiles, mandatory verification targets, plan size limits, and the correction and scope-expansion bounds. For each task the planner proposes a narrower **task scope**: files to modify, entries to create, verification targets and extra commands. Its reply is one JSON object between two marker lines, checked by a strict schema. It is **rejected, never repaired**. AIDO validates every item against the trusted profile and the pinned tree: an existing UTF-8 tracked file, a plain repo-relative path, not protected, not a cache location, and a target that resolves to a real test. An invalid item makes the plan invalid. An item outside the ceiling is marked and needs an explicit human `expand` (protected paths never). The human sees the plan and may edit it in the terminal; each edit is re-validated. AIDO then derives a task config (schema `v3` plus `task_scope`, binding the planning id, profile digest, scope digest, request digest and planned HEAD) and starts an ordinary session from it. The released lifecycle applies unchanged: one typed session approval, implementer, AIDO verification in a fresh copy, independent review, bounded correction, and the final human decision. The **original request is authoritative**: it is kept verbatim and placed first in the task text, before the approved plan |
| AG-17 | AG-11 and AG-2 (a scope violation fails the session) | Out-of-scope needs are surfaced and decided, never silently granted | If the implementer's write to a path outside the task scope is blocked by the guard, AIDO surfaces it after that round. Only when a human is at the terminal (`agent-do`), and only within `planning.max_run_scope_expansions` (default 3, at most 10), the human types `allow` (inside the profile ceiling) or `expand` (any file outside it). Anything else is a recorded deny. A protected path or a non-plain path can never be granted. Each decision is a write-once record bound to the run and its plan. The same Pi session resumes with only the granted files, so completed work is kept and nothing restarts. Acceptance re-checks every record's digest and binding. `agent-run` without a terminal never asks and never grants; it reports the request. A denied request is not resumed |
| AG-18 | AG-3 and AG-12 (fixed command profiles; AIDO's verification takes no arguments) | No model-chosen program or flag; mandatory checks cannot be dropped; no accidental full-suite runs | A `v3` profile may name `planning.verify_with`: one parameterized command profile. **AIDO's verification** for a planned task is then that profile's fixed argv followed by the profile's **mandatory targets** and the approved planned targets. Each is validated statically against the parameter kind and prefixes, and checked to exist in the pinned tree. No flag, no other argument and no other program is ever possible. Mandatory targets cannot be removed by the planner or the human. A plan with no targets verifies with the profile's whole verification command. A command profile may declare `parameters.min_args` (`v2`/`v3`, at most `max_args`). The guard then refuses a run with fewer non-flag targets, so an argument-less `test_one` can no longer run the whole suite (the Task-01b defect). Generated profiles set `min_args: 1` |
| AG-19 | AG-4 and the reviewer's "no fix-your-JSON round trip" rule, for the planner only | A bounded planner, no self-repair of authority | A planner round is at most **two** attempts. Only a completed reply that was rejected (bad envelope, JSON or schema) may get ONE continuation in the same Pi session. That continuation states AIDO's rejection reasons and asks for a complete new reply; AIDO never edits the reply. A stall, provider error or budget exhaustion is terminal. The human may ask for a new round (`replan <feedback>`) up to 3 rounds. This **differs** from the controlled reviewer's rule, and that is deliberate: a plan grants nothing until a human approves it, and every item is validated anyway. The planner may share a model with the implementer or reviewer; the roles stay distinct (different tools, policy and prompts) |

**Model pairing.** The default planning profile is planner `qwen3.8-27b`,
implementer `qwen3.8-27b` and reviewer `minimax-m3`. The reverse pairing
(`--pairing reverse`, or `pairing reverse` in the plan) swaps the implementer
and reviewer models for one task. The human sees and approves it; the profile
is not edited. ROLE, HARNESS (Pi), BACKEND (LiteLLM) and MODEL stay separate
settings.

**Approval request (one decision).** The PO is asked to approve, in writing:
1. DEC-AGENT-4, AG-15 to AG-19 above, as written;
2. the P1-AUTOPLAN-1 live exercise, as described in `docs/P1_AUTOPLAN_1_HANDOFF.md` §8:
   - The repository is a **fresh copy** of the DEC-AGENT-3 synthetic `ledger`
     repository (built by `experiments/p1_daily_pilot/build_pilot.py`;
     non-production, no AMAX data).
   - Two natural-language requests run on one planning profile.
   - The planner (`qwen3.8-27b`) reads that repository's tracked files. Its
     tracked files go to `qwen3.8-27b` (planner and implementer) and
     `minimax-m3` (reviewer) at the configured LiteLLM endpoint, over
     **plaintext HTTP** if that endpoint is http.
   - The hidden acceptance tests stay outside the repository and are never sent.
   - It runs from the development checkout's virtual environment, so the
     official runtime is not touched.

Each live task still needs the PO's own typed decisions at the terminal and
the PO's own acceptance. Commit, push and promotion need their own PO decision.

**Not claimed:** that a read-only tool set makes the planner harmless (it
still discloses what it reads); that Pi, the guard or the commands are a
sandbox; that a plan is correct, complete or safe; that the account name in a
consent identifies a person, or that a same-account process cannot forge or
copy a consent file (A-19); that AIDO's deadline stops backend inference; that
the material sent is secret-free.

**Still not authorized:** everything in §17–§19's lists; a planner that can
write, run commands or change configuration; planning without consent or a
per-task approval; a plan that becomes authority without the human's session
approval; an automatic scope expansion; a grant of a protected path; arguments
for AIDO's verification other than validated targets of the `verify_with`
profile; more than 3 planner rounds or 2 attempts per round; a second or
fallback model; automatic acceptance; Git add, commit, push, branch or PR; an
agent or planner session against a real AMAX or production repository.

## 21. PO-AMEND-UX1 and GA-1 (PROPOSED, 2026-12-17; APPROVED by the PO 2026-12-17) — operator prompts and command descriptions

> **Approval record (2026-12-17).** The Product Owner approved, in writing in
> the P1-DAILY-RELIABILITY session:
> 1. **PO-AMEND-UX1** — "the minimal policy amendments necessary to replace
>    mandatory typed confirmation phrases with clear Y/N prompts and numbered
>    menus".
>    - Preserve the authorization semantics, the explicit risk disclosures, the
>      evidence bindings, the scope boundaries and the independent approval
>      requirements.
>    - Source transmission and plaintext transport stay explicitly authorized.
>    - Acceptance without an independent review needs a separate, deliberate
>      confirmation.
>    - Invalid input re-prompts without recording approval or denial, changing
>      session state or discarding completed work. Authorization is never
>      inferred from ambiguous input.
>    - Explicit supported choices are preferred over typo correction.
>    - The legacy phrases stay as aliases.
> 2. **GA-1** — "the minimal protected-file changes necessary to correct the
>    misleading command descriptions in `pi_guard.js`". This includes the
>    regression tests, guard fingerprints and release pins. It changes no guard
>    execution semantics, command permissions, path enforcement or workspace
>    confinement.
>
> Commit, push and promotion of this implementation are **not** part of this
> approval and need their own PO decision. No live call is authorized by this
> amendment.

> **Prospective amendment.** §1–§20 keep their text and their approval
> records. Where a row of §18–§20 says a decision is *typed* as a word, it now
> reads as amended below. Released run records are not rewritten, and their
> `typed` fields keep their meaning. CLAUDE.md is not edited. The ALPHA-2A task
> coordinator's `task-approve` (§11, D-2′) is **not** in scope: its words and
> its hand-typed H2 endpoint are unchanged.

| # | Amends | Its purpose (unchanged) | Amendment |
|---|---|---|---|
| UX1-1 | AG-7, AG-14, AG-15, AG-16, AG-17 (the decision is typed as a word) | No decision without a deliberate human answer | In the agent workflow, a decision with several possible actions is a **numbered menu**, each entry shown with its meaning. It is answered by the number or by the entry's word. The legacy words (`approve`, `reject`, `grant`, `plan`, `allow`, `expand`, `deny`, `accept`, `accept-without-review`) remain aliases. A **binary confirmation** is a yes/no question answered with `y`/`yes` or `n`/`no`; its legacy word (`transmit`, `plaintext`, …) remains an alias for yes. Input is normalized only by removing surrounding whitespace and surrounding quote characters and by ignoring case. There is no abbreviation, prefix or typo matching |
| UX1-2 | AG-7, AG-14, AG-15 (separate transmission and plaintext decisions) | No source disclosure without an explicit, informed decision | Unchanged in substance. The decision, the **source transmission** (naming the model and host) and, for http, the **plaintext transport** (stating that the endpoint is not TLS-encrypted) remain three separate questions, each needing its own explicit yes. A `no` at any of them records nothing and sends nothing |
| UX1-3 | AG-14 (`accept-without-review` typed in full) | Accepting unreviewed work is a deliberate exception | Choosing to accept a candidate that has **no valid independent review** is followed by a **separate** yes/no confirmation stating that no reviewer has checked the change. `no` returns to the decision with nothing recorded. The decision record notes how both answers were given (`answer`, `without_review_confirmed`). A reviewed candidate is accepted by its menu choice alone |
| UX1-4 | AG-17 ("anything else is a recorded deny") | Out-of-scope needs are decided, never silently granted | Unrecognized or empty input is asked again and records **neither** an allow **nor** a deny. Only the chosen `allow`/`expand`, the chosen `deny`, or an interrupt (Ctrl-C, end of input) ends the prompt. An interrupt is recorded as a deny (`answer: "interrupted"`): the scope is unchanged and the run continues, so completed work is kept |
| UX1-5 | All of the above (input handling) | Empty or ambiguous input is never a decision | Empty, unrecognized or ambiguous input gets a short message and the same question; nothing is recorded and no state changes. An interrupt records nothing, except UX1-4. After 10 unrecognized answers in a row, a prompt other than UX1-4 stops with nothing recorded. Rejection (recorded), cancellation (nothing recorded), interruption and the stop are reported distinctly. An interrupted or cancelled run stays at its stage and continues with `agent-do --run-dir` |
| GA-1 | AG-18 (`min_args`, guard v4) | The agent must not be told a mandatory target is optional | The guard's `aido_run_command` description states, for a profile with `min_args > 0`, `requires at least N and up to M args …; at least N must be a target, not a flag; running it without one is refused`. This is the same wording AIDO uses in the system prompt, the session plan and `agent-check`. Its refusal texts say "target argument(s)", not "test target argument(s)". The guard becomes `aido-pi-guard.v5`. What it allows or refuses is exactly v4's. The guard digest changes, so a session staged but not run under v4 is refused as `harness_changed` |

**Not claimed:** that a menu number or `y` proves more about who answered than
a typed word did (A-19); that the account name identifies a person; that the
guard is a sandbox.

**Still not authorized:** everything in §17–§20's lists; a default answer for
any decision; an approval inferred from empty, abbreviated or misspelled input;
a combined confirmation that authorizes transmission and plaintext transport
in one answer; acceptance without a review on a single answer; any change to
what the guard allows or refuses.
