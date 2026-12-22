# CLAUDE.md

This file is the **operating guide for Claude Code** in this repository. Read it
before doing any work here.

## Workspace boundary

- **Allowed:** `C:\dev\ai_dev_orchestrator` — operate only inside this folder.
- **Forbidden** (do not read, search, list, or modify):
  - `C:\dev\mis_project`
  - `C:\dev\a8_oa`
  - `C:\dev\bible_reading_v2`
  - any parent directory above `C:\dev\ai_dev_orchestrator`

## Current phase

- **Phases 0 through 5F2E-V2: complete.** See
  [docs/PHASE_5_L2_IMPLEMENTER_BOUNDARY_DESIGN.md](docs/PHASE_5_L2_IMPLEMENTER_BOUNDARY_DESIGN.md)
  — read its **CURRENT STATUS** block first; older sections in that file are
  design history and some of their status claims are deliberately stale.
- **Phase 5F2C shipped the first controlled target-workspace write**, and
  Phase 5F2C-FU1 corrected six review findings against it (§28.13).
- **Phase 5F2D shipped the first controlled verification execution** (§29) —
  the first separately authorized capability here to run repository-controlled
  code — and Phase 5F2D-FU1 corrected five review findings against it (§29.13):
  a wall-clock bound that was not actually a bound, an unpinned HEAD, globally
  scoped capability claims, an unprovable `next_step`, and an overstated
  environment-forwarding claim. **Phase 5F2D-FU2** (§29.14) then corrected three
  more: an output cap that was not enforced when it was passed, an imprecise
  timeout-versus-reap-grace contract, and an overstated abandoned-reader lifetime
  claim.
- **Phase 5F2E shipped the first controlled reviewer integration** (§30) — the
  first runtime capability here that deliberately sends **source-derived code**
  to a model. One command, `l2-review-approved-file-edit`, runs the accepted
  5F2D verification itself and, only on a `verified` outcome, sends one approved
  diff plus selected plan prose and redacted verification output to one
  project-configured reviewer model, then prints one human-facing packet.
- **Phase 5F2E-RS1 shipped bounded reviewer runtime supervision** (§31),
  corrected by **5F2E-RS1-FU1** (§31.16) and **5F2E-RS1-FU2** (§31.17), because a
  **local** reviewer model can burn inference wall time, GPU occupancy,
  concurrent-request capacity and context occupancy while producing nothing
  usable. The controlled reviewer forces its transport `max_retries` to **0** —
  so one semantic attempt is exactly one HTTP/model request — and the supervisor
  owns a hard maximum of **two** semantic requests AIDO may issue. FU1 made a
  **stall terminal** (no retry after an unconfirmed timeout), narrowed the retry
  to **completed but unusable** responses, renamed the opt-in to
  `compact_retry_on_unusable_output`, and corrected the resource-bound wording.
  FU2 then established the wait bound itself: httpx's timeout is a
  network-operation/inactivity timeout, so AIDO now runs each attempt's single
  client call on **one daemon worker** and waits to its **own monotonic
  deadline**. The output artifact was **`review-packet.v2`**.
- **Phase 5F2E-V1 shipped the direct vLLM reviewer provider.** It is a
  **reviewer-provider extension and nothing else**: `controlled_review.provider`
  now accepts exactly `"litellm"` or `"vllm"`, matched exactly and
  case-sensitively. LiteLLM remains supported for when internal infrastructure
  returns; direct vLLM is an **additional** explicit option, not a replacement.
  Every accepted 5F2E and RS1 semantic is unchanged and applies identically to
  both providers. The output artifact is now **`review-packet.v3`**, which
  additionally records the reviewer provider and the transport scheme truthfully.
- **Phase 5F2E-V1-FU1 corrected V1's one acceptance blocker**: the reviewer's
  environment reader snapshotted **both** provider families from the process
  environment and discarded the unconfigured one afterwards, which is still
  reading it. The reader is now handed the provider and resolves it to an exact
  name tuple **before** touching any environment, so a vLLM review never reads an
  `AIDO_LITELLM_*` value and a LiteLLM review never reads an `AIDO_VLLM_*` value.
  The union env-name constant and the narrow-afterwards helper were **removed**.
  FU1 also made the CLI's reviewer-environment failure category
  provider-neutral and corrected stale `v2`/LiteLLM-only prose. No accepted V1 or
  RS1 behavior was reopened.
- **Phase 5F2E-V2 shipped structured vLLM reviewer output.** A controlled
  real-model trial returned HTTP 200 with `finish_reason=stop` and a review that
  **correctly identified a seeded semantic bug**, wrapped in a markdown JSON
  fence the strict parser rejected; the identical prompt with a JSON-Schema
  `response_format` produced one bare JSON object the *unmodified* parser
  accepted. **The reasoning was never the failure — the envelope was.** So V2
  adds one **generation constraint** and changes the parser not at all. The
  output artifact became **`review-packet.v4`**. ALPHA-1A-FU1 later bumped it
  to **`review-packet.v5`** (see "Which reviewer backend" below).
- **ALPHA-P1B (DEC-SUP-LIVE) implemented the live supervised, proposal-only
  implementer** (two commands; it awaits independent review). It sends ONE
  approved file to `SUP-D` once under a human-completed, single-use, per-run
  consent and stops before human exact-diff approval. See "What the supervised
  implementer can and cannot do" below.
- **ALPHA-2A-T1 implemented the single-file task coordinator** (`task-start`,
  `task-status`, `task-continue`, `task-doctor`; it awaits independent review).
  It runs the accepted stages in a fixed order over one run directory and adds
  no authority. See "What the task coordinator can and cannot do" below.
- **ALPHA-2B-T1 implemented ONE human-supervised bounded correction round**
  in the task coordinator (Product Owner decisions PO-1, PO-2, PO-3; policy
  §10; it awaits independent review). See "What the correction round can and
  cannot do" below. It is the only exception to the fix-loop prohibitions in
  this file, and it is human-initiated at every step.
- **P0-UX1-T1 + FU1 added `task-approve`, the interactive approval interface**
  (Product Owner decision D-2′, amending D-2; policy §11 PO-UX-1..3; accepted
  by independent review in offline scope). It records separate, explicit human
  decisions and executes nothing. See "How a human approves (P0-UX1, D-2′)"
  below.
- **P0-RECOVERY-T2 added an optional plain-text reply envelope** for the
  supervised implementer (policy §12, REC-1 to REC-3). It is a narrow,
  prospective amendment and awaits independent review. The default
  `json_content_text` stays byte-identical; `delimited_file` is opt-in by
  project config. See "What the supervised implementer can and cannot do"
  below.
- **P0-MODEL-1 appended a second, separately identified supervised candidate**,
  `SUP-M3` = `minimax-m3` (policy §13). It also proved that the reviewer
  accepts an explicitly configured `minimax-m3`. It is implemented offline and
  awaits independent review. `SUP-D` is byte-identical, and nothing selects,
  substitutes or fails over between models.
- **WS-1 implemented Workspace Mode** for the P1 agent session (Product Owner
  approved amendments WS-A1 to WS-A9 on 2026-12-18; it awaits independent
  review and is not yet installed). `agent-do --workspace <folder>` develops a
  folder as it is, dirty tree included, under one workspace authorization.
  See "What Workspace Mode can and cannot do" below and
  `docs/WS_1_WORKSPACE_MODE.md`.
- **WS-A10 to WS-A19 extend Workspace Mode** (uncommitted). WS-A10..A15 were
  exercised live on 2026-12-19 on a disposable synthetic project
  (`experiments/ws_live_acceptance/`); no real business repository has been
  used. The PO approved WS-A10..A13 on 2026-12-18:
  named endpoints with a combined model catalog, a `model@endpoint` team per
  role, multiple reviewers with an all-required gate, and planner
  clarification. On 2026-12-19 the PO approved WS-A14 (multi-step execution) and
  WS-A15 (review recovery and resume) against their contract text in
  `docs/AIDO_PRODUCT_DELIVERY_PLAN.md`. On 2026-12-21 the PO approved the
  intended direction of WS-A16 (optional Tester), WS-A17 (command write
  protection), WS-A18 (whole-computer READ) and WS-A19 (ordinary folders),
  subject to their contract text and implementation matching the product
  target. In the live acceptance, Claude Code acted as the operator; its
  accept/reject decisions are not the PO's product acceptance, which is still
  open. See "Workspace Mode extensions" below.
- **The first controlled write → verify → supervised review → human path now
  exists.** **L2 as originally defined is still NOT complete**: there is no
  **autonomous** model-backed implementer, no automatic fixer, no branch
  creation, no commit, no push, no PR, and no generalized writer.

```text
5F2C           Controlled Single-File Writer        DONE / ACCEPTED
5F2D           Controlled Verification              DONE / ACCEPTED
5F2E           Controlled Reviewer Integration      DONE / ACCEPTED
5F2E-RS1       Reviewer Runtime Supervision         DONE
5F2E-RS1-FU1   Terminal timeout + wording fixes     DONE
5F2E-RS1-FU2   AIDO-owned reviewer wait deadline    DONE
5F2E-V1        Direct vLLM Reviewer Provider        DONE
5F2E-V1-FU1    Provider env isolation + wording     DONE
5F2E-V2        Structured vLLM Reviewer Output      DONE
ALPHA-P1A      Offline Supervised Implementer       DONE / ACCEPTED
ALPHA-P1B      Live Supervised Implementer          IMPLEMENTED (awaiting review)
ALPHA-2A-T1    Single-File Task Coordinator         IMPLEMENTED (awaiting review)
ALPHA-2B-T1    One Human-Supervised Correction Round IMPLEMENTED (awaiting review)
P0-UX1-T1      Interactive Human Approval (D-2′)    ACCEPTED (offline scope)
P0-RECOVERY-T2 Optional Plain-Text Reply Envelope   IMPLEMENTED (awaiting review)
P0-MODEL-1     SUP-M3 Candidate + M3 Reviewer Choice IMPLEMENTED (awaiting review)
WS-1           Workspace Mode (agent session)       IMPLEMENTED, WS-A1..A9 approved (awaiting review)
WS-A10..A13    Endpoints, teams, reviewers, clarify IMPLEMENTED, approved, live-exercised (awaiting review)
WS-A14..A15    Multi-step, review recovery, resume  IMPLEMENTED, approved, live-exercised (awaiting review)
WS-A16..A19    Tester, confinement, whole-computer read, folders  IMPLEMENTED, direction approved (awaiting review)
→ bounded write → verify → supervised review → human
```

Do **not** insert generalized writer work here, and do **not** implement a fixer
(old Phase 7) or an **autonomous** model-backed implementer: both remain
separately unauthorized. The old roadmap's **Phase 6 "qwen reviewer" is superseded** by
5F2E's configurable reviewer — 5F2E hard-codes no model, so no separate
qwen-only integration phase is required.

### What the writer can and cannot do

One command, `l2-apply-approved-file-edit`, writes a file. It is deliberately
narrow, and the narrowness is the design — not a gap to fill in:

- **one** file per invocation, **`modify` only**, on an existing Git-tracked
  ordinary UTF-8 file, in a **wholly clean Windows Git repository** whose top
  level is exactly the configured workspace root;
- gated by a project opt-in (`workspace_write`, ships disabled) plus two
  explicit CLI flags plus an exactly-worded human approval of the concrete diff;
- the diff is applied **exactly** — no fuzz, no offset search, no repair — and
  both the pre-image and post-image are pinned by SHA-256;
- everything outside that domain **fails closed**.

Do **not** add any of the following without an explicit, separate prompt: file
creation, deletion or renaming; multi-file writes; protected-path writes; a
transaction framework; a journal; rollback; crash recovery; a concurrency
framework; or a generalized Git executor.

### What the verifier can and cannot do

A **separate** command, `l2-verify-approved-file-edit`, executes the project's
own configured verification process. The writer has no verification flag, and
the verifier writes nothing.

- **one** already-applied approved `modify`, bound on both sides: the target's
  bytes must hash to the approved `post_image_sha256`, the **HEAD object id must
  be exactly unchanged**, and the Git-visible dirty state must be **exactly**
  that one path as an unstaged modification — before the process runs and again
  after it terminates;
- **one** command, **once**: argv is exactly
  `[configured_absolute_executable, *configured_args]`, `shell=False`, cwd is the
  canonical workspace root, stdin is `DEVNULL`, with an output bound enforced
  during capture — at the moment the cap is passed, never waiting for a buffer to
  fill, and the over-limit bytes are dropped — and a bound on **AIDO's own
  wait**. No retry, no fallback, no PATH search;
- gated by a project opt-in (`controlled_verification`, ships disabled) plus two
  explicit CLI flags. The executable must be absolute, existing, a regular file,
  and **outside** the target workspace;
- the child environment is a fixed minimal allowlist — **no** `AIDO_*`, no
  `GITHUB_TOKEN`, no credential, and no way to configure forwarding. That is a
  claim about the *environment* only: configured `args` are trusted config data
  used verbatim, and AIDO does not prove they contain no sensitive literal;
- exit **1** refused before launch, **2** ran and did not pass, **3** ran and the
  repository is no longer provably the approved state (never called "failed", and
  never repaired).

> **Controlled invocation is not sandboxed execution.** The launched process is
> not confined, and its descendants are not tracked and may still be running
> after the command returns. Never write code or documentation claiming the
> verification made no network access, touched only allowed paths, spawned no
> children, had its children terminated, could not reach credentials, or was
> side-effect free.
>
> **Scope every AIDO-owned negative claim.** Fields like `committed: false` or
> `pushed: false` must never appear unscoped — the child may have done those
> things. Use the `orchestrator_` prefix, and keep child-scoped fields as
> `"not sandboxed"` strings rather than booleans.
>
> **The timeout bounds AIDO's wait, not the child's life.** A descendant holding
> the inherited output pipe must not be able to block the reader past the
> deadline (that was the 5F2D-FU1 defect), but nothing may claim descendants were
> stopped. Stated exactly: the configured timeout bounds the execution/capture
> wait, and after it AIDO may spend at most a fixed direct-child reap grace on
> that one process handle. The abandoned reader thread and its pipe handle may
> outlive the run indefinitely — that is a documented residual limitation, **not**
> something to fix with job objects, `taskkill`, process groups, `psutil`, or
> descendant enumeration.

The L1 plan's `required_verification` is **never** command authority. Do not
split it, parse it, run it, or turn it into argv.

Do **not** add any of the following without an explicit, separate prompt: a
shell or command string; command chaining, pipelines or redirection; multiple
command profiles, command ids, or before/after hooks; retries; automated repair,
`git restore`, or any cleanup of a failed verification; environment or secret
forwarding; installation or dependency commands; a generalized command executor;
a process-tree management framework (job objects, `taskkill`, process groups,
`psutil`); or any form of sandboxing or child-effect auditing.

### What the reviewer can and cannot do

A **third** command, `l2-review-approved-file-edit`, is the first runtime
capability here that deliberately sends **source-derived code** to a model. It
does **not** run the writer, and it does **not** duplicate the verifier — it
calls the accepted 5F2D library path.

- **verify first, review second.** The command runs the existing verification
  itself; there is **no `--verification-result` input** and no saved report is
  trusted as authority. Only a `verified` outcome proceeds;
- **credential ordering is load-bearing.** No reviewer endpoint or credential
  value of **either** provider — `AIDO_LITELLM_API_KEY`, `AIDO_LITELLM_BASE_URL`,
  `AIDO_LITELLM_DEFAULT_MODEL`, `AIDO_VLLM_BASE_URL`, `AIDO_VLLM_API_KEY` — is
  read until after verification returns `verified`, so reviewer credentials never
  coexist in process state with unsandboxed repository-controlled execution.
  Reviewer credentials are never forwarded to the verification child, and 5F2D's
  environment policy is unchanged;
- gated by a project opt-in (`controlled_review`, ships disabled) plus two
  explicit CLI flags (`--verify-approved-file-edit`, `--real-reviewer`). The
  model comes **only** from `controlled_review.model` — no CLI `--model`, no
  environment default of either provider, no glob or case-folded matching.
  `real_model_planning` does **not** authorize review;
- **the reviewer destination is AIDO-enforced (ALPHA-1A-FU1).** An enabled
  `controlled_review` block must carry `endpoint` (scheme, host, explicit port,
  base path). If it is absent, the review is refused before verification. The
  environment's base URL must match it exactly, as httpx parses the actual
  request. It is checked once before any client exists and again on **every**
  outbound request by `ReviewerEgressTransport`, before the network transport
  sees it. A mismatch exits 4 with `reviewer-egress-refused` and sends nothing.
  The reviewer transport is direct (`trust_env=False`, explicit transport), so
  no environment or Windows-registry proxy is inherited.

  `run_controlled_review` takes a `network_transport_factory` (the CLI passes
  the production transport; tests pass `httpx.MockTransport`) and builds the
  client itself. There is **no** client injection point: do not reintroduce
  `client_factory` there.

  The host is authorized as text: DNS and routing are not observed, and none
  of this is a sandbox against in-process code;
- the reviewer receives **only**: trusted identity, selected approved-plan prose,
  the **one** approved unified diff, and the freshly produced verification facts
  with their already-bounded, redacted output. Never the full target file, never
  unrelated source, a listing, a tree, git history, an absolute path, the
  approval text, the raw artifact, or any credential;
- the reply must be exactly one strict JSON object; it is **rejected, never
  repaired** — no parser repair, no "fix your JSON" round trip, no merging of two
  replies;
- exit **1** refused, **2** verification did not pass, **3** workspace untrusted,
  **4** reviewer stage failed after verification passed, **0** a valid review —
  for `approve`, `changes_requested` **and** `needs_human_review` alike.

### Which reviewer backend, and over what transport (5F2E-V1)

V1 is a **reviewer-provider extension and nothing else**. It is not Pi
integration, not a model-backed implementer, not an agent loop, not RS2 reviewer
failover, not a fallback or second reviewer, not a fixer, not a review/fix loop,
not backend cancellation, and not a generic provider framework. Do not add any of
those here.

- `controlled_review.provider` accepts **exactly** `"litellm"` or `"vllm"`,
  matched **exactly and case-sensitively**. No alias, no glob, no case folding,
  no `"openai"`, no `"openai_compatible"`, no provider registry, no plugin
  system, no provider list, no provider priority, and no failover. A small
  explicit two-way branch dispatches them — do not generalize it;
- **LiteLLM stays supported**, unchanged, for when internal infrastructure
  returns. Direct vLLM is an **additional** option, not a replacement, and V1 must
  not retroactively break an accepted LiteLLM deployment;
- **model authority is unchanged and provider-independent:**
  `project_config.controlled_review.model` only. The vLLM path deliberately has
  **no** `AIDO_VLLM_DEFAULT_MODEL`, and the LiteLLM path still overrides
  `AIDO_LITELLM_DEFAULT_MODEL`;
- **the endpoint VALUE is environment-only. The endpoint AUTHORIZATION is
  project config (ALPHA-1A-FU1), and the two must match.** vLLM requires
  `AIDO_VLLM_BASE_URL`; `AIDO_VLLM_API_KEY` is optional. **No** `AIDO_LITELLM_*`
  variable is required, read, or accepted for a vLLM reviewer, and the reverse
  holds too. `controlled_review.endpoint` holds no base URL string and no
  credential; it only authorizes the environment's value;
- **only the configured provider's names are ever read** (5F2E-V1-FU1). The
  reader is handed the provider and resolves it to an exact name tuple **before**
  it touches the process environment, so the other family is never looked up at
  all. Do **not** reintroduce a union snapshot narrowed afterwards: reading a
  credential and then discarding it is still reading it, and that was V1's one
  acceptance blocker. There is deliberately no union `REVIEWER_ENV_NAMES`
  constant left to regress to;
- **a keyless vLLM server gets a placeholder, not a credential.** When
  `AIDO_VLLM_API_KEY` is absent or blank, AIDO substitutes the fixed, non-secret
  literal `no_api_key` so the existing client shape — which always sends an
  `Authorization` header and requires a non-blank `api_key` — works unchanged.
  **Never describe it as authentication**, and do **not** weaken the generic
  `LLMClientConfig` to make `api_key` optional;
- **plaintext HTTP fails closed for vLLM.** `http` is refused before any model
  request unless `controlled_review.vllm_allow_insecure_http` is true (it ships
  `false`). The refusal happens after verification may already have passed —
  ordering is preserved — and never prints the full base URL. Nothing upgrades,
  rewrites, or tunnels the URL. The rule is **not** applied to the LiteLLM
  provider;
- **the opt-in is an acknowledgement, not a security property.** It means only
  that this project explicitly permits source-derived reviewer material over
  plaintext vLLM transport. It does **not** mean secure, encrypted, private,
  authenticated, company-approved, or safe for secrets, and an internal,
  colleague-hosted, or same-network endpoint is not private merely because of
  where it sits. Never write otherwise, and never hard-code a real endpoint or IP
  into runtime code, warning logic, or documentation;
- **the human-facing banner names the provider, the endpoint host and the
  transport**, and an unencrypted transport is announced unmistakably as
  `NOT TLS-ENCRYPTED`. Host only — never the base URL, the API key, the
  placeholder, the prompt, the diff, or an absolute path;
- **no CLI surface change.** `l2-review-approved-file-edit` keeps its exact
  option set: no new command, no `--provider`, `--model`, `--endpoint`,
  `--base-url`, `--api-key`, or `--allow-insecure-http`. Provider selection is
  project-config only. The endpoint value is environment-only and must match
  `controlled_review.endpoint`;
- **RS1 applies identically to both providers.** A vLLM timeout is still
  `review_stalled`, still terminal, and still gets no retry; the only second
  request remains the accepted completed-but-unusable compact retry. Do not add a
  provider-specific retry, timeout, or backoff.

The output artifact is now **`review-packet.v5`**. Phase 5F2E-V2 bumped V1's
`v3` to `v4`, and ALPHA-1A-FU1 bumped `v4` to `v5`.

Its reviewer provenance carries `provider`, `model`, `model_source`,
`endpoint_host`, `endpoint_scheme`, `transport_tls`, `structured_output_mode`
and `structured_output_schema_source`. Since `v5` it also carries
`endpoint_port`, `endpoint_base_path`, `endpoint_authority_source`,
`endpoint_matched_authority_before_each_request` and `transport_proxy_mode`. It
still never carries a base URL, credential, header, full path, query, fragment,
or workspace absolute path.

**`v1` to `v4` keep their original meanings:**
- `v1` and `v2` were LiteLLM-only and reported no transport scheme, so an
  archived `v2` packet must never be reinterpreted as though it may have come
  from vLLM.
- **None of `v1`, `v2` or `v3` recorded structured-generation provenance**, so
  none of them may be read as proving whether `response_format`/`json_schema`
  was used.
- **No `v1`–`v4` packet records endpoint authorization or proxy isolation.**

### Structured vLLM reviewer output (5F2E-V2)

V2 exists because of **observed evidence**, and the evidence is what makes the
design defensible. A controlled synthetic real-model trial against a direct vLLM
endpoint returned HTTP 200, `finish_reason=stop`, and a review that **correctly
identified a seeded semantic bug** — with `message.reasoning` returned separately
and `message.content` holding the intended review JSON **wrapped in a markdown
JSON fence**, which the strict parser rejected. The identical prompt, model,
temperature and token cap, with the **only** delta being a JSON-Schema
`response_format` generated from `ModelReviewResult.model_json_schema()`, produced
one bare JSON object the **unmodified** parser accepted.

So: **the reviewer's reasoning was never the failure — the envelope was**, and
the strict parser was right to reject it. The fix is a **generation constraint**,
not output repair.

```text
generation constraint → raw returned content → existing strict parser → valid or rejected
```

- **DO NOT CHANGE THE STRICT REVIEW PARSER.** No markdown-fence stripping, prose
  stripping, JSON extraction, tolerant parsing, parser repair, field renaming,
  type coercion, extra-field deletion, verdict repair, or model-response
  normalization — not now and not as a "small helper" later. Invalid content
  remains **rejected, never repaired**;
- **one narrow config field:** `controlled_review.vllm_structured_output: bool`,
  default `false`, **vLLM only**. `provider != "vllm"` with it `true` **fails
  closed at the review gate** with a clear config error — never silently ignored.
  Do **not** add an arbitrary `response_format`, a schema path/string/file, a
  structured-output mode, `guided_json`, a grammar, a regex, a provider
  capabilities list, or a response-format CLI flag;
- **the schema is GENERATED, never hand-maintained**, from the current shipped
  `ModelReviewResult`. There is exactly one `model_json_schema()` call site and
  no duplicate schema anywhere. Do not simplify or weaken
  `additionalProperties: false`, the required fields, the severity or category
  enums, the nullable `line` shape, or any other generated structure;
- **JSON Schema does not replace the Pydantic validators, and saying so is
  required.** The generated schema cannot express the string length caps, the
  non-blank rules, `line > 0`, the count bounds, or the verdict/finding
  consistency rules. `parse_model_review_response` remains the **final
  authority**; a schema-valid reply that violates an AIDO-only validator is still
  rejected. Recording `structured_output_mode: "json_schema"` says what AIDO
  **requested**, never that the server honored it or that the reply was valid;
- **reuse the existing `LLMClient`.** V2 added one optional typed field,
  `LLMRequest.response_format: LLMJSONSchemaResponseFormat | None`, expressing
  **only** this exact JSON-schema shape, and it is **omitted entirely** from the
  serialized payload when unset. Do **not** add a direct-vLLM HTTP client, a
  second reviewer transport, a vLLM SDK, `requests`/`aiohttp`, a curl subprocess
  transport, a generic `extra_body`, arbitrary kwargs, or an arbitrary provider
  body dictionary;
- **both semantic requests carry the same schema.** The full attempt and the one
  bounded RS1 compact retry expect the same `ModelReviewResult`, so there is no
  smaller second schema. The compact retry's five-finding cap stays an AIDO rule
  enforced by rejection after parsing. Neither review prompt changed;
- **THERE IS NO FALLBACK.** A structured-output server rejection — HTTP 400
  "response_format unsupported", a structured-decoding 5xx — is a **terminal**
  reviewer-stage failure. Never issue `request 1: structured` followed by
  `request 2: unstructured`: that is an unauthorized fallback and violates RS1's
  retry ownership. There is also no provider capability detection and no provider
  registry;
- **RS1 is unchanged and applies identically.** `max_retries = 0`, at most two
  semantic attempts, one HTTP/model request per attempt, a terminal stall, the
  compact retry only for **completed** unusable output, the same model, and
  AIDO's own monotonic wait deadline;
- **LiteLLM is unchanged**, and a vLLM review with the opt-in off is exactly the
  accepted V1 behavior — neither sends a `response_format` from this feature;
- **the provider's `message.reasoning` field is NOT captured.** V2 does not read,
  log, transmit, parse, store, or expose it; the controlled reviewer still uses
  only assistant `content`. Do not add chain-of-thought observability;
- **no CLI surface change.** No new command, and specifically no
  `--structured-output`, `--response-format`, `--json-schema`, or `--guided-json`.
  Authority is project config only.

Do **not** place a real colleague endpoint or IP in canonical docs, runtime code,
or warning logic.

### What the reviewer supervisor can and cannot do (5F2E-RS1 + FU1 + FU2)

RS1 exists because a **local** model's cost is inference wall time, GPU
occupancy, concurrency and context occupancy — not an API price. State its scope
exactly:

> **RS1 bounds AIDO's reviewer request issuance and AIDO's wait budget.** It
> proves: reviewer transport retries issued by AIDO = 0; at most 2 semantic
> requests issued by AIDO; **an AIDO-owned monotonic deadline on each attempt's
> wait**; the requested max output tokens; and the completed-response retry
> policy.
>
> It does **NOT** prove a bound on the abandoned worker's lifetime, the HTTP
> request's lifetime after AIDO stops waiting, backend inference lifetime, GPU
> occupancy lifetime after a client disconnect, backend context lifetime, or
> server-side cancellation latency. **Never write "the reviewer runtime is
> bounded", "the resource envelope is bounded", or any claim that total GPU time
> is bounded.**

- **the wait bound is AIDO's OWN deadline, not httpx's (FU2).** An httpx timeout
  is a **network-operation/inactivity** timeout, not an absolute deadline around
  `client.chat()`: a peer producing frequent activity can hold one request open
  far past the configured value without any single read timing out. So each
  attempt runs its one client call on **one daemon worker thread** that publishes
  the response or the exception, while the main thread waits to a monotonic
  deadline and owns the decision. Keep it exactly this small — **no**
  `ThreadPoolExecutor` (its shutdown would wait for the worker), no pool, no
  registry, no reusable task framework, **no `join` at all**, no thread kill, no
  socket close from the supervisor, no process, no asyncio. The reviewer client
  keeps receiving the same value as a *secondary* network-inactivity timeout, but
  that is never the proof;
- **the abandoned worker is abandoned, not terminated.** After a deadline the
  worker may still be inside `client.chat()`. Say only: AIDO's wait is bounded;
  AIDO does not wait for it; it may outlive the invocation in a long-lived
  process; the network operation and backend inference may still be active.
  **Never call it terminated, never claim its lifetime is bounded, never claim
  the request was cancelled**, and do not add worker tracking or cleanup. Process
  exit may end local daemon-thread state, but RS1 must never use or claim
  interpreter exit as a cancellation mechanism. Because a stall is terminal, one
  invocation can leave **at most one** abandoned worker;
- **keep packet facts and packet policy apart.** A stall is terminal and exits 4
  with **no packet**, so every successful packet came from a run in which nothing
  stalled and no worker was abandoned. Residual-limit fields must therefore be
  named and worded conditionally — `backend_inference_lifetime_if_stalled`,
  `abandoned_worker_lifetime_if_supervisor_deadline_expires`, each opening from
  an explicit **IF** — never as a record of this run. What actually happened
  lives in `attempts[*].outcome` and `attempts[*].stall_source`. An earlier draft
  stated these as facts and made every ordinary success read as though a worker
  had been abandoned in it;
- **retry ownership is explicit and load-bearing.** The reviewer client is built
  with `max_retries=0`, **overriding** `AIDO_LITELLM_MAX_RETRIES` for this
  command only, so one semantic attempt is exactly **one** HTTP/model request.
  A supervisor deadline never creates another transport request. The generic
  `LLMClient` keeps its shipped transport retries **and its timeout semantics**
  for every other caller, and planner / smoke-test behavior is unchanged. **Do
  not globally change `LLMClient` retry or timeout behavior, or
  `AIDO_LITELLM_MAX_RETRIES` semantics**;
- **A STALL IS TERMINAL (FU1).** `LLMTimeoutError` **or** an expired AIDO
  deadline → `review_stalled` → `REVIEW STALLED` → reviewer unavailable. Both
  sources are the same outcome; they differ only in the audit-only
  `stall_source` field (`client_timeout` | `supervisor_deadline`), and nothing
  branches on it. **Never** issue a second request after a stall: AIDO's wait
  ending is not the request ending, and a second request could give the same
  local model two concurrent inference jobs and *increase* GPU, concurrency and
  context pressure. Do not sleep and guess the first job ended, do not add a
  backoff, do not poll, do not send a cancellation request, do not add streaming,
  and do not add Run:AI / LiteLLM-specific cancellation behavior. A stall may
  become retryable only in a future, separately authorized phase in which AIDO
  gains an observable, trustworthy backend-cancellation acknowledgement;
- **hard maximum of TWO semantic requests.** Not configurable, not reachable from
  a CLI flag. `RETRY_ELIGIBLE_OUTCOMES` is exactly
  `("review_output_budget_exhausted", "review_unusable_output")` — both are
  **completed** responses AIDO actually received, so the first request is no
  longer an unknown in flight. Timeouts, auth failures, non-retryable 4xx, 429,
  5xx, connection failures, the retry finding cap, and any already-valid review
  are all terminal;
- **the retry is a smaller review, not a repair.** Same configured model, a
  strict subset of the already-accepted transmission boundary (plan summary,
  proposed steps, risks and open questions dropped; no new source added), the
  same strict schema, and an extra post-parse cap of 5 findings enforced by
  rejection. Attempt 1's reply is discarded whole — never patched, never mined
  for partial findings, never quoted into attempt 2, never merged;
- three config fields with safe defaults (`attempt_timeout_seconds`,
  `max_output_tokens` — **optional, `int | None`, defaulting to `None`** — and
  `compact_retry_on_unusable_output`, the last defaulting to `false`), so every
  existing 5F2E config loads unchanged. The unaccepted draft
  name `compact_retry_on_stall` is **rejected**, never aliased;
- the packet carries a `reviewer_supervision` block. It was
  **`review-packet.v2`** when RS1 shipped; Phase 5F2E-V1 bumped it to
  **`review-packet.v3`** for reviewer provenance only, and Phase 5F2E-V2 bumped
  it again to **`review-packet.v4`** for structured-generation provenance only,
  and ALPHA-1A-FU1 bumped it to **`review-packet.v5`** for reviewer
  egress-authority provenance only. Each bump left every RS1 supervision field
  and meaning exactly as accepted.

> **Do not describe RS1 as a hard wall-clock kill.** `attempt_timeout_seconds`
> bounds AIDO's *wait*, via AIDO's own monotonic deadline. **Never claim the
> request was cancelled, the worker stopped, or a backend stopped inference** —
> all three are outside this phase's observation boundary. State the chain
> exactly:
>
> ```text
> AIDO wait ended  !=  worker stopped  !=  request cancelled
>                  !=  backend inference stopped
> ```
>
> No multiprocessing, streaming, cancellation request, or thread-kill mechanism
> may be added to imply otherwise.
>
> **Name the failures accurately on stderr.** `REVIEW STALLED` is a **terminal**
> notice for a stall — from either source — and must never say "compact retry
> authorized". `REVIEW UNUSABLE — compact retry authorized` is for a
> completed-but-unusable response only. A parse error is never called a stall,
> and a run that stalled on its first attempt must report attempts used = 1.
>
> **AIDO imposes NO model output-token ceiling by default.**
> `max_output_tokens` is **optional and unset**. Absent or `null` means AIDO
> sends **no OpenAI-compatible `max_tokens` field at all** on either semantic
> attempt, and the packet records `requested_max_output_tokens: null` — meaning
> exactly *AIDO did not request `max_tokens`*, never `0`, `-1`, or `"unlimited"`.
> Never substitute a large number, a context size, or a per-model guess for the
> unset state. A positive integer is an explicit operator-requested cap, sent
> verbatim on **both** attempts (the compact retry shares it: "compact" is input
> context and finding count, never a smaller output budget); `0`, negatives and
> booleans are refused.
>
> Even when set it is a **REQUESTED** cap, not a guarantee about hidden reasoning
> or backend accounting. The provider/model/backend keeps its own native context
> and output limits in **both** cases — **backend capability limits, never an
> AIDO-requested cap** — so a provider may report a length `finish_reason` even
> when AIDO requested none. The classification token
> `review_output_budget_exhausted` is retained for artifact compatibility, but
> **never write human-facing text claiming an AIDO-requested budget was exhausted
> when `requested_max_output_tokens` is null**, and never invent which native
> limit was reached. Record the usage a provider actually reported; when none is
> supplied, report it as **unknown, never zero**.
>
> The dormant `AIRoleConfig.max_tokens` follows the same shape (`int | None`,
> default `None`) so a future phase cannot inherit a ceiling by accident;
> `ai_roles` remains **unwired**. The real smoke test's fixed
> `_REAL_SMOKE_MAX_TOKENS = 512` is a deliberate connectivity-probe bound and is
> **not** the ordinary token policy — do not "correct" it.
>
> **Only supervise what is observable.** RS1 may classify on: response returned,
> typed client error, `finish_reason`, reported `usage`, empty/non-empty content,
> and strict-parser acceptance. It must **never** report or infer private
> reasoning, reasoning repetition or similarity, chain-of-thought,
> time-to-first-token, time-to-first-finding, tool calls, files the reviewer
> inspected, or tests the reviewer ran. This is *observable resource
> supervision*, not *agent-progress supervision*.

Do **not** add any of the following without an explicit, separate prompt: a
`fallback_model`, `reviewer_chain`, `reviewers` or `secondary_model` field;
automatic model failover (the deferred, **unauthorized** RS2 — it would send the
approved source-derived diff to another model); a third semantic attempt; a
configurable attempt count; a retry prompt in config; a CLI timeout/token
override; streaming or SSE; a backend cancellation call of any kind (LiteLLM,
Run:AI, or otherwise); a second worker, an executor, a worker pool, a worker
registry, a task framework, a process worker, or an asyncio migration; worker
tracking or cleanup infrastructure; or a generic metrics, event-bus, or
resource-policy framework. The **one** daemon worker per semantic attempt added
by FU2 is the entire concession, and it exists only so the main thread can stop
waiting.

> **A verdict is advisory and terminal.** All three verdicts end at a human.
> Never add a fixer, a second reviewer, a retry after findings, patch generation
> from findings, a file edit from findings, a revert or restore, a branch, a
> commit, a push, or a PR. (The one exception is ALPHA-2B-T1's single
> correction round, below: a verdict may make it *available*, but only a human
> begins it, restores the file, consents and approves. The reviewer stage
> itself is unchanged.) (RS1's compact retry is not a counter-example: it
> exists only when a **completed** response carried no usable review at all,
> never to revisit a verdict that was produced.)
>
> **Scope claims truthfully here too.** This command *does* make a model/network
> call, and its verification stage *does* execute repository-controlled code — so
> a blanket `network_called: false` or `commands_run: false` is forbidden for the
> invocation. Keep the `orchestrator_` prefix, scope review-stage claims to the
> review stage, and leave child-process facts inside the embedded verification
> report.
>
> **Redaction is a backstop, not a guarantee.** Never write code or documentation
> claiming the transmitted material is secret-free.

Do **not** add any of the following without an explicit, separate prompt: an
autonomous model-backed implementer; a fixer; a review/fix loop; a second
reviewer, consensus, or voting; multiple reviewer models; full-file or
repository-wide transmission; multi-file review; a prompt audit file; a
persistent review database, queue, or background job.

### What the supervised implementer can and cannot do (ALPHA-P1A / ALPHA-P1B)

Governed by DEC-SUP and DEC-SUP-LIVE (policy §8 and §9). This is a
**supervised, proposal-only** implementer. It is **not** the autonomous
model-backed implementer, which still does not exist and is still not
authorized.

- **Identity.** Role `supervised_implementer`, candidate `SUP-D` = exactly
  `qwen3.8-27b`. It is outside `CANDIDATE_MODEL_IDS`, earns **no** qualification
  credit in either direction, and is not Candidate D's autonomous
  qualification. Never imply that Qwen 3.8 is qualified.
- **A second candidate (P0-MODEL-1, policy §13).** The registry is
  append-only and also holds `SUP-M3` = exactly `minimax-m3`, with the same
  zero credit. A project names exactly one pair, `candidate` **and** `model`.
  - A mixed pair is refused at the gate and by every strict record.
  - H2 and `request_sha256` bind the pair.
  - A reply naming another model is rejected as `model_substitution`.
  - Never add an alias, an automatic choice, a fallback or failover between
    candidates, or a CLI model option.
- **The model proposes file content and nothing else.** It returns the complete
  final text of ONE approved file as `{"content_text": ...}`. AIDO owns the path,
  scope, change type, candidate identity and every word of prose in the approval
  surface. The reply goes through the strict parser (rejected, never repaired),
  an AIDO-assembled `proposed-content.v1`, the unchanged 5E3 generator and an
  in-memory writer-reachability proof, then **stops before human exact-diff
  approval (H6)**. No write, no approval, no apply, no verification, no Git
  write, no commit, push or PR.
- **Exactly two reply envelopes (P0-RECOVERY-T2, policy §12).**
  `supervised_implementer.output_envelope` selects one, matched exactly.
  - `json_content_text` is the default when the field is absent. It is the
    `{"content_text": ...}` object above. Its instructions, golden request
    digests and default config serialization are byte-identical; keep them so.
  - `delimited_file` is opt-in: the complete file as plain text between
    `<<<AIDO_FILE_BEGIN>>>` and `<<<AIDO_FILE_END>>>` lines.
  - Its strict parser extracts the text exactly. It never trims, normalizes,
    repairs or appends. The text must end in the target's own line ending,
    final newline included, and it yields the same `SupervisedImplementerOutput`.
    Diff generation, reachability, the writer and every human approval are
    unchanged.
  - `delimited_file` cannot be combined with `structured_output`, and a marker
    already in the request refuses before anything is sent.
  - The envelope is bound at H2 through `project_config_sha256` and
    `request_sha256`. It is named on the H2 display and in the banner, and
    recorded as provenance `output_envelope`, which is serialized only when it
    is not the default.
- **ALPHA-P1A** is the offline library runner. It accepts exactly
  `httpx.MockTransport`, and no CLI command reaches it.
- **ALPHA-P1B** adds the only live entry points.
  `l2-supervised-implementer-prepare` is offline: it reads no provider
  environment variable and builds no client, and it writes an authorization
  **draft** that grants nothing. `l2-supervised-implementer-run` consumes one
  human-completed, **single-use, per-run** `supervised-implementer-authorization.v1`
  (completed by the human's file edit, or serialized by AIDO only from the
  human's explicit interactive H2 decision — see P0-UX1 below) that binds the
  plan, the config, the target, the exact source bytes, the
  AIDO-observed clean Git HEAD, the exact wire payload, the model, the provider,
  the human-typed endpoint scheme, host and port, the wait bound, the
  evidence directory and the authorization ledger. It expires after 60 minutes.
- **Single use is decided by the durable authorization ledger
  (ALPHA-P1B-FU1), never by run evidence.** `prepare` records a positive
  issuance record (holding a nonce whose SHA-256 the authorization binds) in
  `supervised_implementer.authorization_ledger_dir`, which is outside the
  workspace and disjoint from the evidence directory. `run` consumes it by
  one exclusive create of a tombstone (`O_EXCL` — not `os.rename` or
  `os.remove`, which racing Windows threads can all "win"), then deletes the
  issuance record, destroying the nonce, and transmits only from that settled
  state. A missing, corrupt or mismatched ledger record is refused and never
  read as "unused", so deleting, rotating or archiving evidence, or the
  ledger, cannot restore a spent authorization. Do **not** make evidence, or
  the absence of anything, proof of an unused authorization again. A deliberate
  restore of a pre-consumption ledger copy is outside the threat model (A-19).
- **Gates.** `enabled` plus a **separate** `live_transmission_enabled` (ships
  false); provider exactly `litellm` (D-2; `vllm` is refused on the live path);
  `structured_output` false (D-9); an explicit `attempt_timeout_seconds` (D-4,
  no default); an existing `authorization_ledger_dir` (FU1, no default); and
  both `--transmit-approved-source` and `--real-implementer`.
  Only the five `AIDO_LITELLM_*` names are read, once, after every offline
  check. The model comes from the registry, and transport retries are forced to
  0.
- **Workspace state is AIDO-observed (D-6).** The live path reuses the 5F2C
  writer's read-only Git preflight, unchanged, plus `rev_parse_head`. It brackets
  the 5D2 read with two observations of a wholly clean tree at the bound HEAD.
  No Git operation is added to the fixed set.
- **Exactly one request.** AIDO's own bounded counting transport refuses a
  second request, any URL or body other than the consented one, a status
  outside 2xx/4xx/5xx, a non-identity encoding, and a body over 16 MiB (a
  transport safety limit, never a token budget). The network transport is
  `httpx.HTTPTransport(retries=0, trust_env=False)`, so environment proxies are
  not consulted. The wait bound is AIDO's own deadline with the RS1 wording:
  AIDO's wait ending is not cancellation, and a stall is terminal.
- **Plaintext http** needs both `allow_insecure_http` and the exact per-run
  acknowledgement phrase. It is never a security claim.
- **Evidence** lives under an evidence directory outside the workspace. The
  request and an accepted response are retained locally. A rejected reply is
  recorded by digest and length only. No key, header or base URL is ever
  printed or persisted.
- **The first live run** needs a separate AUTH-PILOT decision (D-10) naming the
  repository, clone and file. Implementation authority is offline only.

Do **not** add any of the following without an explicit, separate prompt: an
autonomous model-backed implementer; a fixer; a retry or a second request
under one authorization (ALPHA-2B-T1's round 2 is a separate request under a
fresh, separately consented authorization, not a retry); a fallback model; a live `vllm` provider; structured output on the live path;
multi-file transmission; a CLI model, endpoint, key, timeout, provider or
envelope option; a third reply envelope, or any trimming, normalization or
repair of a reply; automatic H6 approval; or a real endpoint in code or docs.

### What the task coordinator can and cannot do (ALPHA-2A-T1)

See `docs/ALPHA_2A_TASK_COORDINATOR.md`. It is a **thin, fixed sequence**, not
an orchestration framework and not the DL-4B Alpha driver (which stays offline).

- **One task, one run directory** under a runs root outside the workspace
  (default `%LOCALAPPDATA%\AIDO\runs`). Every AIDO-written file there is
  created exclusively and never rewritten. The stage is **derived from the run
  directory's files every time**; there is no state store and no
  caller-supplied stage.
- **It calls the accepted commands' extracted runners in-process, unchanged**:
  `_run_l2_supervised_implementer_prepare`/`_run`, `_run_l2_apply_approved_file_edit`
  and `_run_l2_review_approved_file_edit` (which runs 5F2D itself). Every gate,
  ordering rule and exit code is theirs. It adds **no subprocess**: do not make
  it spawn `ai-dev-orchestrator`.
- **Four human pauses**: plan approval, implementer consent, exact-diff
  approval, and the final decision (AIDO commits nothing). **Each stage accepts
  exactly its own confirmation flags**, typed by a human on `task-continue`;
  any other flag set refuses with nothing done. Never let one invocation carry
  flags for two stages. **`task-continue` is the sole executor**; `task-approve`
  (below) only records decisions.
- **It never approves or consents on a human's behalf.** The plan and diff
  drafts carry four empty approval strings, and the authorization draft is
  P1B's own. A decision is made either interactively at `task-approve` (the
  normal path) or by the human editing the draft's block (the manual,
  compatible path); see "How a human approves" below. Either way, before
  freezing it refuses any change outside the block, then the accepted strict
  parser decides.
- **The plan draft is deterministic** from the human's title, description and
  one target path. No model plans here.
- **A run is pinned to one project config by SHA-256.** A changed config
  refuses every later step; start a new task.
- **CRLF targets are refused before prepare.** AIDO never normalizes line
  endings; do not "fix" this by normalizing.
- **Single use stays the P1B ledger's.** The coordinator reads the evidence
  directory for display only; deleting it cannot replay an authorization.
- **Evidence.** Each runner's stdout and stderr are recorded byte-exact as
  `steps/NN-<step>.exit-<code>.stdout|.stderr`; the review packet is the review
  step's stdout. `summary.txt` is derived and says it is not evidence. The raw
  reviewer response is still not retained (5F2E).
- **`task-doctor` is read-only.** It reads exactly one environment value (the
  configured reviewer provider's base URL name) and only the *presence* of the
  key name, derives the `controlled_review.endpoint` block with the reviewer's
  own httpx parse, and **prints** it for a human to paste (D-1). It never writes
  the config, and the endpoint authorization is never derived at run time.

Do **not** add any of the following without an explicit, separate prompt: a
model planner stage; multi-file tasks; a fixer or review/fix loop (beyond
ALPHA-2B-T1's one human-initiated round); automatic approval or consent;
config writing; per-run endpoint derivation; Git writes; a generic
workflow/DAG engine; or DL-4B integration.

### How a human approves (P0-UX1, D-2′)

See `docs/ALPHA_2A_TASK_COORDINATOR.md` §4 and §10, and policy §11 (PO-UX-1,
PO-UX-2, PO-UX-3). D-2′ amends D-2 ("approval stays a human file edit") and
nothing else.

- **`task-approve --run-dir <run>` is the normal interactive interface.** It
  works only at `plan_approval` (H1), `implementer_consent` (H2),
  `diff_approval` (H3), `round2_implementer_consent` and `round2_diff_approval`,
  only on a terminal, only with the pinned config digest unchanged, only on
  AIDO's untouched draft, and only when no decision exists for it yet. It shows
  the complete artifact, escaped, and what approving it leads to.
- **Each is a separate human decision about one exact artifact.** H1 plan, H2
  source transmission, H3 exact diff, and round 2's own H2 and H3 never satisfy
  one another; a decision for one stage, round, run or draft never satisfies
  another.
- **Approve / Reject / Cancel are explicit.** The human types `approve` or
  `reject`; anything else — an empty line, EOF, Ctrl-C — cancels and records
  nothing. `reject` is a recorded, terminal decision: it ends the task in round
  1 (`rejected`) or the correction round in round 2 (`round2_rejected`).
- **H2 needs more than `approve`.** After `approve` the human independently
  types the expected endpoint as `scheme://host:port`; AIDO never displays,
  prefills or derives it (DEC-SUP-LIVE A-2 is preserved). `task-approve` reads
  exactly one environment value, `AIDO_LITELLM_BASE_URL` — never the key, and it
  never displays the URL — and compares it by P1B's own `check_live_endpoint`;
  a mismatch records nothing. The human then confirms the transmission
  separately (`transmit`), and for `http` the plaintext risk separately
  (`plaintext`, under a `NOT TLS-ENCRYPTED` banner).
- **AIDO generates the block only after explicit human approval.** From a
  re-validated decision, and only inside that stage's own `task-continue`, AIDO
  serializes the block the strict parser requires: the stage's fixed approval or
  consent text, AIDO's own clock as the timestamp, `source: "manual"`, the
  observed local account name (an observation, **not** an authenticated
  identity), and for H2 the displayed `binding_sha256`, the human-typed endpoint
  and the plaintext acknowledgement only if it was confirmed. The unchanged
  strict parsers and P1B's run-time checks (endpoint comparison, TTL, ledger
  single use) still decide.
- **Decision records are write-once** (`12-plan.decision.json`,
  `20-/50-authorization-<n>.decision.json` and `.consented.json`,
  `32-/62-diff.decision.json`), created atomically and bound to the run, the
  config, the round, the stage and the exact draft bytes displayed. They are
  re-validated before every consequential action; a stale, mismatched, replayed,
  unaccounted-for or unreadable record derives `decision_record_invalid` (or
  `round2_decision_record_invalid`) and is never repaired or replaced.
- **The manual JSON edit remains a compatibility option.** One decision cannot
  mix the two paths.
- **No inferred, default, pre-selected, carried-over, reused or model-generated
  approval or consent — ever.** No model output reaches a decision.
- **No automatic Git commit, push or deployment.** The final decision stays a
  human's, done by hand.
- **Not claimed:** that the account name identifies a person, that a TTY proves
  a human is present, or that a same-account process cannot forge a decision
  (A-19).

### What the correction round can and cannot do (ALPHA-2B-T1)

See `docs/ALPHA_2A_TASK_COORDINATOR.md` §9 and policy §10 (PO-1, PO-2, PO-3).

- **Exactly one round, human-initiated.** It is offered only after round 1
  ends in a valid `changes_requested` packet, or in verification exit 2 with a
  valid `verification-failed` report and a trusted workspace. Never for
  `approve`, `needs_human_review`, exit 3, exit 4, a refusal or a malformed
  record. The offer itself calls nothing; `--begin-correction-round` and
  `--decline-correction` only record the human's choice. There is no third
  round and no retry after a completed round-2 verdict.
- **The human restores, AIDO never does.** No `git restore`, reset, stash,
  clone, branch or worktree is added; the fixed Git set is unchanged. AIDO
  prints the restore command with the warning that it discards the uncommitted
  candidate, and its round-1 evidence stays in the run directory.
- **Round 2 regenerates the complete file from the original baseline.** The
  request carries an optional `correction` **data** object (previous approved
  diff, AIDO-observed verification facts, untrusted reviewer findings). With
  no correction, a default-envelope (`json_content_text`) request is
  **byte-identical** to Alpha 2A; keep it so. A `delimited_file` project uses
  the delimited instruction for both rounds. The
  correction is in-process only: no CLI option on the P1B commands reaches it.
- **Bound to round 1, rebuilt from evidence.** The correction is built only
  from recorded round-1 evidence, pinned by digest in `40-correction.json`,
  and rebuilt and compared at both the prepare and the run boundary. P1B
  refuses a correction whose baseline (target, source digest and size, HEAD)
  is not what it observes, and the authorization's `request_sha256` binds the
  correction. A round-2 authorization must repeat round 1's identity fields
  and must be fresh. Never re-baseline a task silently.
- **Round-scoped records.** Round 2 uses `50-`/`60-`/`61-` files, `-r2` steps
  and `summary-r2.txt`; a round-1 authorization, approval or review is never
  round-2 authority.
- **Redaction is a backstop.** The transmission copy is redacted and has
  workspace-path spellings replaced; the original evidence is never modified.
  Never claim the transmitted material is secret-free.

Do **not** add any of the following without an explicit, separate prompt: a
second correction round; an automatic correction without the human's begin
decision; an AIDO-performed restore; a correction from anything other than
recorded evidence; structured output or a token budget for the correction
request; or a correction for any other result than the two eligible ones.

### What Workspace Mode can and cannot do (WS-1)

See `docs/WS_1_WORKSPACE_MODE.md`. The PO approved amendments WS-A1 to WS-A9
on 2026-12-18. Workspace Mode is a `workspace:` block in a schema v3 planning
profile. It switches what the agent session's workspace is and how the session
is authorized; the planner, implementer, AIDO verification, bounded
correction, independent review, final human decision and recovery are the
released ones. Controlled Mode (every profile without `workspace:`) is
unchanged.

- **The snapshot is the working tree as it is (WS-A1, WS-A4).**
  - It holds the tracked files with their uncommitted changes, plus the
    untracked files Git does not ignore.
  - It is built from the existing read-only `ls_files_stage` and
    `status_porcelain` operations, after the same configuration and index
    gates. **No Git operation was added.**
  - Always excluded: `.git`, environments, caches, credential files and
    directories, local databases, symlinks, junctions, and anything under a
    reparse point. The profile's `workspace.exclude` patterns are excluded too.
  - Excluded files are never copied, so no model can read them.
- **Apply binds each file, not the tree (WS-A1).**
  - A modified file is written only if it still has its snapshot bytes.
  - A new file is created only where nothing exists, and never inside an
    existing directory the snapshot left out.
  - HEAD may move and the tree need not be clean. Never add a clean-tree or
    HEAD requirement back for this mode, and never overwrite a file whose
    bytes moved.
- **The scope is the whole workspace (WS-A2).**
  - Any UTF-8 snapshot file may be changed and new files created anywhere,
    except protected paths, `.git`, excluded names and unsnapshotted
    directories. A violation fails the session closed.
  - The plan guides; there are no run-time scope-expansion decisions.
  - A plan must name at least one verification target (WS-A9).
- **One workspace authorization (WS-A3).**
  - It is valid for one task (12 hours) or persistent (90 days), and is
    revocable. Its subject is the canonical root, the endpoint, transport TLS,
    the model set, the exclusion version, the exclude patterns and the
    protected paths. Any change makes it stale.
  - Plaintext http needs its own separate yes.
  - Under it, planning and the session approval are recorded without a
    prompt. The approval says it came from the authorization, and the run
    re-checks it before reading the credential.
  - The plan `ok` and the final accept stay human decisions. It never grants
    other destinations, network access, Git writes, deployment or production
    access.
- **The project interpreter may live in an always-excluded environment
  directory of the workspace (WS-A5)**: `.venv/`, `venv/`, `.tox/`, `.nox/`.
  - For AIDO's own verification, 5F2D's requirement 4 is not applied to these
    directories in this mode; requirements 1-3 are.
  - Do not change `validate_verification_executable` itself.
- **Guard v6 (WS-A6), now v7 (WS-A18)**:
  - v7 adds only the optional `external_read` rules; without them every v6
    policy decides exactly as before
  - a root create entry `""`
  - `create_excluded_dir_names`, `create_excluded_name_globs` and
    `create_excluded_dir_prefixes`
  - every v5 policy decides exactly as before. AIDO's own scope check remains
    the authority.
- **CLI (WS-A7, WS-A8).**
  - `agent-do --workspace <folder>`, with `--python` on first use.
  - `agent-workspace` covers `--setup`, `--init` (with `--exclude` and
    `--mandatory-test`), `--check`, `--authorize` and `--revoke`. It is
    offline: no model call and no workspace write.
  - Machine defaults and per-workspace profiles, runs and authorizations
    live under `%LOCALAPPDATA%\AIDO\`.
  - The endpoint authority is copied from an operator-written project or
    typed, never derived from the environment.

> **Not a sandbox. File tools are confined; executed code is not, unless
> the profile opts into WS-A17, and even then only its WRITES to ordinary
> files are refused.**
>
> - **Model file tools** (read/ls/grep/find/edit/write) are confined to AIDO's
>   copy by the guard, and there is no shell. The guard is a policy inside the
>   Pi process, running as the operator's account. It is not an OS boundary.
> - **Code that runs as a process is not confined.** That is the
>   implementer's `aido_run_command` and AIDO's step, integration and
>   post-apply verification. They run the project's code and the code the
>   implementer just wrote, as the operator's account, with a minimal
>   environment and no credentials. Nothing stops that code from reading
>   outside the workspace, writing where the account can, using the network or
>   leaving processes behind.
> - It runs **before** any review, and after acceptance it runs again in the
>   real folder.
>
> **WS-A17 (`workspace.confine_commands: low_integrity`, opt-in)** runs every
> workspace command at Windows Low integrity in a kill-on-close job. It is
> **integrity-level write protection, not strict directory isolation**: Windows
> refuses writes to objects labelled Medium or higher, which ordinary files are
> by default. Low-writable places outside the workspace stay writable
> (`AppData\LocalLow`, folders labelled Low, FAT/exFAT volumes). Every process
> it started ends with it. **Reads and network access are not restricted.** Say
> exactly that. AIDO never relabels the user's folder.
>
> Never claim more, and never write that it refuses every write outside the
> workspace. Strict folder isolation (AppContainer, a separate low-privilege
> account, Windows Sandbox) and whole-computer WRITE access are **unfinished
> capabilities**, not implemented. See `docs/WS_1_WORKSPACE_MODE.md` section 3.

#### Workspace Mode extensions (WS-A10 to WS-A19)

See `docs/AIDO_PRODUCT_DELIVERY_PLAN.md` section 2. All of them exist only in
Workspace Mode. A single-endpoint, single-reviewer, single-step Workspace Mode
profile keeps the WS-1 layout and behaviour.

- **Endpoints and catalog (WS-A10).** `endpoints.<id>` holds a structured
  authority plus `api_key_env`, the NAME of the key's variable; no URL string
  or key is stored. `agent-endpoints` keeps the machine registry and runs
  discovery: one `GET <base>/models` per endpoint, with that endpoint's own key
  and no project content, no redirects, no environment proxy. This is a
  network call that is not inference. A keyless endpoint gets the placeholder
  `no_api_key`, which is never authentication.
- **Role team (WS-A11).** Each role names `model@endpoint`, and the identity
  is the pair. Each Pi process gets only its own role's base URL and key. The
  authorization subject binds every destination and the reviewer list, so any
  team change makes it stale. Nothing ever switches endpoints or models on
  error.
- **Multiple reviewers (WS-A12).** This is the one exception to "no second
  reviewer, no consensus", and only in Workspace Mode.
  - `additional_reviewers` allows up to 3 more reviewers, each required (the
    default) or advisory.
  - Each reviews the same verified copy independently, with the released
    prompt, attempts and strict parser.
  - Amended 2026-12-21: a reply that is, as a whole, ONE Markdown JSON fence is
    unwrapped before the unchanged strict parser
    (`review_team.review_reply_text`), and the attempt records
    `reply_envelope`. Workspace Mode only. Never extract JSON from prose, and
    never repair, complete or merge a reply. The 5F2E reviewer and Controlled
    Mode still reject a fenced reply.
  - AIDO merges findings deterministically: only exact equivalents merge, the
    highest severity is kept, and everyone who raised a finding is listed.
  - The gate passes only when every required reviewer returns a valid
    `approve`. A missing, stalled or invalid required review is `incomplete`,
    never approval.
  - Acceptance (R-BETA-1): an incomplete team review is evidence only. Every
    required (endpoint, model) needs a valid review of the exact candidate
    (`review_team.completeness`). Otherwise only `review` (the missing
    reviewers) or the labelled, separately confirmed
    `accept-incomplete-review` is offered. Never count incomplete evidence as a
    review.
- **Clarification (WS-A13).** The planner's questions block implementation.
  The human's answer goes back to the planner, which re-plans (at most 5
  rounds). A skipped question never disappears: it stays UNRESOLVED in the
  plan, is confirmed again by name at `ok`, and is carried to the implementer
  and the reviewers as unresolved.
- **Multi-step (WS-A14).**
  - The planner may add 2 to 8 ordered `steps`. The human approves them once
    with the plan, or chooses `steps off`. They are frozen as `task_steps`,
    each with a fixed verification argv.
  - Each step runs the released round loop with its own budget. **A step
    advances only when every required reviewer approved that step's verified
    candidate.** Any other ending stops the run.
  - The last step's reviewers receive the COMPLETE task diff, every step
    combined against the original snapshot, so the final approval covers the
    cumulative change. Do not narrow it back to the last increment.
  - After the last step AIDO verifies the combined candidate with the task's
    verification (integration). One final human decision follows. The apply is
    unchanged.
  - There is no automatic re-planning.
- **Review recovery and resume (WS-A15).**
  - When a required reviewer fails, times out or returns unusable output, the
    human may run **only those reviewers** again on the same verified candidate
    (at most twice per review). Valid reviews are kept and never repeated.
    **AIDO never retries on its own**: a timed-out request may still be running
    on the model server.
  - A multi-step run whose review stays incomplete pauses. It writes no result
    record, and its stage stays `run_incomplete`.
  - Every Workspace Mode run records write-once checkpoints of each verified
    candidate and each reviewer result. `agent-do --run-dir` or `agent-run`
    resumes a paused or interrupted run at its actual stage: approved steps
    are kept, and a checkpointed candidate is verified again before its
    missing reviews run.
  - A reviewer-only session has exactly one destination (R-BETA-2): shown,
    consented to, frozen, recorded and used from
    `session.role_destination`. Never show `provider.endpoint` for a role that
    names another endpoint.
  - A resume re-checks the workspace authorization, the harness and the
    baseline before it reads any credential. Controlled Mode runs still cannot
    resume.
  - The last step's reviewers receive the COMPLETE task diff (see WS-A14).
- **Optional Tester (WS-A16).** `tester: model@endpoint`, pytest projects
  only. Before each implementation it may only CREATE new test files under the
  test prefixes (guard plus an AIDO re-check of the whole copy). AIDO runs them
  first and records the result, adds them to every later verification, and
  stops the run if the implementer changes them. The protection covers the
  whole task (R-BETA-3): earlier steps' tests keep their original digests
  through later steps, corrections, resume, integration and acceptance. Absent: no model call.
- **Command confinement (WS-A17).** Opt-in, above. The launcher is
  `ai_dev_orchestrator.agent.lowil`; labels are verified before anything runs.
- **Whole-computer READ (WS-A18).** Opt-in `workspace.access:
  whole_computer_read`, separately typed `whole-computer` at authorization.
  Only `read`/`ls` outside the workspace; the snapshot exclusions, credential
  stores, browser profiles and AIDO's home are refused. Never writes outside.
- **Ordinary folders (WS-A19).** `workspace.vcs: none`: a filesystem-walk
  snapshot with the same exclusions, no Git command, per-file apply pins.

Do **not** add any of the following without an explicit, separate prompt:
Git writes of any kind; deletion or rename of workspace files; a shell for any
role; transmission to any destination other than the
authorized endpoints; automatic acceptance; or weakening the exclusions, the
per-file apply binding or the authorization subject. For the extensions, also
not:
- an automatic reviewer retry, or any retry after a stall;
- a fallback or substitute reviewer or endpoint;
- reusing a review for changed bytes;
- more than 8 steps or an unbounded loop;
- automatic re-planning of later steps;
- Tester writes to production code or to existing tests;
- whole-computer WRITE access, or a claim that confinement is directory
  isolation or restricts reads or network access.

**This repository is public.** Never commit live evidence, real endpoints or
notes about a business repository's sensitive content. Live evidence stays in
the Git-ignored `experiments/ws_live_acceptance/evidence/` and `work/`, and
operator notes in the Git-ignored `operator-local/`.

## Role split

- **ChatGPT** = architect / planner / reviewer / prompt writer.
- **Claude Code** = implementation tool for this orchestrator project.
- Claude Code **must not broaden scope** beyond the current prompt. Do exactly
  what the active task asks — no speculative extras.

## Current non-goals

None of the following are implemented, and none may be added unless a future
prompt explicitly asks:

- No **GitHub writes**. Read-only issue inspection exists; nothing posts,
  labels, branches, commits, pushes, or opens a PR.
- No **general file editing engine**. The Phase 5F2C writer applies **one**
  approved `modify` diff to **one** tracked file and refuses everything else; it
  is not a general editor and must not grow into one here.
- No **command execution engine**. There is no shell anywhere, no command string,
  no chaining, no pipeline, no redirection, no install or package-manager action,
  and no model-proposed command. `required_verification` remains planner prose
  and is **never** command authority. Exactly two subprocess capabilities exist,
  and neither is a general executor: the Phase 5F2C writer's **fixed, read-only**
  Git inspection set, which is part of that writer's own correctness contract
  (ALPHA-P1B reuses its read-only preflight, unchanged, to prove the source
  state it binds; no operation was added); and Phase 5F2D's single
  project-config-authorized verification invocation.
  Neither may grow into a general executor here.
- **Project verification execution exists, in exactly one narrow form.** Phase
  5F2D's `l2-verify-approved-file-edit` launches **one** absolute executable
  named by the `controlled_verification` opt-in (ships disabled), with an exact
  configured argv, once, bounded. It runs repository-controlled code by design —
  **controlled invocation, not a sandbox** — and must never claim otherwise.
- **Reviewer integration exists, in exactly one narrow form** (Phase 5F2E,
  supervised by 5F2E-RS1, with two selectable backends since 5F2E-V1 and an
  optional vLLM-only generation constraint since 5F2E-V2). Besides it, the
  only other model-backed role is the **supervised, proposal-only** implementer
  (ALPHA-P1B). Two *providers* is not two *reviewers*: exactly one
  project-configured model reviews, over exactly one project-configured backend.
  There is **no fixer**, no review/fix loop (except ALPHA-2B-T1's one
  human-initiated correction round), no second reviewer, no consensus (except
  Workspace Mode's WS-A12 reviewer team, above), no
  fallback model, no provider failover, and no **autonomous** model-backed
  implementer. A reviewer verdict is advisory and ends
  at a human. The only application-level second model call **within one
  authorization or one review** is RS1's
  **one** bounded compact retry, which fires only after a **completed** response
  carried no usable review at all — never after a timeout, and never to revisit a
  verdict that was produced. (ALPHA-2B-T1's round 2 is a separate implementer
  request under a fresh, human-consented authorization.)
- No **agent logic** beyond that one reviewer role and its bounded attempt
  policy, and the one-shot supervised implementer request. RS1 is resource-budget supervision of a one-shot reviewer, **not** an
  agent-loop supervisor, and must not grow into one here.
- No LangGraph / CrewAI / AutoGen / n8n (no agent framework).

Real model calls exist only behind the four explicitly gated commands
(`real-llm-smoke-test`, `generate-model-plan`, `l2-review-approved-file-edit`,
`l2-supervised-implementer-run`). `task-continue` (ALPHA-2A-T1) reaches the last
two only through their own extracted runners, with the same flags typed by a
human; `task-approve` (P0-UX1) calls no model and executes nothing. The
P1 agent session's model calls run through `agent-run` / `agent-do` /
`agent-plan` behind `--transmit-approved-source --real-agent`; WS-1's
`agent-workspace` and WS-A11's `agent-team` call no model. WS-A10's
`agent-endpoints --refresh`/`--test` sends one model-list request per endpoint
(discovery, no inference, no project content). Nothing
else may call a model, and no model output may ever select a path, a
command, an executable, or a file to change.

## Coding discipline

- One phase at a time.
- Do not implement future phases early.
- Tests are required for implementation phases.
- **Do not commit or push unless the user explicitly asks.** The user handles
  git commit and push manually.
- Prefer **fail-closed refusal of an unsupported case** over generalizing (see
  the design doc §27). Rejecting an input is a legitimate, preferred answer.
- Any test that exercises the writer, the verifier, or Git must use a **synthetic
  repository under pytest `tmp_path`**. Never test against a real target project.
  A verification test's program must likewise be a **synthetic script written
  under `tmp_path`**, never a real project executable.
- Any test that exercises the reviewer or the supervised implementer must use
  the existing mockable LiteLLM client path with `httpx.MockTransport`. **No real model call and no socket in
  the test suite**, and no API key is ever needed to run it.

## Safety principles

- **Workspace boundary enforcement is core** to this project.
- Model roles (implementer / reviewer / fixer) must be **configurable**.
- **No external paid AI API by default.** Internal LiteLLM is the intended
  default provider; OpenAI / Anthropic / Copilot / Codex are optional, future,
  and disabled by default.
- **Secrets must only come from environment variables** — never stored in files.
