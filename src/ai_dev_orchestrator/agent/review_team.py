"""Multiple independent reviewers of one verified candidate (WS-A12).

Each configured reviewer reviews the SAME verified candidate copy on its own:
sequentially, with the same prompt, and without seeing another reviewer's
conclusions about this candidate. AIDO then merges the results
deterministically (no model merges anything):

- every reviewer's own review stays on disk, with its endpoint, model,
  attempts and status;
- findings are merged only when they are exactly equivalent (same severity
  class is NOT required: same category, same line and the same message after
  whitespace and case folding); the merged finding keeps the highest severity
  and the label of every reviewer that raised it. Anything else stays a
  separate finding with its own origin, so a dissent is never folded away;
- the gate is a conjunction over REQUIRED reviewers: it passes only when every
  required reviewer returned a valid ``approve`` review of this candidate. An
  unavailable, invalid or invalidated required review makes the result
  ``incomplete`` (never approval). Advisory reviewers are shown, never gate.

The merged review has the strict review's top-level shape (verdict, summary,
findings, residual_risks, human_notes), plus provenance, so the released
renderers and the acceptance binding read it unchanged.
"""

from __future__ import annotations

import json
import re

MERGED_SCHEMA = "aido-merged-review.v1"
SEVERITY_ORDER = ("blocker", "major", "minor", "nit")

GATE_PASSED = "all_required_approved"
GATE_CHANGES = "changes_requested"
GATE_HUMAN = "needs_human_review"
GATE_INCOMPLETE = "incomplete"


JSON_FENCE = "json_fence"
_FENCE_OPENERS = ("```", "```json")


def review_reply_text(text: str) -> tuple[str, str | None]:
    """WS-A12 (amended 2026-12-21), Workspace Mode only: the text the strict
    review parser gets, and the envelope AIDO removed (``json_fence`` or None).

    A reply is unwrapped only when it is, as a whole, ONE Markdown code fence:
    after surrounding whitespace, the first line is exactly ``` or ```json, the
    last line is exactly ```, and no line between them starts a fence. Nothing
    else is touched: prose before or after the fence, a second fence, a missing
    closing fence or another language tag leaves the reply unchanged, so the
    strict parser rejects it. The text inside is passed on verbatim -- never
    searched, trimmed of content, completed or repaired -- and the strict
    parser still decides."""
    if not isinstance(text, str):
        return text, None
    lines = text.strip().split("\n")
    if (
        len(lines) >= 3
        and lines[0].rstrip().lower() in _FENCE_OPENERS
        and lines[-1].rstrip() == "```"
        and not any(line.lstrip().startswith("```") for line in lines[1:-1])
    ):
        return "\n".join(lines[1:-1]), JSON_FENCE
    return text, None


def reviewer_label(index: int, endpoint_id: str, model: str) -> str:
    return f"R{index + 1} {model} @ {endpoint_id}"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def merge_findings(entries: list[dict]) -> list[dict]:
    """``entries``: per reviewer {label, body}. Exact-equivalence merge with
    provenance; ordered by severity, then first appearance."""
    merged: list[dict] = []
    index: dict[tuple, dict] = {}
    for e in entries:
        body = e.get("body")
        if not body:
            continue
        for f in body.get("findings", []):
            key = (f.get("category"), f.get("line"), _norm(f.get("message", "")))
            hit = index.get(key)
            if hit is None:
                hit = {
                    "severity": f["severity"],
                    "category": f["category"],
                    "line": f.get("line"),
                    "message": f["message"],
                    "suggested_action": f["suggested_action"],
                    "raised_by": [e["label"]],
                    "severities": {e["label"]: f["severity"]},
                }
                index[key] = hit
                merged.append(hit)
                continue
            if e["label"] not in hit["raised_by"]:
                hit["raised_by"].append(e["label"])
            hit["severities"][e["label"]] = f["severity"]
            if SEVERITY_ORDER.index(f["severity"]) < SEVERITY_ORDER.index(hit["severity"]):
                hit["severity"] = f["severity"]
    order = {id(m): i for i, m in enumerate(merged)}
    merged.sort(key=lambda m: (SEVERITY_ORDER.index(m["severity"]), order[id(m)]))
    for m in merged:
        if len(m["raised_by"]) > 1:
            m["message"] = f"{m['message']} [raised by {', '.join(m['raised_by'])}]"
        else:
            m["message"] = f"{m['message']} [raised by {m['raised_by'][0]}]"
    return merged


def gate_of(entries: list[dict]) -> str:
    required = [e for e in entries if e["required"]]
    if any(e["status"] != "valid" for e in required):
        return GATE_INCOMPLETE
    verdicts = [e["verdict"] for e in required]
    if all(v == "approve" for v in verdicts):
        return GATE_PASSED
    if any(v == "changes_requested" for v in verdicts):
        return GATE_CHANGES
    return GATE_HUMAN


def merge(entries: list[dict]) -> dict:
    """``entries``: one per configured reviewer, in team order:
    {label, endpoint, model, required, status, verdict, body, review_file,
    review_sha256, attempts}. Returns the merged review document."""
    gate = gate_of(entries)
    verdict = {GATE_PASSED: "approve", GATE_CHANGES: "changes_requested"}.get(gate, "needs_human_review")
    parts = []
    for e in entries:
        role = "required" if e["required"] else "advisory"
        parts.append(f"{e['label']} ({role}): " + (e["verdict"] if e["status"] == "valid" else f"NO VALID REVIEW ({e['status']})"))
    gate_text = {
        GATE_PASSED: "every required reviewer approved this exact candidate",
        GATE_CHANGES: "at least one required reviewer requested changes; that dissent stands until a new candidate is reviewed",
        GATE_HUMAN: "no required reviewer requested changes, but at least one asked for a human decision",
        GATE_INCOMPLETE: "at least one required reviewer produced no valid review of this candidate: the review is INCOMPLETE, not approved",
    }[gate]
    notes = []
    risks: list[str] = []
    for e in entries:
        body = e.get("body")
        if body:
            notes.append(f"{e['label']} summary: {body.get('summary', '')}")
            for n in body.get("human_notes", []):
                notes.append(f"{e['label']}: {n}")
            for r in body.get("residual_risks", []):
                if r not in risks:
                    risks.append(r)
    return {
        "schema": MERGED_SCHEMA,
        "verdict": verdict,
        "gate": gate,
        "summary": f"Reviewer team ({len(entries)}): " + "; ".join(parts) + f". Gate: {gate_text}.",
        "findings": merge_findings(entries),
        "residual_risks": risks,
        "human_notes": notes,
        "merge_policy": ("deterministic: findings merged only when category, line and normalized message are equal; "
                         "the gate requires a valid approve from every required reviewer of the same candidate"),
        "reviewers": [
            {k: e.get(k) for k in ("label", "endpoint", "model", "required", "status", "verdict", "review_file", "review_sha256")}
            for e in entries
        ],
    }


_VERDICT_WEIGHT = {"approve": 0, "needs_human_review": 1, "changes_requested": 2}


def completeness(config, session_review: dict, reviews: list[dict]) -> dict:
    """R-BETA-1: which REQUIRED reviewers returned a valid review of this exact
    candidate, from the session's own review and from completed review-only
    sessions bound to the same candidate (``candidate.collect_reviews``).

    A required reviewer is the pair (endpoint, model) the run configured: a
    review by any other model, or by the same model at another endpoint, never
    stands in for it. If one reviewer reviewed the candidate more than once, its
    most critical verdict counts, so repeating a review cannot erase a dissent."""
    session = next((r for r in reviews if r["kind"] == "session_review"), None)
    members = ((session or {}).get("body") or {}).get("reviewers") or []
    entries = []
    for i, rv in enumerate(config.reviewers):
        eid = config.role_endpoint_id(rv)
        authority = config.endpoint_authority(eid)
        own = members[i] if config.multi_reviewer and i < len(members) else (session_review if not config.multi_reviewer else {})
        valid = own.get("status") == "valid"
        entry = {
            "index": i,
            "label": reviewer_label(i, eid, rv.model),
            "endpoint_id": eid,
            "model": rv.model,
            "required": rv.required,
            "status": own.get("status") or "missing",
            "verdict": own.get("verdict") if valid else None,
            "source": "session" if valid else None,
        }
        for r in reviews:
            dest = r.get("reviewer") or {}
            if r["kind"] != "review_only" or dest.get("model") != rv.model or dest.get("endpoint_id") != eid or (
                dest.get("endpoint") != {"scheme": authority.scheme, "host": authority.host, "port": authority.port,
                                         "base_path": authority.base_path, "transport_tls": authority.scheme == "https"}
            ):
                continue
            if entry["status"] != "valid" or _VERDICT_WEIGHT.get(r["verdict"], 1) > _VERDICT_WEIGHT.get(entry["verdict"], 1):
                entry.update(status="valid", verdict=r["verdict"], source=f"review-only {r['id']}")
        entries.append(entry)
    required = [e for e in entries if e["required"]]
    missing = [e["label"] for e in required if e["status"] != "valid"]
    return {
        "complete": not missing,
        "gate": gate_of(entries),
        "required": required,
        "advisory": [e for e in entries if not e["required"]],
        "missing": missing,
    }


def completeness_text(doc: dict) -> str:
    n, total = len(doc["required"]) - len(doc["missing"]), len(doc["required"])
    head = f"{n} of {total} required reviewer(s) returned a valid review of this exact candidate"
    if doc["complete"]:
        return f"REVIEW COMPLETE: {head}; gate {doc['gate']}."
    miss = ", ".join(f"{e['label']} ({e['status']})" for e in doc["required"] if e["status"] != "valid")
    return f"REVIEW INCOMPLETE: {head}. Missing: {miss}. This is not an approval."


def merged_bytes(doc: dict) -> bytes:
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n"
