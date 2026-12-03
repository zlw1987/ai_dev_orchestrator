"""Candidate integrity for an agent run (P1-AGENT-2, R-1 / R-2 / F-3).

A *candidate* is the exact change a run produced: for each changed editable
file, its baseline pre-image and its post-image, plus the complete diff, the
task, the plan, the config and the verification evidence that belong to it.

:func:`load_candidate` re-derives and cross-checks all of it from the run
directory every time it is needed (acceptance display, acceptance record,
apply, review start, review run), and refuses on any inconsistency rather than
recomputing an approval around changed content:

- the frozen task and config bytes hash to what the plan bound;
- the result binds this exact plan and is a verified, acceptable result;
- the diff file hashes to what the result recorded, AND re-deriving the diff
  from the baseline pre-images and the candidate post-images reproduces it
  byte for byte;
- every pre-image comes from the run's baseline copy and matches the baseline
  manifest and the plan; every post-image matches the result;
- the verification record the result points at exists, passed, and its output
  file still hashes to what the record says.

Post-images come from the write-once ``candidate/`` snapshot (results written
by P1-AGENT-2) or, for P1-AGENT-1 results that predate it, from the session
copy ``workspace/`` — in both cases checked against the recorded SHA-256.

:func:`acceptance_subject` is the canonical description of what a human sees
and decides on; its SHA-256 is recorded with the decision and re-computed
after the prompt, so content changed during the prompt is refused.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent.workspace import FileChange, file_diff, sha256_bytes

RESULT_SCHEMAS = ("aido-agent-session-result.v1", "aido-agent-session-result.v2")


class CandidateIntegrityError(Exception):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


def _fail(category: str, message: str) -> CandidateIntegrityError:
    return CandidateIntegrityError(category, message)


@dataclass
class FrozenInputs:
    plan_bytes: bytes
    plan: dict
    task_bytes: bytes
    config_bytes: bytes

    @property
    def plan_sha256(self) -> str:
        return sha256_bytes(self.plan_bytes)

    @property
    def task_sha256(self) -> str:
        return sha256_bytes(self.task_bytes)

    @property
    def config_sha256(self) -> str:
        return sha256_bytes(self.config_bytes)

    @property
    def task_text(self) -> str:
        return self.task_bytes.decode("utf-8")


def read_frozen_inputs(run_dir: Path) -> FrozenInputs:
    """Read the plan, task and config bytes once and check the plan's bindings."""
    try:
        plan_bytes = (run_dir / rd.PLAN_FILE).read_bytes()
        plan = json.loads(plan_bytes.decode("utf-8"))
        task_bytes = (run_dir / rd.TASK_FILE).read_bytes()
        config_bytes = (run_dir / rd.CONFIG_FILE).read_bytes()
    except (OSError, ValueError, UnicodeDecodeError):
        raise _fail("record_unreadable", "the run's plan, task or config file is missing or unreadable") from None
    if not isinstance(plan, dict):
        raise _fail("record_unreadable", "the session plan is not a JSON object")
    if sha256_bytes(task_bytes) != plan.get("task", {}).get("sha256"):
        raise _fail("task_changed", f"{rd.TASK_FILE} no longer matches the task digest bound by the session plan")
    if sha256_bytes(config_bytes) != plan.get("agent_config_sha256"):
        raise _fail("config_changed", "the run's frozen config copy does not match the plan")
    try:
        task_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise _fail("task_changed", f"{rd.TASK_FILE} is not UTF-8") from None
    return FrozenInputs(plan_bytes, plan, task_bytes, config_bytes)


@dataclass
class Candidate:
    run_dir: Path
    inputs: FrozenInputs
    result: dict
    result_sha256: str
    diff_bytes: bytes
    manifest: dict
    manifest_sha256: str
    changes: list[FileChange]
    pre_images: dict[str, bytes]
    post_images: dict[str, bytes]
    source: str
    verification: dict
    verification_record_sha256: str
    warnings: list[str] = field(default_factory=list)

    @property
    def diff_sha256(self) -> str:
        return sha256_bytes(self.diff_bytes)

    @property
    def diff_text(self) -> str:
        return self.diff_bytes.decode("utf-8")

    @property
    def plan(self) -> dict:
        return self.inputs.plan

    @property
    def run_id(self) -> str:
        return self.plan["run_id"]


def load_candidate(run_dir: Path) -> Candidate:
    """Load and cross-check the verified candidate of ``run_dir`` (see module doc)."""
    inputs = read_frozen_inputs(run_dir)
    plan = inputs.plan
    try:
        result_bytes = (run_dir / rd.RESULT_FILE).read_bytes()
        result = json.loads(result_bytes.decode("utf-8"))
        diff_bytes = (run_dir / rd.DIFF_FILE).read_bytes()
        manifest_bytes = (run_dir / rd.BASELINE_MANIFEST_FILE).read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise _fail("record_unreadable", "the run's result, diff or baseline manifest is missing or unreadable") from None
    if not isinstance(result, dict) or result.get("schema") not in RESULT_SCHEMAS:
        raise _fail("result_unsupported", "the session result has an unsupported schema")
    if result.get("run_id") != plan.get("run_id") or result.get("plan_sha256") != inputs.plan_sha256:
        raise _fail("result_mismatch", "the session result does not bind this session plan")
    v2 = result["schema"].endswith(".v2")
    if v2 and (result.get("task_sha256") != inputs.task_sha256 or result.get("agent_config_sha256") != inputs.config_sha256):
        raise _fail("result_mismatch", "the session result does not bind this task and config")
    if result.get("status") != "verified" or result.get("acceptable") is not True:
        raise _fail("candidate_not_verified", f"the run's result is {result.get('status')!r}, not a verified candidate")
    if sha256_bytes(diff_bytes) != result.get("changes", {}).get("diff_sha256"):
        raise _fail("diff_changed", f"{rd.DIFF_FILE} no longer matches the diff digest the result recorded")

    editable = plan.get("workspace", {}).get("editable", {})
    for rel, meta in editable.items():
        if manifest.get(rel, {}).get("sha256") != meta.get("sha256"):
            raise _fail("baseline_mismatch", f"the baseline manifest does not match the plan for {rel}")
    if v2 and result.get("baseline_manifest_sha256") != sha256_bytes(manifest_bytes):
        raise _fail("baseline_mismatch", "the baseline manifest does not match the result")

    raw_changes = result.get("changes", {}).get("changes")
    if not isinstance(raw_changes, list) or not raw_changes:
        raise _fail("candidate_empty", "the result records no changed file")
    changes = [FileChange(**c) for c in raw_changes]
    paths = [c.path for c in changes]
    if len(set(paths)) != len(paths) or paths != sorted(paths):
        raise _fail("candidate_malformed", "the result's changed files are duplicated or out of order")
    source = "candidate_snapshot" if v2 else "legacy_session_copy"
    post_root = run_dir / (rd.CANDIDATE_DIR if v2 else "workspace")
    pre_images: dict[str, bytes] = {}
    post_images: dict[str, bytes] = {}
    rendered: list[str] = []
    for change in changes:
        if change.path not in editable:
            raise _fail("candidate_out_of_scope", f"{change.path} is not an editable file of the plan")
        if change.pre_sha256 != editable[change.path]["sha256"]:
            raise _fail("baseline_mismatch", f"the recorded pre-image of {change.path} is not the planned baseline")
        try:
            pre = (run_dir / "baseline").joinpath(*change.path.split("/")).read_bytes()
            post = post_root.joinpath(*change.path.split("/")).read_bytes()
        except OSError:
            raise _fail("candidate_missing", f"the run no longer holds both images of {change.path}") from None
        if sha256_bytes(pre) != change.pre_sha256:
            raise _fail("baseline_changed", f"the run's baseline copy of {change.path} changed")
        if sha256_bytes(post) != change.post_sha256:
            raise _fail("candidate_changed", f"the candidate post-image of {change.path} no longer matches the result")
        try:
            text, _, _ = file_diff(change.path, pre, post)
        except UnicodeDecodeError:
            raise _fail("candidate_malformed", f"{change.path} is not UTF-8") from None
        rendered.append(text)
        pre_images[change.path] = pre
        post_images[change.path] = post
    if "".join(rendered).encode("utf-8") != diff_bytes:
        raise _fail("diff_inconsistent", f"{rd.DIFF_FILE} is not the diff of the baseline and the candidate post-images")

    verifications = result.get("verifications") or []
    if not verifications or not verifications[-1].get("passed"):
        raise _fail("candidate_not_verified", "the result has no passing final verification")
    final = verifications[-1]
    if v2 and final.get("candidate_consistent_after_verification") is not True:
        raise _fail("candidate_not_verified", "the final verification did not prove the candidate unchanged")
    try:
        record_bytes = (run_dir / "verification" / f"{final['label']}.json").read_bytes()
        record = json.loads(record_bytes.decode("utf-8"))
        output = (run_dir / record["output_file"]).read_bytes()
    except (OSError, ValueError, KeyError, UnicodeDecodeError):
        raise _fail("verification_evidence_missing", "the final verification record or its output is missing") from None
    if sha256_bytes(output) != record.get("output_sha256") or record.get("passed") is not True:
        raise _fail("verification_evidence_changed", "the final verification record or output no longer matches")
    warnings = []
    if not v2:
        warnings.append(
            "This run predates P1-AGENT-2: its verification ran in the agent's session copy, before the "
            "post-verification candidate check existed. A review-only session re-verifies the candidate first."
        )
    return Candidate(
        run_dir=run_dir,
        inputs=inputs,
        result=result,
        result_sha256=sha256_bytes(result_bytes),
        diff_bytes=diff_bytes,
        manifest=manifest,
        manifest_sha256=sha256_bytes(manifest_bytes),
        changes=changes,
        pre_images=pre_images,
        post_images=post_images,
        source=source,
        verification=final,
        verification_record_sha256=sha256_bytes(record_bytes),
        warnings=warnings,
    )


def candidate_subject(c: Candidate) -> dict:
    """What a review is bound to: the exact task, baseline, candidate, diff and
    verification evidence of one run."""
    return {
        "run_id": c.run_id,
        "plan_sha256": c.inputs.plan_sha256,
        "task_sha256": c.inputs.task_sha256,
        "agent_config_sha256": c.inputs.config_sha256,
        "result_sha256": c.result_sha256,
        "diff_sha256": c.diff_sha256,
        "baseline_head": c.plan["workspace"]["head"],
        "baseline_manifest_sha256": c.manifest_sha256,
        "candidate_source": c.source,
        "candidate": {ch.path: {"pre_sha256": ch.pre_sha256, "post_sha256": ch.post_sha256} for ch in c.changes},
        "verification": {
            "label": c.verification["label"],
            "record_sha256": c.verification_record_sha256,
            "output_sha256": c.verification["output_sha256"],
            "passed": True,
        },
    }


def collect_reviews(c: Candidate) -> tuple[list[dict], list[str]]:
    """Every completed, valid review bound to this candidate, plus notes about
    reviews that exist but are not usable (pending, failed).

    A review-only result whose plan is not bound to exactly this candidate is
    an inconsistency and refuses; it is never silently skipped."""
    reviews: list[dict] = []
    notes: list[str] = []
    original = c.result.get("review") or {}
    if original.get("status") == "valid":
        rel = original.get("review_file", "review/review.json")
        try:
            data = (c.run_dir / rel).read_bytes()
            body = json.loads(data.decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            raise _fail("review_evidence_missing", "the session's review record is missing or unreadable") from None
        if "review_sha256" in original and original["review_sha256"] != sha256_bytes(data):
            raise _fail("review_evidence_changed", "the session's review record no longer matches the result")
        reviews.append(
            {"id": "session", "kind": "session_review", "model": original.get("model"), "file": rel,
             "sha256": sha256_bytes(data), "verdict": body.get("verdict"), "body": body}
        )
    reviews_root = c.run_dir / rd.REVIEWS_DIR
    if reviews_root.is_dir():
        subject = candidate_subject(c)
        for d in sorted(p for p in reviews_root.iterdir() if p.is_dir()):
            if not (d / rd.REVIEW_RESULT_FILE).is_file():
                if (d / rd.REVIEW_STARTED_FILE).is_file():
                    notes.append(f"review {d.name}: started but has no result (interrupted)")
                continue
            try:
                plan_bytes = (d / rd.REVIEW_PLAN_FILE).read_bytes()
                plan = json.loads(plan_bytes.decode("utf-8"))
                res = json.loads((d / rd.REVIEW_RESULT_FILE).read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                raise _fail("review_evidence_missing", f"review {d.name} has an unreadable record") from None
            if res.get("review_plan_sha256") != sha256_bytes(plan_bytes) or plan.get("subject") != subject:
                raise _fail("review_evidence_inconsistent", f"review {d.name} is not bound to this exact candidate")
            review = res.get("review") or {}
            if review.get("status") != "valid":
                notes.append(f"review {d.name} ({plan.get('reviewer', {}).get('model')}): {res.get('status')}, no valid review")
                continue
            try:
                data = (d / review["review_file"]).read_bytes()
                body = json.loads(data.decode("utf-8"))
            except (OSError, ValueError, KeyError, UnicodeDecodeError):
                raise _fail("review_evidence_missing", f"review {d.name}'s review record is missing") from None
            if sha256_bytes(data) != review.get("review_sha256"):
                raise _fail("review_evidence_changed", f"review {d.name}'s review record no longer matches its result")
            reviews.append(
                {"id": d.name, "kind": "review_only", "model": review.get("model"),
                 "file": f"{rd.REVIEWS_DIR}/{d.name}/{review['review_file']}", "sha256": sha256_bytes(data),
                 "verdict": body.get("verdict"), "body": body}
            )
    return reviews, notes


def acceptance_subject(c: Candidate, reviews: list[dict]) -> dict:
    """The exact subject of a human acceptance decision."""
    subject = candidate_subject(c)
    subject["reviews"] = [{k: r[k] for k in ("id", "kind", "model", "file", "sha256", "verdict")} for r in reviews]
    return subject


def subject_sha256(subject: dict) -> str:
    return rd.sha256_hex(rd.canonical_json(subject))
