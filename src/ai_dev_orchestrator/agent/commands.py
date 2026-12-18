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
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session,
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


def _review_recovery_hint(run: Path) -> str:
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
    ) -> None:
        """On a PLANNING project (agent-init --planning) AIDO first plans the task:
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
        reviewer, which must be the run's reviewer)."""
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
        _require_terminal()
        try:
            if run_dir is not None:
                config_path = pj.project_path(project) if project else None
                run = run_dir
                stage = rd.derive_stage(run)
                if stage not in ("awaiting_session_approval", "approved_ready_to_run", "awaiting_acceptance"):
                    _echo(status_text(run))
                    raise pl.PlanningRefused(
                        "wrong_stage",
                        f"this run is at stage {stage!r}; agent-do --run-dir continues a run awaiting its session approval, "
                        "approved and ready to run, or awaiting its final decision",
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
            if rd.derive_stage(run) == "awaiting_session_approval":
                answer = approve_session(run, ask=input, out=_echo)
                if answer != "approve":
                    if answer == "cancelled":
                        _echo(f"Continue later with: ai-dev-orchestrator agent-do --run-dir \"{run}\" --transmit-approved-source --real-agent")
                    raise typer.Exit(3 if answer == "cancelled" else 0)
            if rd.derive_stage(run) == "approved_ready_to_run":
                result = run_session(run, out=_echo, ask=input)
                _echo("")
                if not result["acceptable"]:
                    _echo(status_text(run))
                    raise typer.Exit(2)
                _echo("The session produced a verified candidate. Final decision:\n")
            answer = _decide(run, config_path)
            _echo(f"stage: {rd.derive_stage(run)}   (run directory: {run})")
        except (AgentSessionRefused, rd.RunDirError, pj.ProjectError, pl.PlanningRefused) as exc:
            _refused(exc)
        _accept_exit(answer)

    def _decide(run: Path, project_path: Path | None) -> str:
        """The final decision, with reviewer-only recovery when it is chosen:
        start (offline) -> its own approval -> AIDO re-verification + review ->
        the final decision again. The implementer is never invoked again."""
        while True:
            answer = accept_session(run, ask=input, out=_echo)
            if answer != "review_requested":
                return answer
            if project_path is None:
                _echo(_review_recovery_hint(run))
                return answer
            review_dir = start_review(run, project_path=project_path, require_run_reviewer=True)
            _echo(f"\nReviewer-only session created: {review_dir}\n")
            decision = approve_review(review_dir, ask=input, out=_echo)
            if decision != "approve":
                _echo(review_status_text(review_dir))
                _echo(f"The run keeps awaiting your decision: ai-dev-orchestrator agent-do --run-dir \"{run}\" --project <project> --transmit-approved-source --real-agent")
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
