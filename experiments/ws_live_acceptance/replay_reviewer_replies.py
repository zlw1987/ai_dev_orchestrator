"""Replay the recorded live reviewer replies through the amended reply-envelope
rule (WS-A12, 2026-12-21) and the unchanged strict parser. Offline; changes no
record. Writes evidence/reply-envelope-replay.txt.

Usage: .venv\\Scripts\\python.exe experiments\\ws_live_acceptance\\replay_reviewer_replies.py
"""

from __future__ import annotations

from pathlib import Path

from ai_dev_orchestrator.agent.review_team import review_reply_text
from ai_dev_orchestrator.review.models import ReviewParseError, ReviewValidationError, parse_model_review_response

EVIDENCE = Path(__file__).resolve().parent / "evidence"


def verdict(text: str) -> str:
    try:
        return "valid: " + parse_model_review_response(text).verdict
    except (ReviewParseError, ReviewValidationError) as exc:
        return "REJECTED (" + str(exc).split(".")[0][:90] + ")"


def main() -> None:
    rows = ["Recorded live reviewer replies: strict parser alone (as run on 2026-12-19) -> with the amended envelope rule", ""]
    for f in sorted(EVIDENCE.glob("run-*/*final-message.txt")):
        text = f.read_bytes().decode("utf-8")
        inner, envelope = review_reply_text(text)
        before, after = verdict(text), verdict(inner)
        rows.append(f"{f.parent.name} {f.name.removesuffix('__final-message.txt')}\n    {before}\n -> {after}"
                    + (f"  [{envelope}]" if envelope else "") + ("   CHANGED" if before != after else ""))
    out = EVIDENCE / "reply-envelope-replay.txt"
    out.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
