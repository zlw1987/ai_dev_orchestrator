# Daily Beta: install and roll back (Windows CMD)

Status: procedure for the Product Owner. Commit, push and promotion are each
your decision; nothing here has been run against the official runtime.

- Use a **normal CMD window**, not a terminal inside the Claude app. That app
  shows its own private copy of new folders under `%LOCALAPPDATA%`.
- Requirements are in [WINDOWS_FRESH_PC_SETUP.md](WINDOWS_FRESH_PC_SETUP.md)
  section 1 (64-bit Python 3.14, Git), plus Node.js and the Pi CLI, which the
  installed AIDO already uses.
- The installed runtime today is `2cab225`.

```cmd
set "AIDO=%LOCALAPPDATA%\AIDO"
set "DEV=C:\dev\ai_dev_orchestrator"
```

## 1. Commit (your decision)

The GitHub repository is **public**. Live evidence and operator notes are
Git-ignored; check that none of them is staged.

```cmd
cd /d %DEV%
git status --short
git add -A
git diff --cached --name-only
git diff --cached --name-only | findstr /i "evidence/ operator-local/ /work/ /package/"
```

The last command must print nothing. Then:

```cmd
git commit -m "WS-1: Workspace Mode with role teams, multi-step runs, recovery and optional roles"
git push origin main
git rev-parse HEAD
```

Below, `<NEW>` is the full commit id and `<short>` its first 7 characters.

## 2. Install a candidate next to the official runtime

This does not touch `%AIDO%\venv`.

```cmd
git -C "%AIDO%\source" fetch origin
git -C "%AIDO%\source" merge --ff-only <NEW>
py -3.14 -I -B "%AIDO%\source\deploy\windows\install_aido.py" install --venv "%AIDO%\venv-ws-<short>"
```

It must end with `RESULT: OK`. Then the installed-runtime tests (offline, about
10 to 20 minutes):

```cmd
py -3.14 -I -B "%AIDO%\source\deploy\windows\run_installed_acceptance.py" --venv "%AIDO%\venv-ws-<short>" --pytest-site "%DEV%\.venv\Lib\site-packages" --suite workflow -- "%AIDO%\source\tests\test_ws1_workspace_mode.py" "%AIDO%\source\tests\test_ws_team.py" "%AIDO%\source\tests\test_ws_steps.py" "%AIDO%\source\tests\test_ws_confine.py" "%AIDO%\source\tests\test_ws_folders.py" "%AIDO%\source\tests\test_ws_tester.py" "%AIDO%\source\tests\test_ws_whole_computer.py" "%AIDO%\source\tests\test_ws_release_closure.py" "%AIDO%\source\tests\test_p1_agent_session.py" "%AIDO%\source\tests\test_p1_agent_pi_guard.py"
```

Expected: 0 failed, and the last lines say every module came from the
candidate's `site-packages`. **If anything fails, stop.** The official runtime
is still the old one.

## 3. Promote

Finish or abandon open runs first: a run started with the old runtime is
refused by the new one (`harness_changed`), because the guard changed. Install
fresh into the official path; never rename a candidate into place, because its
programs contain their own path.

```cmd
ren "%AIDO%\venv" venv-backup-2cab225
py -3.14 -I -B "%AIDO%\source\deploy\windows\install_aido.py" install
"%AIDO%\venv\Scripts\ai-dev-orchestrator.exe" agent-projects
"%AIDO%\venv\Scripts\ai-dev-orchestrator.exe" agent-workspace --help
```

`install` must end with `RESULT: OK`. Your existing project profiles still work
as before.

## 4. Roll back

Close every AIDO window first. This restores the program only; Git stays as it is.

```cmd
ren "%AIDO%\venv" venv-failed-<short>
ren "%AIDO%\venv-backup-2cab225" venv
git -C "%AIDO%\source" reset --keep 2cab2254632d7ce0c239484c400e9917b5b0bead
"%AIDO%\venv\Scripts\ai-dev-orchestrator.exe" agent-projects
```

What changes after a rollback:

- `agent-workspace`, `agent-endpoints`, `agent-team` and `agent-do --workspace`
  do not exist in `2cab225`.
- Existing project profiles (Controlled Mode) work again as before.
- Workspace profiles, endpoints, authorizations and runs stay on disk under
  `%AIDO%\workspaces\`, `%AIDO%\endpoints.yaml` and `%AIDO%\model-catalog.json`.
  The old runtime ignores them, and a later upgrade finds them again.
- A change you already accepted stays in your project folder. Undo it with your
  editor or Git.

Keep the backup until you have used the new runtime for a while.
