# Daily use from Windows CMD

A short walkthrough for the released runtime. Use a normal CMD window. Replace
`<...>` with your values.

## 1. Every new window

```cmd
set "PATH=%LOCALAPPDATA%\AIDO\venv\Scripts;%PATH%"
```

The model key comes from an environment variable, never from a file. If it is
not already set for your account:

```cmd
set /p "AIDO_LITELLM_API_KEY=API key (typed text is visible): "
```

## 2. Once per computer: endpoint and team

`--setup` writes the machine defaults. Add `--allow-http` in the second command
only if the endpoint is plain http; your source is then sent unencrypted.

```cmd
ai-dev-orchestrator agent-workspace --setup --endpoint <scheme>://<host>:<port>/v1
ai-dev-orchestrator agent-endpoints --add litellm --url <scheme>://<host>:<port>/v1 --key-env AIDO_LITELLM_API_KEY
ai-dev-orchestrator agent-endpoints --refresh
ai-dev-orchestrator agent-endpoints --catalog
ai-dev-orchestrator agent-team --planner minimax-m3@litellm --implementer qwen3.8-27b@litellm --reviewer minimax-m2.7@litellm --reviewer nemotron-3-super@litellm
```

`--refresh` contacts the endpoint to list models; it sends no project content.
`agent-team` without role options opens a menu instead.

## 3. Once per project

```cmd
ai-dev-orchestrator agent-workspace --init --workspace C:\path\to\project --confine-commands
ai-dev-orchestrator agent-workspace --check --workspace C:\path\to\project
```

- Add `--python C:\path\to\python.exe` if the project has no `.venv` or `venv`.
- Add `--exclude "<pattern>"` for anything a model must never see. Credential
  files, databases and environments are always excluded.
- `--check` must end with `READY`. It shows how many files are in the snapshot
  and what is excluded. It calls no model.
- `--confine-commands` makes Windows refuse test code any write to your ordinary
  files. It is not strict folder isolation, and it does not limit reading or the
  network. Tests that write into the project folder will fail with it.

## 4. A task

```cmd
ai-dev-orchestrator agent-do --workspace C:\path\to\project --transmit-approved-source --real-agent
```

Type the task when AIDO asks (or add `--task "..."`).

1. **First time only:** AIDO lists every model destination and what is sent.
   Choose `persistent` (90 days, revocable) or `session` (this task).
2. **Questions:** if the planner needs a decision, answer in plain language.
   Nothing is implemented before that.
3. **The plan:** read the acceptance criteria and the assumptions, then type
   one of these:

| Type | Effect |
|---|---|
| `ok` | start; this also accepts the listed assumptions |
| `replan <feedback>` | the planner plans again |
| `answer <text>` | answer an open question |
| `steps off` | run a multi-step plan as one step |
| `help` | all plan commands |
| `cancel` | stop; nothing changed |

4. **AIDO works:** it implements in its own copy, runs the tests, collects every
   review and corrects at most twice per step. Your folder is not changed.
5. **Your decision:** read the diff, then `accept` or `reject`. `accept` writes
   the files into your folder, uncommitted, and runs the tests there once more.
   AIDO never commits.

If a required review is missing, plain `accept` is not offered:

| Type | Effect |
|---|---|
| `review` | runs only the missing reviewers on this exact version; you approve each transmission; nothing is implemented again |
| `accept-incomplete-review` | applies it without them, after a second yes; the record says which reviews were missing |
| `accept-without-review` | the same when there is no valid review at all |

Read the diff even when every reviewer approved. In the live tests both
reviewers approved a bad workaround.

## 5. When something stops

| What you see | What to do |
|---|---|
| A reviewer failed or timed out | `retry` runs only that reviewer again; `stop` pauses. A timed-out request may still be running on the server |
| The run paused, or the window was closed | continue it with the command below; approved steps are kept |
| `tester_tests_modified` | the implementer changed a test the Tester wrote; nothing is offered, start the task again |
| `STALE` authorization | you changed the team, endpoint or exclusions; AIDO shows the destinations and asks again |
| `harness_changed` | the run was started with another AIDO version; start the task again |
| A file you edited meanwhile | AIDO refuses to overwrite it and writes nothing |

```cmd
ai-dev-orchestrator agent-do --run-dir <run folder AIDO printed> --transmit-approved-source --real-agent
ai-dev-orchestrator agent-status --run-dir <run folder AIDO printed>
```

## 6. Useful commands

```cmd
ai-dev-orchestrator agent-team --workspace C:\path\to\project --show
ai-dev-orchestrator agent-workspace --revoke --workspace C:\path\to\project
cd /d C:\path\to\project
git status --short
git diff
```

## 7. Not available yet

Deleting or renaming files, builds and linters, a read-only project mode,
whole-computer writes, strict folder isolation, and undo. See
[AIDO_PRODUCT_DELIVERY_PLAN.md](AIDO_PRODUCT_DELIVERY_PLAN.md) section 9.
