# AIDO Daily Beta: independent review package

Base commit: `2cab2254632d7ce0c239484c400e9917b5b0bead` (the installed release).
The change is uncommitted. Nothing was pushed or promoted.

## What to decide

Is this change ready for the Product Owner to commit, install and use
personally on non-production folders?

## Contents

| Folder | What it holds |
|---|---|
| `1-source/` | `source.diff`, the complete change (`git apply` it to the base commit); digests of every changed file |
| `2-contracts/` | The product target, the contract texts (delivery plan sections 2 and 9), the Workspace Mode boundary, CLAUDE.md |
| `3-regression/` | The full offline suite and the installed-runtime tests |
| `4-live-evidence-sanitized/` | The four live runs of 2026-12-19. Start with `facts.txt` |
| `5-offline-end-to-end/` | The scripted end-to-end run of the real commands |
| `6-operator-guides/` | Install and rollback; daily use from Windows CMD |

## Approval status of the contract texts

| Text | Status |
|---|---|
| WS-A1 to WS-A9 | Approved by the PO, 2026-12-18 |
| WS-A10 to WS-A13 | Approved by the PO, 2026-12-18 |
| WS-A14, WS-A15 | Approved by the PO, 2026-12-19 |
| WS-A12 amendment (one JSON fence around a reply) | Requested by the PO, 2026-12-21; exact text proposed here |
| WS-A16 to WS-A19 | Direction approved by the PO, 2026-12-21, **if** the text and implementation match the product target. Delivery plan section 9 compares them |

## Who accepted what

In the live runs **Claude Code was the operator** of a disposable synthetic
project. Every `accept` and `reject` there is its operator decision. **None is
the Product Owner's product acceptance, which is still open.** The records show
the shared Windows account, so they cannot tell the two apart.

## Live results, as they happened

| Run | Result |
|---|---|
| 1 `…180938Z` | Reviewer 2 found a real defect; one correction; both approved the new version; accepted and applied |
| 2 `…181946Z` | Reviewer 1 genuinely failed twice; the run paused and only that reviewer ran again. The process was then killed deliberately during step 2's review, and the run resumed; accepted and applied |
| 3 `…183523Z` | Both reviewers approved, but the candidate held workaround files caused by a real AIDO defect. **Rejected; nothing was applied** |
| 3b `…184253Z` | The same request after the fix; accepted and applied |

The live runs came before the 2026-12-21 changes. Their records keep the older
confinement wording ("refuses writes outside AIDO's copy"), which overstated
the protection. `reply-envelope-replay.txt` replays the recorded reviewer
replies through the amended rule, offline.

## Sanitizing

Replaced in folders 3 to 5: the internal endpoint's host and port, the Windows
account and computer names, and models on the endpoint that the runs did not
use. Digests inside the records refer to the original files, so they do not
match the sanitized copies; `ORIGINALS.sha256` lists the originals, which stay
on the Product Owner's computer.

## Please check in particular

1. `agent/review_team.py` `review_reply_text`: can any incomplete or ambiguous
   reply become a valid review?
2. `agent/session.py` `_run_steps`, `_resume_locked`: can a missing review ever
   count as approval, or an old review apply to changed bytes?
3. `agent/pi_guard.js` `externalReadRefusal`: whole-computer READ is off unless
   granted, and never allows a write.
4. `agent/confine.py`, `agent/lowil.py`: does any text claim more than
   integrity-level write protection?
5. Delivery plan section 9: is the list of unfinished capabilities complete?
   **Whole-computer write access and strict folder isolation are not
   implemented.**
