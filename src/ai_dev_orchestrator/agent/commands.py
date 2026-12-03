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
"""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.session import (
    AgentSessionRefused,
    accept_session,
    approve_session,
    run_session,
    start_session,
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
        typer.echo("REFUSED [not_a_terminal]: this decision must be typed by a human at a terminal.", err=True)
        raise typer.Exit(1)


def register_agent_commands(app: typer.Typer) -> None:
    from ai_dev_orchestrator.agent.review_session import (
        approve_review,
        review_status_text,
        run_review_session,
        start_review,
    )

    @app.command("agent-start", short_help="Start an agent session: prove the repo and write its plan (offline).")
    def agent_start(
        agent_config: Path = typer.Option(..., "--agent-config", exists=True, dir_okay=False, help="Agent-session YAML."),
        task_file: Path = typer.Option(..., "--task-file", exists=True, dir_okay=False, help="The task, as UTF-8 text."),
    ) -> None:
        """Offline. Reads no credential and contacts no model."""
        try:
            run = start_session(agent_config, task_file)
        except (AgentSessionRefused, rd.RunDirError) as exc:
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
        _echo(f"stage: {rd.derive_stage(run_dir)}")
        if answer == "cancelled":
            raise typer.Exit(3)
        if answer == "apply_refused":
            raise typer.Exit(1)
        if answer in ("accept_unverified", "apply_partial"):
            raise typer.Exit(2)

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
        review_config: Path = typer.Option(..., "--review-config", exists=True, dir_okay=False, help="Review YAML (reviewer; optional harness/provider)."),
    ) -> None:
        """Offline. The implementer is never invoked; the run's records are never modified."""
        try:
            review = start_review(run_dir, review_config)
        except (AgentSessionRefused, rd.RunDirError) as exc:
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
