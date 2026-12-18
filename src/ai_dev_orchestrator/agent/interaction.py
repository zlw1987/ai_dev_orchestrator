"""One interaction mechanism for every agent-workflow prompt (P1-DAILY-RELIABILITY).

Every human decision of the agent workflow goes through :func:`choose`
(several actions: a numbered menu) or :func:`yes_no` (one binary
confirmation):

- the planning authority;
- the session approval;
- a reviewer-only approval;
- a scope decision;
- the final acceptance.

The rules are policy amendment PO-AMEND-UX1 (approved by the Product Owner on
2026-12-17; policy §21):

- every choice is listed with its meaning. A choice is made by its number, by
  its word (the legacy typed phrases ``approve``, ``transmit``, ``plaintext``,
  ``grant``, ``plan``, ``allow``, ``expand``, ``accept``,
  ``accept-without-review``, ``reject`` remain aliases) or, for a yes/no
  confirmation, by ``y``/``yes`` or ``n``/``no``;
- what was typed is normalized only by removing surrounding whitespace and
  surrounding quote characters and by ignoring case. A real session was lost to
  ``accept-without-review'`` with a stray trailing quote. There is no
  abbreviation, prefix or typo matching: an answer that is not exactly a
  supported choice is not a choice;
- empty, unrecognized or ambiguous input is never a decision. It gets a short
  message and the same question again, and nothing is recorded or changed;
- the outcomes are kept apart:
  - a chosen key (which may be a rejection, a deny, or an explicit cancel that
    records nothing);
  - :data:`INTERRUPTED` (Ctrl-C or end of input);
  - :data:`TOO_MANY_INVALID` (after :data:`INVALID_LIMIT` unrecognized answers
    in a row).

The callers decide what each outcome records. Each record names how the answer
was given (:attr:`Answer.via`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

Ask = Callable[[str], str]
Out = Callable[[str], None]

INTERRUPTED = "interrupted"
TOO_MANY_INVALID = "too_many_invalid"
INVALID_LIMIT = 10

_QUOTES = "'\"`\u2018\u2019\u201c\u201d"
YES = ("y", "yes")
NO = ("n", "no")


@dataclass(frozen=True)
class Choice:
    key: str
    label: str
    aliases: tuple[str, ...] = ()
    yes: bool = False  # selected by y/yes (a yes/no question)
    no: bool = False  # selected by n/no (a yes/no question)


@dataclass(frozen=True)
class Answer:
    key: str  # a Choice.key, INTERRUPTED or TOO_MANY_INVALID
    typed: str = ""  # what the human typed for the deciding answer (raw)
    via: str = "word"  # word | number | yes_no | interrupted | limit

    @property
    def decided(self) -> bool:
        return self.key not in (INTERRUPTED, TOO_MANY_INVALID)


def normalize(text: str) -> str:
    """Trim whitespace and surrounding quote characters, fold case, collapse
    inner whitespace. ``" 'Accept-Without-Review' "`` -> ``accept-without-review``."""
    value = text.strip()
    while value and value[0] in _QUOTES:
        value = value[1:].strip()
    while value and value[-1] in _QUOTES:
        value = value[:-1].strip()
    return " ".join(value.split()).lower()


def menu_lines(choices: list[Choice]) -> list[str]:
    width = max(len(c.key) for c in choices)
    return [f"  {i}) {c.key.ljust(width)}  {c.label}" for i, c in enumerate(choices, 1)]


def _ask(ask: Ask, out: Out, prompt: str) -> str | None:
    try:
        return ask(prompt)
    except (EOFError, KeyboardInterrupt):
        out("")
        return None


def choose(
    ask: Ask, out: Out, *, question: str, choices: list[Choice], invalid_limit: int | None = INVALID_LIMIT
) -> Answer:
    """Show ``question`` and a numbered menu, then ask until one choice is
    made, the human interrupts, or ``invalid_limit`` unrecognized answers were
    typed (``None``: ask until a choice or an interrupt). Nothing is decided
    here: the caller acts only on a returned choice key."""
    words: dict[str, Choice] = {}
    for c in choices:
        for w in (c.key, *c.aliases):
            words[normalize(w)] = c
    yes = [c for c in choices if c.yes]
    no = [c for c in choices if c.no]
    out(question)
    for line in menu_lines(choices):
        out(line)
    prompt = f"Your choice (1-{len(choices)}): "
    invalid = 0
    while True:
        raw = _ask(ask, out, prompt)
        if raw is None:
            return Answer(INTERRUPTED, "", "interrupted")
        value = normalize(raw)
        if value in words:
            return Answer(words[value].key, raw, "word")
        if value.isdigit() and 1 <= int(value) <= len(choices):
            return Answer(choices[int(value) - 1].key, raw, "number")
        if value in YES and len(yes) == 1:
            return Answer(yes[0].key, raw, "yes_no")
        if value in NO and len(no) == 1:
            return Answer(no[0].key, raw, "yes_no")
        invalid += 1
        if invalid_limit is not None and invalid >= invalid_limit:
            out("Too many unrecognized answers. Nothing was decided or recorded.")
            return Answer(TOO_MANY_INVALID, raw, "limit")
        out(
            ("Nothing entered; nothing was decided." if not value else f"'{raw.strip()}' is not one of the choices.")
            + f" Type a number from 1 to {len(choices)}."
        )


def yes_no(
    ask: Ask,
    out: Out,
    *,
    question: str,
    yes_word: str,
    yes_label: str,
    no_label: str = "cancel; nothing is recorded",
) -> Answer:
    """One binary confirmation: ``y``/``yes`` (or the legacy word
    ``yes_word``) versus ``n``/``no``/``cancel``. Returns ``yes_word``,
    ``"cancel"``, :data:`INTERRUPTED` or :data:`TOO_MANY_INVALID`. Empty
    input is never a yes: the question is asked again."""
    words = {normalize(w): yes_word for w in (*YES, yes_word)}
    words.update({normalize(w): "cancel" for w in (*NO, "cancel")})
    out(question)
    out(f"  y = {yes_label}")
    out(f"  n = {no_label}")
    invalid = 0
    while True:
        raw = _ask(ask, out, "Confirm? (y/n): ")
        if raw is None:
            return Answer(INTERRUPTED, "", "interrupted")
        value = normalize(raw)
        if value in words:
            return Answer(words[value], raw, "yes_no" if value in (*YES, *NO) else "word")
        invalid += 1
        if invalid >= INVALID_LIMIT:
            out("Too many unrecognized answers. Nothing was decided or recorded.")
            return Answer(TOO_MANY_INVALID, raw, "limit")
        out(("Nothing entered; nothing was decided." if not value else f"'{raw.strip()}' is not y or n.") + " Type y or n.")


def ask_line(ask: Ask, prompt: str) -> str | None:
    """Free text (a task, plan edit command or feedback). None when interrupted."""
    try:
        return ask(prompt)
    except (EOFError, KeyboardInterrupt):
        return None
