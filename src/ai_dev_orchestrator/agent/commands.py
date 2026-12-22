"""CLI commands for the supervised agent session (P1-AGENT-1 / P1-AGENT-2).

Exit codes:

- ``agent-start`` / ``agent-approve`` / ``agent-review-start`` /
  ``agent-review-approve``: 0 done / recorded, 1 refused, 3 cancelled.
- ``agent-run``: 0 verified candidate, 1 refused, 2 the session ran but is not
  acceptable.
- ``agent-accept``: 0 rejected, or accepted AND applied AND post-apply
  verification passed on exactly the accepted change; 1 refused (nothing
  applied); 2 the change WAS applied (wholly or partly) but is not verified —
  post-apply verification failed or could not run, the repository was not
  exactly the accepted change afterwards, or the apply stopped part-way;
  3 cancelled.
- ``agent-review-run``: 0 a valid review, 1 refused, 2 the review session ran
  but produced no valid review (re-verification failed, reviewer unavailable).
- ``agent-do`` (P1-DAILY-1): start + approve + run + accept in one terminal
  session for a configured project; its exit code is that of the step where
  it stopped (approve 3 cancelled / 0 rejected; run 2 not acceptable; accept
  as ``agent-accept``).
- ``agent-init`` / ``agent-check``: 0 written / ready, 1 refused / not ready.
- ``agent-plan`` (P1-AUTOPLAN-1): 0 a session awaiting approval was created,
  1 refused, 3 cancelled or no usable plan. ``agent-do`` on a planning project
  plans first (same exit codes as before; 3 when planning is cancelled).
- ``agent-planning-consent``: 0 granted / revoked / shown, 1 refused, 3 cancelled.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import typer

from ai_dev_orchestrator.agent import interaction as ix
from ai_dev_orchestrator.agent import planning as pl
from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent import projects as pj
from ai_dev_orchestrator.agent import workspace_mode as wm
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session,
    approve_session_by_authorization,
    missing_required_reviewers,
    resumable,
    run_session,
    start_session,
    start_session_text,
    status_text,
)


def _echo(text: str) -> None:
    try:
        typer.echo(text)
    except UnicodeEncodeError:
        typer.echo(text.encode("ascii", "replace").decode("ascii"))


def _refused(exc: Exception) -> None:
    category = getattr(exc, "category", type(exc).__name__)
    typer.echo(f"REFUSED [{category}]: {exc}", err=True)
    raise typer.Exit(1)


def _require_terminal() -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        typer.echo("REFUSED [not_a_terminal]: this decision must be made by a human at a terminal.", err=True)
        raise typer.Exit(1)


def _read_task_interactively() -> bytes:
    _echo("Describe what you want developed, in plain language. Finish with a line containing only '.':")
    lines: list[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if line.strip() == ".":
            break
        lines.append(line)
    return ("\n".join(lines).strip() + "\n").encode("utf-8")


def _choose_project() -> Path:
    rows = [r for r in pj.list_projects() if r["valid"]]
    if not rows:
        raise pj.ProjectError("project_missing", "no configured project; create one with agent-init")
    for i, r in enumerate(rows, 1):
        _echo(f"  {i}. {r['name']}  ({r['workspace']}; {r['implementer']} -> {r['reviewer']})")
    names = {r["name"]: r for r in rows}
    while True:
        raw = ix.ask_line(input, "Project number or name: ")
        if raw is None:
            raise typer.Exit(3)
        answer = ix.normalize(raw)
        if answer.isdigit() and 1 <= int(answer) <= len(rows):
            return Path(rows[int(answer) - 1]["path"])
        if answer in names:
            return Path(names[answer]["path"])
        if answer.endswith((".yaml", ".yml")):
            return pj.project_path(raw.strip().strip("'\""))
        _echo(("Nothing entered." if not answer else f"'{raw.strip()}' is not a listed project.")
              + f" Type a number 1-{len(rows)} or a project name.")


def _is_planning_profile(config_path: Path) -> bool:
    from ai_dev_orchestrator.agent.config import AgentConfigError, load_agent_config

    try:
        config, _ = load_agent_config(config_path)
    except AgentConfigError:
        return False
    return config.is_v3 and config.planning is not None and config.task_scope is None


def _task_bytes(task: str | None, task_file: Path | None) -> bytes:
    if task is not None:
        return task.encode("utf-8")
    if task_file is not None:
        return task_file.read_bytes()
    return _read_task_interactively()


def _accept_exit(answer: str) -> None:
    if answer in ("cancelled", "review_requested"):
        raise typer.Exit(3)
    if answer == "apply_refused":
        raise typer.Exit(1)
    if answer in ("accept_unverified", "apply_partial"):
        raise typer.Exit(2)


def _workspace_root(workspace: Path) -> str:
    root = os.path.realpath(str(workspace))
    if not os.path.isdir(root):
        raise wm.WorkspaceModeError("workspace_missing", f"{workspace} is not a directory")
    return root


def _workspace_authorization(profile_path: Path, *, allow_session: bool = True) -> dict | None:
    """A valid persistent authorization of this workspace, or the human's
    decision now (None when they decline: nothing is sent)."""
    from ai_dev_orchestrator.agent.config import AgentConfigError, load_agent_config
    from ai_dev_orchestrator.agent.session import check_destinations
    from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused, observe_workspace

    try:
        config, _raw = load_agent_config(profile_path)
    except AgentConfigError as exc:
        raise wm.WorkspaceModeError("config_invalid", str(exc)) from None
    record, why = wm.check_authorization(profile_path, config)
    if record is not None:
        _echo(f"Workspace authorized ({record['scope']}, granted {record['granted_at']}, expires {record['expires_at']}; "
              f"revoke with agent-workspace --revoke).")
        return record
    try:
        obs = observe_workspace(config)
    except AgentWorkspaceRefused as exc:
        raise wm.WorkspaceModeError(exc.category, str(exc)) from None
    check_destinations(config, os.environ)
    _echo(f"({why}.)")
    return wm.prompt_authorization(config, ask=input, out=_echo, obs=obs, profile_path=profile_path,
                                   allow_session=allow_session)


def _is_workspace_run(run: Path) -> bool:
    from ai_dev_orchestrator.agent.config import AgentConfigError, load_agent_config

    try:
        config, _ = load_agent_config(run / rd.CONFIG_FILE)
    except AgentConfigError:
        return False
    return config.workspace is not None


def _review_recovery_hint(run: Path) -> str:
    if _is_workspace_run(run):
        return (
            "\nTo run only the missing required reviewer(s) on this exact verified candidate (nothing is planned or\n"
            "implemented again; AIDO re-verifies it in a fresh copy; you approve each transmission first), choose\n"
            "'review' in:\n"
            f"  ai-dev-orchestrator agent-do --run-dir \"{run}\" --transmit-approved-source --real-agent"
        )
    return (
        "\nTo get an independent review of this exact verified candidate (nothing is planned or implemented again;\n"
        "AIDO re-verifies it in a fresh copy, then the reviewer reviews it; you approve the transmission first):\n"
        f"  ai-dev-orchestrator agent-do --run-dir \"{run}\" --project <project> --transmit-approved-source --real-agent\n"
        f"  or step by step: agent-review-start --run-dir \"{run}\" --project <project>, then the commands it prints, then agent-accept."
    )


def register_agent_commands(app: typer.Typer) -> None:
    from ai_dev_orchestrator.agent.review_session import (
        approve_review,
        review_status_text,
        run_review_session,
        start_review,
    )

    @app.command("agent-start", short_help="Start an agent session: prove the repo and write its plan (offline).")
    def agent_start(
        agent_config: Path = typer.Option(None, "--agent-config", exists=True, dir_okay=False, help="Agent-session YAML."),
        task_file: Path = typer.Option(None, "--task-file", exists=True, dir_okay=False, help="The task, as UTF-8 text."),
        project: str = typer.Option(None, "--project", help="A configured project name (agent-init), instead of --agent-config."),
        task: str = typer.Option(None, "--task", help="The task text itself, instead of --task-file."),
    ) -> None:
        """Offline. Reads no credential and contacts no model."""
        if (agent_config is None) == (project is None) or (task_file is None) == (task is None):
            typer.echo("REFUSED [usage]: pass exactly one of --agent-config/--project and one of --task-file/--task.", err=True)
            raise typer.Exit(1)
        try:
            config_path = agent_config if agent_config is not None else pj.project_path(project)
            if task_file is not None:
                run = start_session(config_path, task_file)
            else:
                run = start_session_text(config_path, task.encode("utf-8"))
        except (AgentSessionRefused, rd.RunDirError, pj.ProjectError) as exc:
            _refused(exc)
        _echo(f"Agent session created: {run}")
        _echo(status_text(run))

    @app.command("agent-approve", short_help="Show the session plan and record ONE human approval for the whole session.")
    def agent_approve(run_dir: Path = typer.Option(..., "--run-dir", exists=True, file_okay=False)) -> None:
        """Interactive. Reads AIDO_LITELLM_BASE_URL (never the key) to check the endpoint."""
        _require_terminal()
        try:
            answer = approve_session(run_dir, ask=input, out=_echo)
        except (AgentSessionRefused, rd.RunDirError) as exc:
            _refused(exc)
        if answer == "cancelled":
            raise typer.Exit(3)
        if answer == "approve":
            _echo(status_text(run_dir))

    @app.command("agent-run", short_help="Run the approved agent session to the final human decision.")
    def agent_run(
        run_dir: Path = typer.Option(..., "--run-dir", exists=True, file_okay=False),
        transmit_approved_source: bool = typer.Option(False, "--transmit-approved-source", help="Consent to send repository source to the approved models."),
        real_agent: bool = typer.Option(False, "--real-agent", help="Consent to run the real harness and models."),
    ) -> None:
        """Consumes the approval once. Implementer, AIDO verification, bounded correction, independent review."""
        if not (transmit_approved_source and real_agent):
            typer.echo("REFUSED [consent_flags_missing]: pass both --transmit-approved-source and --real-agent.", err=True)
            raise typer.Exit(1)
        try:
            result = run_session(run_dir, out=_echo)
        except (AgentSessionRefused, rd.RunDirError) as exc:
            _refused(exc)
        _echo("")
        _echo(status_text(run_dir))
        if result.get("paused"):
            raise typer.Exit(3)
        if not result["acceptable"]:
            raise typer.Exit(2)

    @app.command("agent-accept", short_help="Final human decision: apply the exact change to the working tree, or reject it.")
    def agent_accept(run_dir: Path = typer.Option(..., "--run-dir", exists=True, file_okay=False)) -> None:
        """Interactive. Accept writes only the accepted files; nothing is staged or committed."""
        _require_terminal()
        try:
            answer = accept_session(run_dir, ask=input, out=_echo)
        except (AgentSessionRefused, rd.RunDirError) as exc:
            _refused(exc)
        if answer == "review_requested":
            _echo(_review_recovery_hint(run_dir))
        _echo(f"stage: {rd.derive_stage(run_dir)}")
        _accept_exit(answer)

    @app.command("agent-status", short_help="Show an agent session's (or review's) stage, result and next command (read-only).")
    def agent_status(
        run_dir: Path = typer.Option(None, "--run-dir", exists=True, file_okay=False),
        review_dir: Path = typer.Option(None, "--review-dir", exists=True, file_okay=False),
    ) -> None:
        if (run_dir is None) == (review_dir is None):
            typer.echo("REFUSED [usage]: pass exactly one of --run-dir or --review-dir.", err=True)
            raise typer.Exit(1)
        try:
            _echo(status_text(run_dir) if run_dir is not None else review_status_text(review_dir))
        except (AgentSessionRefused, rd.RunDirError) as exc:
            _refused(exc)

    @app.command("agent-review-start", short_help="Plan a reviewer-only session on a run's verified candidate (offline).")
    def agent_review_start(
        run_dir: Path = typer.Option(..., "--run-dir", exists=True, file_okay=False),
        review_config: Path = typer.Option(None, "--review-config", exists=True, dir_okay=False, help="Review YAML (reviewer; optional harness/provider)."),
        project: str = typer.Option(None, "--project", help="Or: use the reviewer role (model, tools, budgets) of this configured project profile."),
    ) -> None:
        """Offline. The implementer is never invoked; the run's records are never modified.
        Pass exactly one of --review-config or --project."""
        try:
            if (review_config is None) == (project is None):
                raise pl.PlanningRefused("usage", "pass exactly one of --review-config or --project")
            review = (
                start_review(run_dir, review_config)
                if review_config is not None
                else start_review(run_dir, project_path=pj.project_path(project))
            )
        except (AgentSessionRefused, rd.RunDirError, pj.ProjectError, pl.PlanningRefused) as exc:
            _refused(exc)
        _echo(f"Reviewer-only session created: {review}")
        _echo(review_status_text(review))

    @app.command("agent-review-approve", short_help="Show the review plan and record one human approval for it.")
    def agent_review_approve(review_dir: Path = typer.Option(..., "--review-dir", exists=True, file_okay=False)) -> None:
        """Interactive. Reads AIDO_LITELLM_BASE_URL (never the key) to check the endpoint."""
        _require_terminal()
        try:
            answer = approve_review(review_dir, ask=input, out=_echo)
        except (AgentSessionRefused, rd.RunDirError) as exc:
            _refused(exc)
        if answer == "cancelled":
            raise typer.Exit(3)
        if answer == "approve":
            _echo(review_status_text(review_dir))

    @app.command("agent-review-run", short_help="Run an approved reviewer-only session: re-verify, then review.")
    def agent_review_run(
        review_dir: Path = typer.Option(..., "--review-dir", exists=True, file_okay=False),
        transmit_approved_source: bool = typer.Option(False, "--transmit-approved-source", help="Consent to send the candidate to the approved reviewer."),
        real_agent: bool = typer.Option(False, "--real-agent", help="Consent to run the real harness and model."),
    ) -> None:
        """Consumes the review approval once. Never invokes the implementer."""
        if not (transmit_approved_source and real_agent):
            typer.echo("REFUSED [consent_flags_missing]: pass both --transmit-approved-source and --real-agent.", err=True)
            raise typer.Exit(1)
        try:
            result = run_review_session(review_dir, out=_echo)
        except (AgentSessionRefused, rd.RunDirError) as exc:
            _refused(exc)
        _echo("")
        _echo(review_status_text(review_dir))
        if result["status"] != "reviewed":
            raise typer.Exit(2)

    @app.command("agent-do", short_help="Daily workflow: pick a project, type a task, approve, run, review the result, accept.")
    def agent_do(
        project: str = typer.Option(None, "--project", help="Configured project name or config path (asked when omitted)."),
        task: str = typer.Option(None, "--task", help="The task text (typed interactively when omitted)."),
        task_file: Path = typer.Option(None, "--task-file", exists=True, dir_okay=False, help="Or read the task from a file."),
        transmit_approved_source: bool = typer.Option(False, "--transmit-approved-source", help="Consent to send repository source to the approved models."),
        real_agent: bool = typer.Option(False, "--real-agent", help="Consent to run the real harness and models."),
        no_plan: bool = typer.Option(False, "--no-plan", help="Planning project: skip planning and use the whole project profile as the scope (manual workflow)."),
        pairing: str = typer.Option("primary", "--pairing", help="Planning project: primary (as configured) or reverse (implementer and reviewer models swapped)."),
        run_dir: Path = typer.Option(None, "--run-dir", exists=True, file_okay=False, help="Continue an existing run at its current stage (session approval or final decision); nothing completed is repeated."),
        workspace: Path = typer.Option(None, "--workspace", file_okay=False, help="Workspace Mode: develop in this folder as it is (use . for the current folder); no project profile needed."),
        python: str = typer.Option(None, "--python", help="Workspace Mode, first use only: the project's python.exe when the workspace has no .venv/venv."),
    ) -> None:
        """WORKSPACE MODE (--workspace DIR): AIDO works on the folder as it is --
        tracked and untracked files, uncommitted changes kept -- with ONE
        workspace authorization (this task only, or persistent) instead of the
        per-step transmission confirmations. A workspace profile is created
        automatically on first use from the machine defaults (agent-workspace
        --setup). You confirm the plan, and you accept or reject the final
        change; nothing is committed.

        On a PLANNING project (agent-init --planning) AIDO first plans the task:
        the read-only planner inspects the repository and proposes the files,
        new files and tests; you adjust and continue in the terminal. Then the
        session itself.

        One terminal session over the SAME steps and gates as agent-start,
        agent-approve, agent-run and agent-accept: the plan is shown and needs
        your explicit approval (approve, then a separate yes for the source
        transmission and, for http, for plaintext) before anything is sent, and
        nothing reaches your repository unless you choose accept at the end
        (accepting without a valid review needs a second, separate yes). Interrupting leaves a normal run directory that
        agent-do --run-dir (or agent-status / agent-accept) continues. When the
        candidate has no valid review, the final decision offers a reviewer-only
        review of the exact verified candidate (its own approval; the project's
        reviewer, which must be the run's reviewer). In Workspace Mode it runs
        only the MISSING required reviewers; accepting without them needs
        accept-incomplete-review and a second, separate yes."""
        if not (transmit_approved_source and real_agent):
            typer.echo("REFUSED [consent_flags_missing]: pass both --transmit-approved-source and --real-agent.", err=True)
            raise typer.Exit(1)
        if task is not None and task_file is not None:
            typer.echo("REFUSED [usage]: pass at most one of --task and --task-file.", err=True)
            raise typer.Exit(1)
        if pairing not in ("primary", "reverse"):
            typer.echo("REFUSED [usage]: --pairing must be primary or reverse.", err=True)
            raise typer.Exit(1)
        if run_dir is not None and (task is not None or task_file is not None or no_plan or pairing != "primary"):
            typer.echo("REFUSED [usage]: --run-dir continues an existing run; it takes no task, --no-plan or --pairing.", err=True)
            raise typer.Exit(1)
        if workspace is not None and (project is not None or run_dir is not None or no_plan):
            typer.echo("REFUSED [usage]: --workspace takes no --project, --run-dir or --no-plan (continue a workspace run with --run-dir alone).", err=True)
            raise typer.Exit(1)
        _require_terminal()
        authorization = None
        try:
            if workspace is not None:
                root = _workspace_root(workspace)
                config_path = wm.ensure_profile(root, python=python, out=_echo)
                authorization = _workspace_authorization(config_path)
                if authorization is None:
                    raise typer.Exit(3)
                task_bytes = _task_bytes(task, task_file)
                run = pl.plan_task(config_path, task_bytes, ask=input, out=_echo, pairing=pairing,
                                   workspace_authorization=authorization)
                if run is None:
                    raise typer.Exit(3)
            elif run_dir is not None:
                config_path = pj.project_path(project) if project else None
                run = run_dir
                stage = rd.derive_stage(run)
                if stage not in ("awaiting_session_approval", "approved_ready_to_run", "awaiting_acceptance") and not resumable(run):
                    _echo(status_text(run))
                    raise pl.PlanningRefused(
                        "wrong_stage",
                        f"this run is at stage {stage!r}; agent-do --run-dir continues a run awaiting its session approval, "
                        "approved and ready to run, a paused or interrupted multi-step run, or one awaiting its final decision",
                    )
            else:
                config_path = pj.project_path(project) if project else _choose_project()
                task_bytes = _task_bytes(task, task_file)
                if _is_planning_profile(config_path) and not no_plan:
                    run = pl.plan_task(config_path, task_bytes, ask=input, out=_echo, pairing=pairing)
                    if run is None:
                        raise typer.Exit(3)
                else:
                    if pairing != "primary":
                        raise pl.PlanningRefused("usage", "--pairing needs a planning project (without --no-plan)")
                    run = start_session_text(config_path, task_bytes)
                    _echo(f"\nAgent session created: {run}\n")
            if config_path is None and _is_workspace_run(run):
                config_path = _workspace_profile_of_run(run)
            if rd.derive_stage(run) == "awaiting_session_approval" and _is_workspace_run(run):
                if authorization is None:
                    authorization = _workspace_authorization(config_path)
                    if authorization is None:
                        raise typer.Exit(3)
                approve_session_by_authorization(run, authorization, out=_echo)
            if rd.derive_stage(run) == "awaiting_session_approval":
                answer = approve_session(run, ask=input, out=_echo)
                if answer != "approve":
                    if answer == "cancelled":
                        _echo(f"Continue later with: ai-dev-orchestrator agent-do --run-dir \"{run}\" --transmit-approved-source --real-agent")
                    raise typer.Exit(3 if answer == "cancelled" else 0)
            if rd.derive_stage(run) == "approved_ready_to_run" or resumable(run):
                result = _run_or_resume(run, config_path)
                _echo("")
                if result.get("paused"):
                    _echo(status_text(run))
                    _echo(f"\nResume later with: ai-dev-orchestrator agent-do --run-dir \"{run}\" --transmit-approved-source --real-agent")
                    raise typer.Exit(3)
                if not result["acceptable"]:
                    _echo(status_text(run))
                    raise typer.Exit(2)
                _echo("The session produced a verified candidate. Final decision:\n")
            answer = _decide(run, config_path)
            _echo(f"stage: {rd.derive_stage(run)}   (run directory: {run})")
        except (AgentSessionRefused, rd.RunDirError, pj.ProjectError, pl.PlanningRefused, wm.WorkspaceModeError) as exc:
            _refused(exc)
        _accept_exit(answer)

    def _run_or_resume(run: Path, config_path: Path | None) -> dict:
        """Run an approved session, or resume a paused/interrupted multi-step
        run. A resume whose original workspace authorization no longer holds
        uses the workspace's current one (or asks for it)."""
        try:
            return run_session(run, out=_echo, ask=input)
        except AgentSessionRefused as exc:
            if not (exc.category.startswith("workspace_authorization") and resumable(run) and config_path is not None):
                raise
            _echo(f"({exc})")
            authorization = _workspace_authorization(config_path)
            if authorization is None:
                raise typer.Exit(3)
            return run_session(run, out=_echo, ask=input, authorization=authorization)

    def _workspace_profile_of_run(run: Path) -> Path:
        from ai_dev_orchestrator.agent.config import load_agent_config

        config, _ = load_agent_config(run / rd.CONFIG_FILE)
        path = wm.profile_path_for(os.path.realpath(config.workspace_path))
        if not path.is_file():
            raise wm.WorkspaceModeError("workspace_profile_missing", f"the workspace profile {path} no longer exists")
        return path

    def _decide(run: Path, project_path: Path | None) -> str:
        """The final decision, with reviewer-only recovery when it is chosen:
        start (offline) -> its own approval -> AIDO re-verification + review ->
        the final decision again. The implementer is never invoked again.
        A Workspace Mode run gets one such session per MISSING required
        reviewer, with that reviewer's own model and endpoint from the run
        (R-BETA-1); its valid reviews are kept. Controlled Mode uses the
        project's reviewer, as released."""
        while True:
            answer = accept_session(run, ask=input, out=_echo)
            if answer != "review_requested":
                return answer
            workspace_run = _is_workspace_run(run)
            if project_path is None and not workspace_run:
                _echo(_review_recovery_hint(run))
                return answer
            sources = ([{"run_reviewer": i} for i in missing_required_reviewers(run)] if workspace_run
                       else [{"project_path": project_path, "require_run_reviewer": True}])
            for source in sources:
                review_dir = start_review(run, **source)
                _echo(f"\nReviewer-only session created: {review_dir}\n")
                decision = approve_review(review_dir, ask=input, out=_echo)
                if decision != "approve":
                    _echo(review_status_text(review_dir))
                    _echo(f"The run keeps awaiting your decision: ai-dev-orchestrator agent-do --run-dir \"{run}\""
                          + ("" if workspace_run else " --project <project>") + " --transmit-approved-source --real-agent")
                    return "cancelled"
                run_review_session(review_dir, out=_echo)
                _echo(review_status_text(review_dir))
            _echo("\nFinal decision:\n")

    @app.command("agent-init", short_help="Create a reusable agent project (offline; writes one config file, no credential).")
    def agent_init(
        name: str = typer.Option(..., "--name", help="Project name (lowercase letters, digits, - and _)."),
        workspace: Path = typer.Option(..., "--workspace", exists=True, file_okay=False, help="The repository (canonical absolute path)."),
        python: Path = typer.Option(..., "--python", exists=True, dir_okay=False, help="Absolute python.exe that runs the project's tests."),
        test_runner: str = typer.Option(..., "--test-runner", help="unittest or pytest."),
        endpoint: str = typer.Option(..., "--endpoint", help=r"Endpoint AUTHORITY scheme://host:port\[/base] (must equal AIDO_LITELLM_BASE_URL)."),
        editable: list[str] = typer.Option(..., "--editable", help="Editable scope: an exact tracked file, or dir/ for every tracked file under it. Repeatable."),
        create: list[str] = typer.Option([], "--create", help="Where NEW files may be created: dir/ or an exact new path. Repeatable."),
        tests_dir: str = typer.Option("tests", "--tests-dir", help="The tests directory (repo-relative)."),
        implementer: str = typer.Option(None, "--implementer", help="minimax-m3, qwen3.8-27b or gpt-oss-20b (default: minimax-m3; with --planning qwen3.8-27b)."),
        reviewer: str = typer.Option(None, "--reviewer", help="qwen3.8-27b, minimax-m3 or gpt-oss-20b (default: qwen3.8-27b; with --planning minimax-m3)."),
        planning: bool = typer.Option(False, "--planning", help="A planning project profile: the read-only planner derives each task's files and tests from your request; --editable/--create are then the CEILING."),
        planner: str = typer.Option("qwen3.8-27b", "--planner", help="With --planning: the planner model."),
        mandatory_test: list[str] = typer.Option([], "--mandatory-test", help="With --planning: a test target AIDO always verifies (repeatable)."),
        protected: list[str] = typer.Option([], "--protected", help="With --planning: a path no task may change, not even by expansion (dir/ or exact; repeatable)."),
        max_rounds: int = typer.Option(2, "--max-rounds", help="Total correction budget (0-3)."),
        review_correction: bool = typer.Option(True, "--review-correction/--no-review-correction", help="Let a valid changes_requested review trigger a correction round."),
        allow_insecure_http: bool = typer.Option(False, "--allow-insecure-http", help="Acknowledge a plaintext http endpoint (still confirmed again at every approval)."),
        node: Path = typer.Option(None, "--node", help="node.exe (default: the one on PATH)."),
        pi_cli_js: Path = typer.Option(None, "--pi-cli-js", help="Pi's cli.js (default: the npm global install)."),
        runs_root: Path = typer.Option(None, "--runs-root", help="Where run directories go (default: %LOCALAPPDATA%\\AIDO\\agent-runs\\<name>)."),
        force: bool = typer.Option(False, "--force", help="Replace an existing project of this name."),
    ) -> None:
        """Offline. Writes %LOCALAPPDATA%\\AIDO\\agent-projects\\<name>.yaml after validating it."""
        if not planning and (mandatory_test or protected):
            typer.echo("REFUSED [usage]: --mandatory-test and --protected need --planning.", err=True)
            raise typer.Exit(1)
        implementer = implementer or ("qwen3.8-27b" if planning else "minimax-m3")
        reviewer = reviewer or ("minimax-m3" if planning else "qwen3.8-27b")
        try:
            node_exe = str(node) if node else pj.default_node()
            pi_cli = str(pi_cli_js) if pi_cli_js else pj.default_pi_cli()
            if not node_exe or not pi_cli:
                raise pj.ProjectError("harness_missing", "node or Pi's cli.js was not found; pass --node and --pi-cli-js")
            cfg = pj.build_project_config(
                workspace=os.path.realpath(workspace),
                python=str(python.resolve()),
                test_runner=test_runner,
                tests_dir=tests_dir,
                editable=list(editable),
                create=list(create),
                implementer=implementer,
                reviewer=reviewer,
                endpoint=endpoint,
                allow_insecure_http=allow_insecure_http,
                node=node_exe,
                pi_cli_js=pi_cli,
                tools_bin_dir=pj.default_tools_bin(),
                runs_root=str(runs_root) if runs_root else str(Path(os.environ.get("LOCALAPPDATA") or Path.home(), "AIDO", "agent-runs", name)),
                max_rounds=max_rounds,
                on_review="auto" if review_correction else "off",
                planner=planner if planning else None,
                mandatory_targets=list(mandatory_test),
                protected_paths=list(protected),
            )
            path = pj.write_project(name, cfg, force=force)
        except pj.ProjectError as exc:
            _refused(exc)
        _echo(f"Project '{name}' written: {path}")
        _echo("Check it with:  ai-dev-orchestrator agent-check --project " + name)
        if planning:
            _echo("Planning consent (once): ai-dev-orchestrator agent-planning-consent --project " + name)
        _echo("Then work with: ai-dev-orchestrator agent-do --project " + name + " --transmit-approved-source --real-agent")

    @app.command("agent-projects", short_help="List configured agent projects.")
    def agent_projects() -> None:
        rows = pj.list_projects()
        if not rows:
            _echo(f"No projects under {pj.PROJECTS_ROOT}. Create one with agent-init.")
            return
        for r in rows:
            if r["valid"]:
                planner = f"plan {r['planner']}, " if r.get("planner") else ""
                _echo(f"{r['name']:<20} {planner}{r['implementer']} -> {r['reviewer']}   {r['workspace']}")
            else:
                _echo(f"{r['name']:<20} INVALID: {r['error']}")

    @app.command("agent-check", short_help="Check that a project is ready to run (read-only; never reads the key's value).")
    def agent_check(project: str = typer.Option(..., "--project", help="Project name or config path.")) -> None:
        try:
            path = pj.project_path(project)
        except pj.ProjectError as exc:
            _refused(exc)
        ok, lines = pj.check_project(path, dict(os.environ))
        for line in lines:
            _echo(line)
        _echo("READY" if ok else "NOT READY")
        if not ok:
            raise typer.Exit(1)

    @app.command("agent-plan", short_help="Plan a task with the read-only planner; creates a session awaiting agent-approve.")
    def agent_plan(
        project: str = typer.Option(..., "--project", help="A planning project name or profile path."),
        task: str = typer.Option(None, "--task", help="The development request (typed interactively when omitted)."),
        task_file: Path = typer.Option(None, "--task-file", exists=True, dir_okay=False, help="Or read the request from a file."),
        pairing: str = typer.Option("primary", "--pairing", help="primary (as configured) or reverse (implementer and reviewer swapped)."),
        transmit_approved_source: bool = typer.Option(False, "--transmit-approved-source", help="Consent to send the request and let the planner read repository source."),
        real_agent: bool = typer.Option(False, "--real-agent", help="Consent to run the real harness and planner model."),
    ) -> None:
        """Interactive. Needs the project planning consent or your per-task
        approval before anything is sent. The planner can only read; the plan is
        validated against the project profile and shown for your adjustment."""
        if not (transmit_approved_source and real_agent):
            typer.echo("REFUSED [consent_flags_missing]: pass both --transmit-approved-source and --real-agent.", err=True)
            raise typer.Exit(1)
        if task is not None and task_file is not None:
            typer.echo("REFUSED [usage]: pass at most one of --task and --task-file.", err=True)
            raise typer.Exit(1)
        if pairing not in ("primary", "reverse"):
            typer.echo("REFUSED [usage]: --pairing must be primary or reverse.", err=True)
            raise typer.Exit(1)
        _require_terminal()
        try:
            run = pl.plan_task(pj.project_path(project), _task_bytes(task, task_file), ask=input, out=_echo, pairing=pairing)
        except (AgentSessionRefused, rd.RunDirError, pj.ProjectError, pl.PlanningRefused) as exc:
            _refused(exc)
        if run is None:
            raise typer.Exit(3)
        _echo(status_text(run))

    @app.command("agent-planning-consent", short_help="Grant, show or revoke a project's planning consent.")
    def agent_planning_consent(
        project: str = typer.Option(..., "--project", help="A planning project name or profile path."),
        revoke: bool = typer.Option(False, "--revoke", help="Revoke the consent (kept as a record)."),
        show: bool = typer.Option(False, "--show", help="Only show whether a valid consent exists (read-only)."),
        valid_days: int = typer.Option(pl.DEFAULT_CONSENT_DAYS, "--valid-days", help="How long a new consent stays valid (1-365 days)."),
    ) -> None:
        """A project planning consent lets agent-do / agent-plan run the read-only
        planner for this project without a per-task planning prompt (each task
        still shows what is sent). It is bound to the exact project profile,
        repository, planner model and endpoint, and expires."""
        try:
            path = pj.project_path(project)
            if revoke and show:
                raise pl.PlanningRefused("usage", "pass at most one of --revoke and --show")
            if revoke:
                pl.revoke_consent(path, out=_echo)
                return
            profile, raw = pl._load_profile(path)
            if show:
                record, why = pl.check_consent(path, profile, raw)
                _echo(f"planning consent: {why}" + (f" (granted {record['granted_at']}, expires {record['expires_at']})" if record else ""))
                return
            _require_terminal()
            answer = pl.grant_consent(path, ask=input, out=_echo, valid_days=valid_days)
        except (AgentSessionRefused, pj.ProjectError, pl.PlanningRefused) as exc:
            _refused(exc)
        if answer == "cancelled":
            raise typer.Exit(3)

    @app.command("agent-workspace", short_help="Workspace Mode: set up defaults, create/check a workspace profile, grant or revoke its authorization (offline).")
    def agent_workspace(
        workspace: Path = typer.Option(None, "--workspace", file_okay=False, help="The workspace folder (default: the current folder)."),
        setup: bool = typer.Option(False, "--setup", help="Write the machine defaults (models, endpoint authority, harness) once."),
        from_project: str = typer.Option(None, "--from-project", help="--setup: copy endpoint, models and harness from this configured project."),
        endpoint: str = typer.Option(None, "--endpoint", help="--setup: the model service endpoint as scheme://host:port/base_path (base path optional; typed by you)."),
        planner: str = typer.Option("minimax-m3", "--planner"),
        implementer: str = typer.Option("qwen3.8-27b", "--implementer"),
        reviewer: str = typer.Option("minimax-m3", "--reviewer"),
        force: bool = typer.Option(False, "--force", help="--setup: replace existing defaults."),
        init: bool = typer.Option(False, "--init", help="Create the workspace profile from discovery (no model call)."),
        python: str = typer.Option(None, "--python", help="--init: the project's python.exe when there is no .venv/venv."),
        exclude: list[str] = typer.Option([], "--exclude", help="--init: a glob never copied, read by a model or changed (repeatable), e.g. data/ or docs/VENDOR_*."),
        mandatory_test: list[str] = typer.Option([], "--mandatory-test", help="--init: a test target AIDO verifies on every task (repeatable)."),
        confine_commands: bool = typer.Option(False, "--confine-commands", help="--init: run test commands at Windows Low integrity (Windows refuses writes to ordinary files; not strict folder isolation; reads and network not confined)."),
        check: bool = typer.Option(False, "--check", help="Read-only readiness check of the workspace."),
        authorize: bool = typer.Option(False, "--authorize", help="Grant a persistent workspace authorization (interactive)."),
        revoke: bool = typer.Option(False, "--revoke", help="Revoke the persistent workspace authorization."),
    ) -> None:
        """No model is called and no workspace file is written here. Exit 0 done
        / ready, 1 refused / not ready, 3 cancelled."""
        actions = [a for a in (setup, init, check, authorize, revoke) if a]
        if len(actions) != 1:
            typer.echo("REFUSED [usage]: pass exactly one of --setup, --init, --check, --authorize, --revoke.", err=True)
            raise typer.Exit(1)
        try:
            if setup:
                if (from_project is None) == (endpoint is None):
                    raise wm.WorkspaceModeError("usage", "--setup needs exactly one of --from-project or --endpoint")
                if from_project is not None:
                    from ai_dev_orchestrator.agent.config import load_agent_config

                    src, _ = load_agent_config(pj.project_path(from_project))
                    e = src.provider.endpoint
                    ep = {"scheme": e.scheme, "host": e.host, "port": e.port, "base_path": e.base_path}
                    harness = {"node_executable": src.harness.node_executable, "pi_cli_js": src.harness.pi_cli_js,
                               "tools_bin_dir": src.harness.tools_bin_dir}
                else:
                    ep = pj.parse_endpoint(endpoint)
                    harness = {"node_executable": pj.default_node(), "pi_cli_js": pj.default_pi_cli(),
                               "tools_bin_dir": pj.default_tools_bin()}
                path = wm.write_defaults(endpoint=ep, planner=planner, implementer=implementer, reviewer=reviewer,
                                         harness=harness, force=force)
                _echo(f"Workspace defaults written: {path}")
                _echo(f"  endpoint authority {ep['scheme']}://{ep['host']}:{ep['port']}{ep['base_path']}; planner {planner}, "
                      f"implementer {implementer}, reviewer {reviewer}")
                return
            root = _workspace_root(workspace or Path.cwd())
            if init:
                path = wm.ensure_profile(root, python=python, out=_echo, exclude=list(exclude), confine=confine_commands,
                                         mandatory_targets=list(mandatory_test))
                _echo(f"Workspace profile: {path}")
                return
            path = wm.profile_path_for(root)
            if not path.is_file():
                raise wm.WorkspaceModeError("workspace_profile_missing", f"no workspace profile yet for {root} (agent-workspace --init, or just agent-do --workspace)")
            if check:
                ok, lines = pj.check_project(path, dict(os.environ))
                for line in lines:
                    _echo(line)
                _echo("READY" if ok else "NOT READY")
                if not ok:
                    raise typer.Exit(1)
                return
            if revoke:
                kept = wm.revoke_authorization(path)
                _echo(f"Revoked; the record was kept as {kept.name}." if kept else "There is no persistent authorization for this workspace.")
                return
            _require_terminal()
            record = _workspace_authorization_persistent(path)
            if record is None:
                raise typer.Exit(3)
        except (AgentSessionRefused, pj.ProjectError, wm.WorkspaceModeError) as exc:
            _refused(exc)

    @app.command("agent-endpoints", short_help="Model endpoints and the combined model catalog: add, list, refresh, test (no project content is sent).")
    def agent_endpoints(
        list_: bool = typer.Option(False, "--list", help="List the endpoints and their last refresh."),
        catalog: bool = typer.Option(False, "--catalog", help="Show the combined model catalog (model@endpoint)."),
        add: str = typer.Option(None, "--add", help="Add an endpoint with this id (lowercase, e.g. litellm, gpu2)."),
        url: str = typer.Option(None, "--url", help="--add: scheme://host:port/base_path (explicit port; e.g. https://llm.example:443/v1)."),
        name: str = typer.Option(None, "--name", help="--add: a display name."),
        key_env: str = typer.Option(None, "--key-env", help="--add: the NAME of the environment variable holding the key (omit for a keyless endpoint)."),
        allow_http: bool = typer.Option(False, "--allow-http", help="--add: acknowledge plaintext http (NOT TLS-encrypted)."),
        replace: bool = typer.Option(False, "--replace", help="--add: replace an existing endpoint of this id."),
        remove: str = typer.Option(None, "--remove", help="Remove this endpoint."),
        disable: str = typer.Option(None, "--disable"),
        enable: str = typer.Option(None, "--enable"),
        refresh: bool = typer.Option(False, "--refresh", help="Ask every enabled endpoint (or --id) for its models (GET /models)."),
        test: str = typer.Option(None, "--test", help="Refresh one endpoint and report the result."),
        id_: str = typer.Option(None, "--id", help="--refresh: only this endpoint."),
        add_model: str = typer.Option(None, "--add-model", help="model@endpoint: add a model by hand when listing is unavailable."),
        context: int = typer.Option(None, "--context", help="--add-model: the model's context window."),
        max_output: int = typer.Option(None, "--max-output", help="--add-model: the model's max output tokens."),
    ) -> None:
        """Discovery sends the endpoint's own key to that endpoint only, follows no
        redirect, ignores proxy settings and sends no project content. An advertised
        model is not proof of tool support or quality. Exit 0 done, 1 refused."""
        from ai_dev_orchestrator.agent import endpoints as ep

        actions = [a for a in (list_, catalog, add, remove, disable, enable, refresh, test, add_model) if a]
        if len(actions) != 1:
            typer.echo("REFUSED [usage]: pass exactly one of --list, --catalog, --add, --remove, --disable, --enable, "
                       "--refresh, --test, --add-model.", err=True)
            raise typer.Exit(1)
        try:
            if add:
                if not url:
                    raise ep.EndpointError("usage", "--add needs --url scheme://host:port/base_path")
                entry = ep.add_endpoint(add, url, name=name, key_env=key_env, allow_http=allow_http, replace=replace)
                _echo(f"Endpoint {add} saved: {ep.base_url(entry)}" + ("" if entry["endpoint"]["scheme"] == "https" else "  NOT TLS-ENCRYPTED")
                      + f"; key {entry['api_key_env'] or 'none (keyless)'}.")
                _echo(f"Next: ai-dev-orchestrator agent-endpoints --test {add}")
                return
            if remove or disable or enable:
                if remove:
                    ep.remove_endpoint(remove)
                else:
                    ep.set_enabled(disable or enable, bool(enable))
                _echo("Done. Profiles that route a role to it keep their own copy; agent-team changes them.")
                return
            if add_model:
                eid, model = ep.parse_selector(add_model)
                meta = {k: v for k, v in (("context_window", context), ("max_output_tokens", max_output)) if v}
                ep.add_manual_model(eid, model, meta or None)
                _echo(f"Manual model {model}@{eid} added to the catalog.")
                return
            if refresh or test:
                for eid, status in ep.refresh(test or id_).items():
                    _echo(f"  {eid}: {status}")
                if test:
                    rows = [r for r in ep.combined_catalog() if r["endpoint"] == test]
                    for r in rows:
                        _echo(f"    {r['model']}@{r['endpoint']}" + (f"  (context {r['advertised_context']})" if r.get("advertised_context") else "")
                              + ("  [manual]" if r["source"] == "manual" else "") + ("  [stale]" if r["stale"] else ""))
                return
            reg = ep.load_registry()
            if list_:
                cat = ep.load_catalog()
                if not reg["endpoints"]:
                    _echo("No endpoints yet: ai-dev-orchestrator agent-endpoints --add <id> --url https://host:port/v1 --key-env <VAR>")
                for eid, e in reg["endpoints"].items():
                    c = cat["endpoints"].get(eid) or {}
                    _echo(f"{eid:<12} {'enabled ' if e.get('enabled', True) else 'DISABLED'} {ep.base_url(e)}"
                          + ("" if e["endpoint"]["scheme"] == "https" else "  NOT TLS-ENCRYPTED")
                          + f"  key {e.get('api_key_env') or 'none'}  ({e.get('display_name')})")
                    _echo(f"{'':<12} last refresh {c.get('last_refresh') or 'never'}; status {c.get('status') or 'unknown'}"
                          + (f" ({c['error']})" if c.get("error") else "") + f"; {len(c.get('models') or [])} discovered, "
                          f"{len(e.get('manual_models') or [])} manual" + ("; STALE" if c.get("stale") else ""))
                return
            rows = ep.combined_catalog()
            if not rows:
                _echo("The catalog is empty: add an endpoint and run agent-endpoints --refresh.")
            for i, r in enumerate(rows, 1):
                flags = [f for f, on in (("manual", r["source"] == "manual"), ("stale", r["stale"]), ("endpoint disabled", not r["enabled"])) if on]
                _echo(f"{i:>3}) {r['model']}@{r['endpoint']}" + (f"  context {r['advertised_context']}" if r.get("advertised_context") else "")
                      + (f"  [{', '.join(flags)}]" if flags else ""))
        except (ep.EndpointError, pj.ProjectError) as exc:
            _refused(exc)

    @app.command("agent-team", short_help="Show or set which model@endpoint plays each agent role, globally or per workspace.")
    def agent_team(
        workspace: Path = typer.Option(None, "--workspace", file_okay=False, help="Set/show this workspace's team (default: the machine default team)."),
        show: bool = typer.Option(False, "--show", help="Show the team."),
        planner: str = typer.Option(None, "--planner", help="model@endpoint"),
        implementer: str = typer.Option(None, "--implementer", help="model@endpoint"),
        reviewer: list[str] = typer.Option([], "--reviewer", help="model@endpoint of a REQUIRED reviewer (repeatable; all must approve)."),
        advisory_reviewer: list[str] = typer.Option([], "--advisory-reviewer", help="model@endpoint of an advisory reviewer (shown, never gates)."),
        tester: str = typer.Option(None, "--tester", help="model@endpoint of the optional Tester (writes new test files first; needs a pytest project). Omit to turn it off."),
    ) -> None:
        """A change applies to later runs only, and makes the workspace authorization
        stale (agent-do asks once again, showing every destination). Exit 0 done, 1
        refused, 3 cancelled."""
        from ai_dev_orchestrator.agent import endpoints as ep
        from ai_dev_orchestrator.agent.config import AgentConfigError, load_agent_config

        try:
            path = None
            if workspace is not None:
                path = wm.profile_path_for(_workspace_root(workspace))
                if not path.is_file():
                    raise wm.WorkspaceModeError("workspace_profile_missing", f"no workspace profile yet for {workspace} (agent-workspace --init)")
            if show:
                if path is not None:
                    config, _ = load_agent_config(path)
                    _echo(f"Team of {config.workspace_path}:")
                    for line in ep.team_summary(config):
                        _echo(line)
                else:
                    team = wm.load_defaults().get("team")
                    _echo("Machine default team: " + (", ".join(f"{k} {v}" for k, v in team.items() if v) if team else
                                                     "none (new workspaces use the single-endpoint defaults)"))
                return
            if planner is None and implementer is None and not reviewer:
                _require_terminal()
                team = _choose_team_interactively(ep)
                if team is None:
                    raise typer.Exit(3)
            else:
                if not (planner and implementer and reviewer):
                    raise ep.EndpointError("usage", "name --planner, --implementer and at least one --reviewer (or none, for the menu)")
                team = ep.parse_team(planner=planner, implementer=implementer, reviewers=list(reviewer),
                                     advisory=list(advisory_reviewer), tester=tester)
            if path is None:
                import yaml

                dpath = wm.DEFAULTS_PATH
                data = wm.load_defaults()
                for (eid, model) in ([team["planner"], team["implementer"]] + [(e, m) for e, m, _r in team["reviewers"]]
                                     + ([team["tester"]] if team.get("tester") else [])):
                    ep.require_selectable(eid, model)
                data["team"] = ep.team_to_defaults(team)
                dpath.write_text("# AIDO Workspace Mode machine defaults (models, endpoint authority, harness, team). No credential here.\n"
                                 + yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
                _echo(f"Machine default team saved ({dpath}); new workspace profiles use it.")
                return
            _apply_team_to_profile(ep, path, team)
        except (AgentSessionRefused, pj.ProjectError, wm.WorkspaceModeError, ep.EndpointError, AgentConfigError) as exc:
            _refused(exc)

    def _choose_team_interactively(ep) -> dict | None:
        from ai_dev_orchestrator.agent import interaction as ix

        rows = [r for r in ep.combined_catalog() if r["enabled"]]
        if not rows:
            raise ep.EndpointError("catalog_empty", "the catalog is empty: agent-endpoints --add, then --refresh")
        choices = [ix.Choice(f"{r['model']}@{r['endpoint']}", "manual entry" if r["source"] == "manual" else
                             ("stale" if r["stale"] else "")) for r in rows]

        def pick(question: str, extra: list | None = None) -> str | None:
            a = ix.choose(input, _echo, question=question, choices=choices + (extra or []))
            return a.key if a.decided else None

        team_sel = {}
        for role in ("planner", "implementer"):
            team_sel[role] = pick(f"\n{role.upper()}: pick a model")
            if team_sel[role] is None:
                return None
        revs = []
        done = ix.Choice("done", "no more reviewers")
        while len(revs) < 4:
            k = pick(f"\nREVIEWER {len(revs) + 1} (required; all required reviewers must approve)", [done] if revs else None)
            if k is None:
                return None
            if k == "done":
                break
            revs.append(k)
        return ep.parse_team(planner=team_sel["planner"], implementer=team_sel["implementer"], reviewers=revs)

    def _apply_team_to_profile(ep, path: Path, team: dict) -> None:
        import yaml

        from ai_dev_orchestrator.agent.config import AgentSessionConfig, load_agent_config

        load_agent_config(path)  # the current profile must be valid first
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        new, notes = ep.apply_team(cfg, team)
        try:
            config = AgentSessionConfig.model_validate(new)
        except Exception as exc:  # noqa: BLE001 - reported; nothing written
            raise ep.EndpointError("team_invalid", f"that team is not valid for this profile: {exc}") from None
        body = (wm.PROFILE_HEADER.format(root=config.workspace_path)
                + "# Role team set by agent-team (model@endpoint per role); endpoints: copied from the endpoint registry.\n"
                + yaml.safe_dump(new, sort_keys=False, allow_unicode=True)).encode("utf-8")
        tmp = path.with_name(".workspace.yaml.new")
        tmp.write_bytes(body)
        os.replace(tmp, path)
        _echo(f"Team saved to {path} (applies to the next run):")
        for line in ep.team_summary(config):
            _echo(line)
        for n in notes:
            _echo("  note: " + n)
        _, why = wm.check_authorization(path, config)
        if why != "valid":
            _echo("The workspace authorization no longer covers this team; agent-do will show every destination and ask once.")

    def _workspace_authorization_persistent(path: Path) -> dict | None:
        from ai_dev_orchestrator.agent.config import load_agent_config

        config, _ = load_agent_config(path)
        record, _why = wm.check_authorization(path, config)
        if record is not None:
            _echo(f"A valid persistent authorization exists (expires {record['expires_at']}); revoke it first to grant a new one.")
            return record
        return _workspace_authorization(path, allow_session=False)
