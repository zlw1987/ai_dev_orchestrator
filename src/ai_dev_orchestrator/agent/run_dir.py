"""Agent-session run directory: write-once records and a derived stage.

Every AIDO record here is created exclusively (``O_EXCL``) and never rewritten.
The stage is derived from which records exist, every time; there is no state
store and no caller-supplied stage.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

CONFIG_FILE = "00-agent-config.yaml"
TASK_FILE = "01-task.md"
PLAN_FILE = "02-session-plan.json"
APPROVAL_FILE = "03-session-approval.json"
RUN_STARTED_FILE = "04-run-started.json"
RESULT_FILE = "05-session-result.json"
DIFF_FILE = "05-changes.diff"
DECISION_FILE = "06-acceptance-decision.json"
APPLY_FILE = "07-apply-result.json"
BASELINE_MANIFEST_FILE = "10-baseline-manifest.json"
CANDIDATE_DIR = "candidate"
REVIEWS_DIR = "reviews"

# Reviewer-only session (P1-AGENT-2, F-3): <run>/reviews/<review-id>/
REVIEW_CONFIG_FILE = "00-review-config.yaml"
REVIEW_PLAN_FILE = "01-review-plan.json"
REVIEW_APPROVAL_FILE = "02-review-approval.json"
REVIEW_STARTED_FILE = "03-review-started.json"
REVIEW_RESULT_FILE = "04-review-result.json"

APPROVAL_TTL = timedelta(minutes=60)

STAGES = (
    "awaiting_session_approval",
    "session_rejected",
    "approval_expired",
    "approved_ready_to_run",
    "run_incomplete",
    "failed",
    "awaiting_acceptance",
    "rejected",
    "apply_interrupted",
    "apply_refused",
    "apply_partial",
    "accepted_applied_verified",
    "accepted_applied_verification_failed",
    "accepted_applied_unverified",
)

REVIEW_STAGES = (
    "awaiting_review_approval",
    "review_rejected",
    "review_approval_expired",
    "review_approved_ready_to_run",
    "review_incomplete",
    "review_completed",
)


class RunDirError(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def new_run_id(now: datetime | None = None) -> str:
    moment = now or utc_now()
    return moment.strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)


def write_once(path: Path, data: bytes) -> None:
    """Create ``path`` exclusively. An existing file is never overwritten."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
    except FileExistsError:
        raise RunDirError("record_exists", f"{path.name} already exists; it is never rewritten") from None
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def write_json_once(path: Path, value: object) -> None:
    write_once(path, json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n")


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RunDirError("record_unreadable", f"{path.name} is missing or not valid JSON") from None
    if not isinstance(value, dict):
        raise RunDirError("record_unreadable", f"{path.name} is not a JSON object")
    return value


def plan_sha256(run_dir: Path) -> str:
    """Digest of the session plan exactly as written (the bytes a human approved)."""
    return sha256_hex((run_dir / PLAN_FILE).read_bytes())


def derive_stage(run_dir: Path, *, now: datetime | None = None) -> str:
    if not (run_dir / PLAN_FILE).is_file():
        raise RunDirError("not_an_agent_run", "no session plan in this directory")
    if not (run_dir / APPROVAL_FILE).is_file():
        return "awaiting_session_approval"
    approval = read_json(run_dir / APPROVAL_FILE)
    if approval.get("plan_sha256") != plan_sha256(run_dir):
        raise RunDirError("approval_mismatch", "the approval does not bind this session plan")
    if approval.get("decision") == "reject":
        return "session_rejected"
    if not (run_dir / RUN_STARTED_FILE).is_file():
        approved_at = parse_iso(approval["approved_at"])
        if (now or utc_now()) - approved_at > APPROVAL_TTL:
            return "approval_expired"
        return "approved_ready_to_run"
    if not (run_dir / RESULT_FILE).is_file():
        return "run_incomplete"
    result = read_json(run_dir / RESULT_FILE)
    if not result.get("acceptable"):
        return "failed"
    if not (run_dir / DECISION_FILE).is_file():
        return "awaiting_acceptance"
    decision = read_json(run_dir / DECISION_FILE)
    if decision.get("result_sha256") != sha256_hex((run_dir / RESULT_FILE).read_bytes()):
        raise RunDirError("decision_mismatch", "the acceptance decision does not bind this result")
    if "diff_sha256" in decision and decision["diff_sha256"] != sha256_hex((run_dir / DIFF_FILE).read_bytes()):
        raise RunDirError("decision_mismatch", "the acceptance decision does not bind this diff")
    if decision.get("decision") == "reject":
        return "rejected"
    if not (run_dir / APPLY_FILE).is_file():
        # The decision was recorded but no apply record exists: the apply was
        # interrupted. The repository may or may not have been written.
        return "apply_interrupted"
    return apply_stage(read_json(run_dir / APPLY_FILE))


def apply_stage(apply: dict) -> str:
    """The terminal stage an apply record proves (P1-AGENT-2, R-3).

    Applied-and-verified is only claimed when every accepted file was written,
    AIDO's post-apply verification passed, and (when recorded) the repository
    was still exactly the accepted state after it."""
    applied = apply.get("applied") or []
    if apply.get("refused"):
        return "apply_partial" if applied else "apply_refused"
    if not applied:
        return "apply_refused"
    post = apply.get("post_apply_verification")
    if not isinstance(post, dict) or not post.get("ran", True):
        return "accepted_applied_unverified"
    if not post.get("passed") or post.get("repository_consistent_after_verification") is False:
        return "accepted_applied_verification_failed"
    return "accepted_applied_verified"


def review_plan_sha256(review_dir: Path) -> str:
    return sha256_hex((review_dir / REVIEW_PLAN_FILE).read_bytes())


def derive_review_stage(review_dir: Path, *, now: datetime | None = None) -> str:
    if not (review_dir / REVIEW_PLAN_FILE).is_file():
        raise RunDirError("not_a_review", "no review plan in this directory")
    if not (review_dir / REVIEW_APPROVAL_FILE).is_file():
        return "awaiting_review_approval"
    approval = read_json(review_dir / REVIEW_APPROVAL_FILE)
    if approval.get("review_plan_sha256") != review_plan_sha256(review_dir):
        raise RunDirError("approval_mismatch", "the review approval does not bind this review plan")
    if approval.get("decision") == "reject":
        return "review_rejected"
    if not (review_dir / REVIEW_STARTED_FILE).is_file():
        if (now or utc_now()) - parse_iso(approval["approved_at"]) > APPROVAL_TTL:
            return "review_approval_expired"
        return "review_approved_ready_to_run"
    if not (review_dir / REVIEW_RESULT_FILE).is_file():
        return "review_incomplete"
    return "review_completed"
