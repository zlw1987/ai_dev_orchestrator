# AIDO Daily Beta: release closure package

Base commit: `2cab2254632d7ce0c239484c400e9917b5b0bead` (the installed release).
The change is uncommitted. Nothing was pushed or promoted, and no real model
was called.

## What to decide

Are the three findings that held the release closed, so the Product Owner can
commit, install and use the Daily Beta?

## The three findings

`3-regression/before-after.txt` shows the same three scenarios run on the held
candidate and on this one.

| Finding | Held candidate | This candidate | Tests |
|---|---|---|---|
| R-BETA-1 incomplete team review | `accept` applied the change; the record said 1 valid review | `accept` is not offered. `review` runs only the missing reviewers; `accept-incomplete-review` needs a second yes and is recorded as an override | `test_r1_*` |
| R-BETA-2 reviewer-only destination | showed the default https endpoint, sent to an http endpoint, no plaintext question | shown, consented to, frozen, recorded and used destination are one | `test_r2_*` |
| R-BETA-3 Tester tests across steps | a later step weakened an earlier test; the run was offered for acceptance | the run stops; the original bytes are checked in every round, on resume, before integration and at acceptance | `test_r3_*` |

The tests are in `tests/test_ws_release_closure.py`. They go through planning,
running, review, acceptance, the reviewer-only session and resume with a
scripted model.

## Directly related defects, also fixed

1. `agent-approve` on a team run named only the default endpoint and could skip
   the plaintext question. It now names every destination.
2. A missing reviewer 2 or 3 could not be recovered in a reviewer-only session.
3. An interrupted run asked the Tester again and could get different tests. The
   original tests are now recorded write-once and reused.
4. A reviewer-only session did not run the Tester's tests in its verification.

## Contents

| Folder | What it holds |
|---|---|
| `1-source/` | `source.diff`, the complete change on the base commit; digests of every changed file |
| `2-contracts/` | Product target, contract texts, Workspace Mode boundary, CLAUDE.md. The closure text is in delivery plan section 2 (WS-A12, WS-A15, WS-A16) |
| `3-regression/` | `closure-summary.txt` first; before/after facts; suite, installed-candidate and end-to-end results; the earlier full-suite results |
| `4-live-evidence-sanitized/` | The live runs of 2026-12-19, unchanged. They predate this closure |
| `5-offline-end-to-end/` | The scripted end-to-end run of the real commands, repeated on this code |
| `6-operator-guides/` | Install and rollback; daily use from Windows CMD |

## Where to look

- `agent/review_team.py` `completeness`; `agent/session.py` `_accept_locked`
- `agent/review_session.py` `build_review_plan`, `_check_bindings`; `agent/session.py` `role_destination`, `resolve_routes`
- `agent/session.py` `_rounds_core` (`protected_tests`), `_require_tester_tests`, `_recorded_tester`; `agent/candidate.py` `_check_tester_files`

## Limits

- The closure fixes were exercised offline only.
- The full suite was not repeated. Every test file that uses the agent session
  ran again.
- A Tester's test files are protected, but an implementer could still try to
  neutralize them indirectly, for example with a new `conftest.py`. That shows
  in the diff; AIDO does not detect it.
- An interrupted run or a pending reviewer-only session from an earlier
  candidate may be refused. Start it again.
- Every `accept` and `reject` in the live evidence is Claude Code acting as the
  operator. The Product Owner's own product acceptance is still open.
- Whole-computer write access and strict folder isolation are not implemented.

Folders 3 to 5 are sanitized: endpoint host and port, Windows account and
computer names, and unused model names are replaced.
