# AI Dev Orchestrator (AIDO)

**A Windows-first, multi-model coding assistant that turns a natural-language task into a tested, independently reviewed code change.**

Bring your own model endpoints. Choose a different model for each development role. Point AIDO at a project folder, describe what you want, and let it coordinate planning, implementation, verification, and review. You retain the final decision over what is applied to your project.

**Current release: Personal Daily Beta 1** — [release source `1b607ac`](https://github.com/zlw1987/ai_dev_orchestrator/commit/1b607acd2c0ae9959206db1ecc3adbcab946514f). Intended for supervised personal development on Windows, not unattended production deployment.

## Why AIDO?

A capable coding model can still misunderstand requirements, introduce regressions, or approve its own mistakes. AIDO separates development responsibilities from the orchestration logic and lets you assign the models you trust to each role. It is designed to work with your own OpenAI-compatible model services, including local and self-hosted deployments.

- **Model choice:** register multiple endpoints, discover their models, and assign models independently to roles using `model@endpoint` identifiers.
- **Project-oriented workflow:** reuse workspace settings and revocable source-transmission authorization across tasks. No hand-written per-task YAML is required for the normal Workspace Mode flow.
- **Independent review:** one to four reviewers (required or advisory, with at least one required), with findings collected and deduplicated. Required reviewers must approve for the normal acceptance path; an explicit, separately confirmed override is available for missing reviews.
- **Real engineering work:** agents read files, create or edit code and run configured test commands. AIDO independently verifies the candidate in a fresh copy.
- **Human control:** approve the plan, inspect the final diff and evidence, then accept or reject. AIDO does not commit, push or deploy your project.

## How it works

```mermaid
flowchart TD
    U[Describe task] --> P[Planner reads project]
    P --> Q{Clarification needed?}
    Q -- Yes --> A[User answers]
    A --> P
    Q -- No --> H[User approves plan]
    H --> T[Optional Tester writes tests]
    T --> I[Implementer edits candidate]
    I --> V[AIDO runs verification]
    V -- Pass --> R[Independent reviewers]
    V -- Fail --> C[Bounded correction]
    R -- Changes requested --> C
    C --> I
    R -- Required reviews approve --> S{More planned steps?}
    S -- Yes --> T
    S -- No --> F[Final integration verification]
    F --> D[User inspects diff and decides]
    D -- Accept --> W[Apply approved files and reverify]
    D -- Reject --> X[Keep original workspace]
```

The diagram shows the normal successful workflow and bounded correction path. Missing reviews, exhausted budgets, integrity failures and failed integration checks can pause or stop a run. They never count as approvals.

| Role | Responsibility |
| --- | --- |
| Planner | Read repository context, clarify requirements and propose scope, acceptance criteria, tests and ordered steps. It cannot edit files or run commands. |
| Implementer | Make authorized changes in a disposable workspace copy, run configured test commands and address verification or review findings. |
| Tester (optional) | Generate new tests before implementation in supported pytest projects. Its test files are subsequently protected against edits. |
| Reviewer(s) | Independently inspect the verified candidate against the task and plan. Required reviewers gate normal acceptance; advisory reviewers provide additional feedback. |
| AIDO | Own authorization, tool and scope checks, execution budgets, candidate integrity, verification, review aggregation, checkpoints, and the final approved apply. |

Multi-step tasks run the implementation, verification and review cycle for each approved step. Completed steps are checkpointed; a failed or missing review can be recovered without repeating the implementer's work. Corrections and recovery attempts are bounded rather than unending.

## Features and release status

| Capability | Daily Beta 1 |
| --- | --- |
| Natural-language planning and user clarification | Available |
| Multiple endpoints and combined model catalog | Available |
| Configurable planner, implementer and multiple reviewers | Available |
| Dirty Git workspace (tracked and eligible untracked files) | Available |
| Create and modify files in a disposable candidate | Available |
| Independent verification, review and bounded corrections | Available |
| Ordered multi-step execution, resume and reviewer-only recovery | Available |
| Optional Tester for pytest projects | Implemented; offline evidence only |
| Ordinary folders without Git | Implemented; offline evidence only |
| Opt-in whole-computer **read** access | Implemented; offline evidence only |
| Windows Low-integrity test-command write protection | Optional; not a folder sandbox |
| Whole-computer write access, strict subprocess folder isolation, read-only project mode, file deletion/rename, general build/lint commands and undo | Not available |

Workspace Mode is the everyday folder-based workflow. The earlier Controlled Mode remains available for explicitly configured projects with narrower scopes and stricter approvals.

## Get started on Windows

The supported installed-runtime path uses **64-bit CPython 3.14 on Windows**, Git for Windows, Node.js and an installed compatible Pi coding-agent harness. AIDO uses Pi for model/tool interactions; its own Python code coordinates the roles. Your target project needs a Python interpreter and supported test setup (pytest or unittest).

### 1. Install AIDO

In a normal Windows CMD window, for a new installation:

```cmd
git clone https://github.com/zlw1987/ai_dev_orchestrator.git "%LOCALAPPDATA%\AIDO\source"
py -3.14 -I -B "%LOCALAPPDATA%\AIDO\source\deploy\windows\install_aido.py" install
set "PATH=%LOCALAPPDATA%\AIDO\venv\Scripts;%PATH%"
ai-dev-orchestrator agent-workspace --help
```

The installer uses a committed Git revision and hash-locked runtime dependencies. It refuses to overwrite an existing virtual environment. For a repeatable Beta 1 installation, check out the release commit above before running the installer. Existing installations should follow the [install and rollback procedure](docs/DAILY_BETA_INSTALL_AND_ROLLBACK.md), not overwrite a running environment.

### 2. Configure endpoints and your team (once)

Use the URL and explicit port of your own model service. Set its API key in the named environment variable outside the repository. Keys are referenced by environment-variable name rather than stored in AIDO's endpoint registry.

```cmd
ai-dev-orchestrator agent-workspace --setup --endpoint https://llm.example.com:443/v1
ai-dev-orchestrator agent-endpoints --add primary --url https://llm.example.com:443/v1 --key-env AIDO_LITELLM_API_KEY
ai-dev-orchestrator agent-endpoints --refresh
ai-dev-orchestrator agent-endpoints --catalog
ai-dev-orchestrator agent-team
```

The URL is an example, not an actual service. Repeat `agent-endpoints --add` with another endpoint ID and its own URL and key variable to add another server. Catalog discovery sends the endpoint's key to that endpoint but no project content. A model advertised by a server is not proof that its tool calls or review quality are compatible.

The team menu lets you choose a planner, implementer and one or more required reviewers. The command also supports explicit role selectors, advisory reviewers and an optional Tester; see `agent-team --help`. Models can share an endpoint or use different endpoints. The implementer and independent reviewers must be distinct models.

Plain HTTP requires an explicit `--allow-http` acknowledgement when registering the endpoint and approval of plaintext transmission. Prefer HTTPS.

### 3. Configure your project folder (once)

```cmd
ai-dev-orchestrator agent-workspace --init --workspace "C:\path\to\project" --confine-commands
ai-dev-orchestrator agent-workspace --check --workspace "C:\path\to\project"
```

The check should report `READY`. Use `--python` to identify the project's interpreter if it is not discovered, and repeat `--exclude` for sensitive files or folders that must not be included. You can override the default role team for this workspace with `agent-team --workspace "C:\path\to\project"`.

The `--confine-commands` option limits writes by executed test code using Windows Low integrity. It does not provide full folder isolation and can prevent tests that need to write to the project or user profile from passing.

### 4. Develop a task

```cmd
ai-dev-orchestrator agent-do --workspace "C:\path\to\project" --transmit-approved-source --real-agent
```

This uses real models and can transmit project content. On first use, AIDO shows the model destinations and asks for authorization for this task or a revocable 90-day workspace authorization. Changes to the authorized team, endpoint or relevant workspace policy invalidate that authorization.

Describe the task, answer any clarification questions, confirm the plan, and review the resulting diff and test/review evidence. Accept to apply the approved changes **uncommitted**; reject to leave the project unchanged. AIDO runs the configured verification again after apply. If a required review is missing, recover that review or explicitly acknowledge the incomplete-review override.

To inspect or continue a stopped run (replace the example path with the actual run directory):

```cmd
ai-dev-orchestrator agent-status --run-dir "C:\path\to\run"
ai-dev-orchestrator agent-do --run-dir "C:\path\to\run" --transmit-approved-source --real-agent
```

See the [daily-use CMD guide](docs/DAILY_USE_CMD.md) for plan editing, recovery, authorization revocation and more commands.

## Workspace, data and execution boundaries

- File tools operate on the authorized workspace copy by default. Git-ignored files (in Git workspaces), built-in exclusions, custom exclusions and protected paths constrain what is included or editable. Protection against modification alone does not guarantee that a file cannot be read.
- Existing uncommitted work is included when eligible. AIDO checks baseline and destination file contents before applying accepted changes and refuses to overwrite conflicting edits.
- Source and task context may be transmitted to the role's authorized model service. Review outputs and run evidence can also contain project data. Keep sensitive evidence out of public repositories.
- AIDO's file-tool guard is **not an operating-system sandbox**. Executed repository code can read files and use the network. Optional Windows Low-integrity execution reduces writes to ordinary files but does not strictly confine writes to a folder or prevent all external writes.
- Tests and model reviews can miss defects. Inspect the diff, particularly generated tests, before accepting. Use non-production projects first and protect sensitive data through exclusions and trusted endpoint selection.

## Qualification

Beta 1 was installed side by side and then promoted on the development Windows PC. The release checks reported **550 installed-runtime tests passed**, **94/94 scripted-model smoke checks**, and **17/17 agent commands starting** on both installations. These are offline qualification results, not a claim that every model or deployment works.

An earlier Workspace Mode candidate was exercised with real models on a disposable project, including multiple reviewers and corrections. The final release closure and the optional Tester, ordinary-folder and whole-computer-read paths have offline evidence only. The final promoted runtime has not yet completed a new live acceptance task. Independent review reduces risk, but is not a guarantee of code correctness.

## Source and documentation

- [Daily use (CMD)](docs/DAILY_USE_CMD.md) — endpoint configuration, project setup, tasks and recovery.
- [Windows installation and rollback](docs/DAILY_BETA_INSTALL_AND_ROLLBACK.md) — maintainer procedure for the Beta transition.
- [Workspace Mode design](docs/WS_1_WORKSPACE_MODE.md) — detailed boundary and workflow contract.
- [Product target](docs/AIDO_PRODUCT_TARGET.md) and [delivery plan](docs/AIDO_PRODUCT_DELIVERY_PLAN.md) — engineering roadmap, qualification records and known limitations.
- [Fresh Windows installation](docs/WINDOWS_FRESH_PC_SETUP.md) — installer prerequisites and earlier Controlled Mode setup.
- [Historical README at Beta 1 release](https://github.com/zlw1987/ai_dev_orchestrator/blob/1b607acd2c0ae9959206db1ecc3adbcab946514f/README.md) — the earlier single-file pipeline and phase-by-phase development history.

The architecture and delivery documents preserve historical development and review status at the time they were written. The release summary above is the current public status.

### Development

The Python entry point is in `src/ai_dev_orchestrator/cli.py`. The agent lifecycle, workspace policy, planning, review team, endpoint catalog and Pi guard live in `src/ai_dev_orchestrator/agent/`. Windows runtime installation and installed-package acceptance tools live in `deploy/windows/`.

For development, use a separate Python environment:

```cmd
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest
```

The full suite can take considerable time. Keep development dependencies separate from the official runtime and use the installed-package acceptance runner when qualifying releases.

### License

The package currently declares a proprietary license. Public repository visibility does not constitute an open-source license.
