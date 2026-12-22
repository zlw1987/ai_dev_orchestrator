# WS-1 Workspace Mode

> **Extensions:** WS-A10 to WS-A15 (endpoints and catalog, role teams, multiple reviewers, clarification, multi-step execution, review recovery and resume) are approved by the Product Owner and were exercised live on 2026-12-19 on a disposable synthetic project. WS-A16 to WS-A19 (Tester, command confinement, whole-computer read, ordinary folders) have the PO's approval in direction; only WS-A17 was exercised live. See [AIDO_PRODUCT_DELIVERY_PLAN.md](AIDO_PRODUCT_DELIVERY_PLAN.md).

**Status: IMPLEMENTED in the development tree, uncommitted. Not installed and
not promoted.** Live use so far: the disposable synthetic project only, with
Claude Code as the operator. The Product Owner
**approved the contract amendments WS-A1 to WS-A9 (section 6) on
2026-12-18.** `CLAUDE.md` now carries the Workspace Mode section. Independent
review, commit, promotion and the Product Owner's own acceptance are still
pending.

## 1. What it is

You point AIDO at a folder and type a task:

```cmd
ai-dev-orchestrator agent-do --workspace C:\dev\SomeProject --transmit-approved-source --real-agent
```

AIDO then works on that folder as it is, with no onboarding, no hand-made
profile, no file lists, no clean tree and no export step.

1. **Profile.** On first use AIDO writes a small workspace profile from what it
   discovers. It reads files only and runs nothing. It finds the interpreter
   in `.venv`/`venv`, pytest or unittest, the test folders, and the repository
   instruction files, which are protected by default. Endpoint, models and
   Pi harness come from the one-time machine defaults
   (`agent-workspace --setup`). You can edit the profile; AIDO never rewrites it.
2. **Authorization.** If the workspace has no valid authorization, AIDO asks
   for **one**. It covers this task or is persistent for 90 days, and either
   can be revoked. It names the workspace root, the model service endpoint and
   the model identities, what is sent and what is not (the task, the plan,
   the list of file names and the files the models choose to read; never the
   whole workspace at once), and the transport risk.
   Plaintext http needs one additional yes.
3. **Planning.** The planner reads AIDO's disposable copy of the workspace.
   You see the plan and type `ok`, or adjust it with the existing plan commands.
4. **Implementation.** The implementer works in its own copy with no further
   prompts. It may change any text file and create files anywhere, beyond the
   planned ones. It runs the tests, AIDO verifies in a fresh copy, at most 2
   correction rounds follow, and a different model reviews independently.
5. **Your decision.** You accept or reject the exact diff, which contains only
   the task's own changes, measured against the snapshot. Accept writes those
   files into the folder, uncommitted. AIDO then re-runs the verification there.

`agent-do --run-dir <run>` continues a session at its actual incomplete stage
without repeating completed work. That includes a run that was interrupted or
paused while it was running (WS-A15): approved steps are kept, and a recorded
verified candidate is verified again and only its missing reviews run.

The released **Controlled Mode** (project profiles, clean tree, planned file
scope) is unchanged and remains the default for every existing profile.

## 2. What the workspace is

- **The snapshot.** Every file Git does not ignore: tracked files with their
  uncommitted changes, and untracked files. It is taken from the existing
  read-only `ls-files --stage` and `status --porcelain` operations, after the
  same configuration and index gates. No Git operation was added.
- **Always excluded.** These are never copied, read by a model or changed:
  - `.git/`
  - virtual and test environments, `node_modules/`, caches
  - credential directories (`.ssh/`, `.aws/`, …)
  - credential files (`.env*` except `*.example`/`.sample`/`.template`/`.dist`,
    keys, key stores, `.npmrc`, `.pypirc`, `.netrc`, `credentials*`, `secrets.*`)
  - local databases (`*.sqlite`, `*.sqlite3`, `*.db`)
  - symbolic links, junctions, and anything under a reparse point
- **Profile exclusions.** `workspace.exclude` patterns add your own
  restrictions, for example organizational data rules (section 7).
- **Changes.** Any UTF-8 file may be changed, except protected paths. Binary
  files are copied and can be read, but not changed.
- **New files** may be created anywhere, except:
  - protected paths
  - `.git`
  - excluded names
  - inside an existing directory the snapshot left out (an ignored build or
    environment directory, for example)
- **Your pre-existing changes are kept.** Each accepted file is written only
  if it still holds its snapshot bytes. A new file is created only where
  nothing exists. A file you edited meanwhile is never overwritten. HEAD may
  move, and nothing is staged or committed.
- **Edits you make during a run** to other files are kept and reported.
  Post-apply verification counts as failed only when the verification itself
  changes files.

## 3. The real boundary: file tools are confined, executed code is not

Workspace Mode has two kinds of activity, with very different boundaries.

**1. What a model does through its tools is confined to AIDO's copy.** The
planner, implementer and reviewers read, search, edit and write only through
Pi's file tools. AIDO's guard checks every call against the policy before it
runs: `..`, absolute paths and junctions are resolved to their real path
first, and anything outside the copy, under `.git`, excluded or protected is
refused. There is no shell tool. The guard is a policy inside the Pi process
(node, running as your account), **not an operating-system sandbox**. A defect
in Pi or the guard would not be contained by Windows.

**2. Code that runs as a process is NOT confined.** Two things execute code:

- the implementer's `aido_run_command` tool (only the profile's fixed argv plus
  validated test ids, `shell: false`, cwd in the copy);
- AIDO's own verification: each step's check, the integration check, and the
  re-run in your real folder after you accept.

What they run is the project's code **and the code the implementer just
wrote**, including new tests. By default it runs as your Windows account, with a minimal
environment (no AIDO key, no credential variables) and a bound on AIDO's wait.
**Nothing stops it from reading files outside the workspace, writing anywhere
your account can, using the network, or starting processes that outlive the
run.** It also runs **before** any reviewer or human has seen it: the
implementer runs tests during its turn, and AIDO verifies before the review.
After you accept, the verification runs again inside your real folder. This is
controlled invocation, not a sandbox. Strict isolation to the workspace folder
would need an AppContainer, a separate low-privilege account or Windows
Sandbox. **None is implemented: strict folder isolation is an unfinished
capability.**

| Boundary | Enforced by | Status |
|---|---|---|
| Model file tools (read/ls/grep/find/edit/write) stay inside AIDO's copy | Pi guard; `..`, absolute paths and junctions resolved first | **enforced inside Pi** (tested, including a junction to a folder outside); not an OS boundary |
| No shell; commands are the profile's fixed argv plus validated test ids, cwd in the copy | guard, `aido_run_command` | **enforced** for what may be *started* |
| What a started command or verification *does* (file access outside the workspace, network, child processes) | nothing | **NOT enforced**: your account, minimal environment, no credentials; runs before review |
| Excluded files never reach a model | not copied at all | **enforced** |
| Writes land in the real workspace only after your accept, pinned per file | `apply_accepted_changes` | **enforced** |
| No `.git/`, credential names or ignored-directory creation | guard v6 and AIDO's own scope check (the authority) | **enforced** (scope violation fails the session closed) |
| Model traffic goes only to the authorized endpoints | the authorization subject (every endpoint a role uses) and each role's own Pi model configuration | **enforced for AIDO and Pi**; executed code (row 3) can still use the network |

**3. Optional integrity-level write protection for executed code (WS-A17,
2026-12-19; wording corrected 2026-12-21).** With
`workspace.confine_commands: low_integrity` every command above (the
implementer's `aido_run_command`, every verification, and the post-apply check
in your folder) runs at Windows **Low integrity** inside a job object with
**kill-on-close**. AIDO labels only its own copy and a per-run temp directory
Low and verifies the label before anything runs; your folder is never
relabeled. Windows then refuses the command writes to objects with a Medium or
higher integrity label. Ordinary files have that by default, so your other
files are protected, and so is your folder during the post-apply check. Every
process the command starts ends with it.

**This is not strict directory isolation.** AIDO enforces no list of allowed
folders here; Windows compares integrity levels. Anything outside the
workspace that accepts Low-integrity writes stays writable, for example:

- `%USERPROFILE%\AppData\LocalLow`;
- any folder labelled Low, including the copies of AIDO's other confined runs;
- volumes without integrity labels, such as FAT or exFAT drives;
- whatever another program or a network service does on the command's behalf.

**Reads and network access are not restricted at all.** A test suite that writes into the project folder
or the user profile fails under it, and AIDO reports that as a failed check.

| With `confine_commands: low_integrity` | Enforced by | Status |
|---|---|---|
| Writes by executed code to Medium or higher labelled objects (ordinary files) | Windows mandatory integrity | **enforced by Windows** (tested; live-exercised in runs 3 and 3b) |
| Writes by executed code to Low-writable places outside the workspace | nothing | **NOT enforced** (a test shows such a write succeeding) |
| Processes left behind by executed code | job object, kill-on-close, no breakaway | **enforced by Windows** (tested: a grandchild ends with the command) |
| Reads and network by executed code | nothing | **NOT enforced** |

**4. Whole-computer READ (WS-A18, opt-in).** With `workspace.access:
whole_computer_read` the models' `read` and `ls` tools may also read files
outside the workspace that your account can read (guard v7; the snapshot's
credential, database and environment exclusions, `.ssh`/`.aws`-style
directories, Windows credential stores, browser profiles and AIDO's home are
still refused). What they read is sent to the model destinations. Writes stay
in AIDO's copy. It needs the separately typed word `whole-computer` at
authorization.

## 4. Authorization

- **Record.** `authorization.json` in the workspace's AIDO folder
  (`%LOCALAPPDATA%\AIDO\workspaces\<name>-<hash>\`), or held only for the task.
- **Subject.** Canonical root, recursive access, the endpoint
  (scheme/host/port/base path), transport TLS, the set of model identities,
  the built-in exclusion version, your exclude patterns and the protected
  paths. A change to any of them makes the authorization **stale**, so AIDO
  asks again.
- **Use.** Planning, the session approval, correction rounds and reviews of a
  task proceed under it without further confirmation. Each recorded session
  approval says it came from the authorization. The run re-checks the
  authorization before it reads the credential, so revoking it stops a run
  that has not started.
- **What it does not grant:** other destinations, network access, Git commits
  or pushes, deployment, production systems, deletions. The plan confirmation
  and the final accept stay human decisions.

## 5. Commands

```cmd
ai-dev-orchestrator agent-workspace --setup --from-project aido-self
```

```cmd
ai-dev-orchestrator agent-workspace --init --workspace C:\dev\SomeProject
```

```cmd
ai-dev-orchestrator agent-workspace --check --workspace C:\dev\SomeProject
```

```cmd
ai-dev-orchestrator agent-workspace --authorize --workspace C:\dev\SomeProject
```

```cmd
ai-dev-orchestrator agent-workspace --revoke --workspace C:\dev\SomeProject
```

```cmd
ai-dev-orchestrator agent-do --workspace C:\dev\SomeProject --task-file task.txt --transmit-approved-source --real-agent
```

- `--setup` copies endpoint, models and harness once from an existing project.
  To type them instead, use `--endpoint scheme://host:port/base`.
- `--init` is optional: `agent-do --workspace` does it on first use. Add
  `--python <path>` when the folder has no `.venv`/`venv`.
- `--check` is read-only.
- `--authorize` grants a persistent authorization; `agent-do` asks when there
  is none.
- `agent-do --workspace .` works in the current folder.

## 6. Contract amendments (approved by the Product Owner, 2026-12-18)

The code is written so that nothing changes for Controlled Mode. These are the
amendments Workspace Mode itself requires:

- **WS-A1 Clean tree and HEAD binding** (P1-AGENT-1 workspace contract). A
  Workspace Mode session starts from a dirty tree. Apply binds each file to its
  snapshot pre-image instead of a clean tree at an unchanged HEAD.
- **WS-A2 Scope** (P1-AUTOPLAN-1 task-scope contract). The plan is guidance.
  The session's ceiling is the whole workspace, minus protections and
  exclusions, without run-time scope-expansion decisions.
- **WS-A3 Authorization** (DEC-AGENT-1 session approval; PO-AMEND-UX1 prompts;
  planning consent). One workspace authorization, for the task or persistent
  and revocable, replaces the per-task planning approval and the per-session
  approve/transmit/plaintext prompts in Workspace Mode. The plan `ok` and the
  final accept are unchanged.
- **WS-A4 Untracked files.** They are copied and may be read and transmitted
  (previously tracked files only).
- **WS-A5 Command executables.** The project's interpreter may live in an
  always-excluded environment directory of the workspace (`.venv/`, `venv/`,
  `.tox/`, `.nox/`). Previously no executable could be inside the workspace.
  For AIDO's own verification runs, 5F2D's requirement 4 (outside the
  workspace) is not applied to these directories in Workspace Mode;
  requirements 1-3 are. The 5F2D function itself is unchanged.
- **WS-A6 Guard v6.** Same decisions for every v5 policy. Runs staged under v5
  are refused with `harness_changed`, as with GA-1.
- **WS-A7 CLI.**
  - New offline command `agent-workspace`. The shipped-command lists in four
    tests were updated.
  - `agent-do` gains `--workspace` and `--python`.
  - No new model-calling command: `agent-do` was already gated.
- **WS-A8 Machine defaults and workspace folders** under `%LOCALAPPDATA%\AIDO\`.
  The endpoint authority is still never derived from the environment: it is
  copied from an operator-written project or typed.
- **WS-A9 Planning rule.** In Workspace Mode a plan must name at least one
  verification target.

`CLAUDE.md` carries them in its "What Workspace Mode can and cannot do" section.
WS-A10..A19 (endpoints, role teams, multiple reviewers, clarification,
multi-step execution, review recovery and resume, Tester, command confinement,
whole-computer read, ordinary folders) are recorded in
[AIDO_PRODUCT_DELIVERY_PLAN.md](AIDO_PRODUCT_DELIVERY_PLAN.md) section 2.

## 7. Setting up a real business repository

A repository with sensitive content needs its own `workspace.exclude` list and
`mandatory_targets`, chosen by its owner. Keep that list, and any note about
where sensitive content sits, **outside this repository, which is public**: the
workspace profile lives under `%LOCALAPPDATA%\AIDO\workspaces\`, and operator
notes belong in the Git-ignored `operator-local/` folder. `agent-workspace
--check` shows what the snapshot contains and what is excluded, without any
model call. Whether an exclusion list is sufficient is the owner's
data-authorization decision; a name-based or value-based scan is not a
guarantee.

## 8. Test evidence

`tests/test_ws1_workspace_mode.py` (offline, 46 tests; with the P1 agent, CLI and command-list suites 1209 passed on 2026-12-18): synthetic Git
repositories with uncommitted, untracked, ignored, credential and database
files; the scripted fake Pi through the real launch path; the real guard under
Node. It covers:

- config rules and the built-in and profile exclusions
- the snapshot of a dirty tree, writing nothing; Controlled Mode still refuses
  a dirty tree
- junction exclusion; size limits
- end to end through `agent-do --workspace` and through the library:
  - unplanned files are changed and created without prompts
  - an untracked module reaches the verification copy
  - excluded files are absent from every copy
  - the human's README edit and untracked notes survive the accept
  - nothing is committed
- the human's concurrent edits:
  - one to the same file refuses the apply and writes nothing
  - one elsewhere is kept and reported
- creations in `.git`, an ignored directory or under a credential name fail
  closed; a protected-file change fails closed
- authorization:
  - none means no planner launch
  - persistent grant, reuse, stale on any subject change, expiry, revoke
  - plaintext needs its own yes
  - revoking between approval and run stops the run before the implementer
    starts
- recovery without re-planning; a bounded correction round
- `agent-workspace` setup, check, authorize and revoke
- discovery without onboarding, never rewriting the profile
- guard v6 decisions:
  - traversal, absolute paths, junctions, command args outside the workspace
    and shell attempts are blocked
  - v5-style policies decide exactly as before
