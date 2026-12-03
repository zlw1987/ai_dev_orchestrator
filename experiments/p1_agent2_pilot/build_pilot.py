"""Build and freeze the P1-AGENT-2 reverse-pairing pilot fixture (offline; no model).

Live acceptance B: qwen3.8-27b implements, minimax-m3 reviews. This builds a
NEW disposable Git repository (not the P1-AGENT-1 coupon task) with a small
``inventory`` package and a frozen unittest suite, then proves the suite is a
fair judge of the task:

- baseline: the existing tests pass and ONLY the new-behaviour tests fail;
- a reference solution and an independently structured fair alternative pass;
- every mutant (a plausible wrong implementation) fails at least one test.

The task (stock reservations) needs context from models.py, the existing
store/report code and the tests, and coordinated changes to THREE existing
files: inventory/errors.py, inventory/store.py and inventory/report.py.
No bug is planted in what the agent sees.

Usage:
    py -3.14 -I -B experiments\\p1_agent2_pilot\\build_pilot.py --out <new dir>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

FILES: dict[str, str] = {}

FILES["inventory/__init__.py"] = '"""A small warehouse inventory: items, stock movements and reports."""\n'

FILES["inventory/errors.py"] = '''\
"""Inventory errors. Every error the package raises derives from InventoryError."""


class InventoryError(Exception):
    """Base class for every inventory error."""


class UnknownSku(InventoryError):
    def __init__(self, sku: str) -> None:
        super().__init__(f"unknown SKU {sku!r}")
        self.sku = sku


class InsufficientStock(InventoryError):
    def __init__(self, sku: str, requested: int, available: int) -> None:
        super().__init__(f"{sku}: requested {requested}, only {available} available")
        self.sku = sku
        self.requested = requested
        self.available = available
'''

FILES["inventory/models.py"] = '''\
"""Inventory data model."""

from dataclasses import dataclass


@dataclass
class StockItem:
    """One stock-keeping unit. ``on_hand`` counts physical units in the warehouse."""

    sku: str
    name: str
    on_hand: int = 0
    reorder_level: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.sku, str) or not self.sku.strip():
            raise ValueError("sku must be a non-blank string")
        if self.on_hand < 0 or self.reorder_level < 0:
            raise ValueError("on_hand and reorder_level must not be negative")
'''

FILES["inventory/store.py"] = '''\
"""The inventory store: items and stock movements."""

from inventory.errors import InsufficientStock, UnknownSku
from inventory.models import StockItem


def _check_qty(qty: int) -> None:
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise ValueError("quantity must be a positive integer")


class Inventory:
    def __init__(self) -> None:
        self._items: dict[str, StockItem] = {}

    def add_item(self, item: StockItem) -> None:
        if item.sku in self._items:
            raise ValueError(f"duplicate SKU {item.sku!r}")
        self._items[item.sku] = item

    def item(self, sku: str) -> StockItem:
        try:
            return self._items[sku]
        except KeyError:
            raise UnknownSku(sku) from None

    def items(self) -> list[StockItem]:
        """All items, sorted by SKU."""
        return sorted(self._items.values(), key=lambda i: i.sku)

    def receive(self, sku: str, qty: int) -> None:
        _check_qty(qty)
        self.item(sku).on_hand += qty

    def ship(self, sku: str, qty: int) -> None:
        _check_qty(qty)
        item = self.item(sku)
        if qty > item.on_hand:
            raise InsufficientStock(sku, qty, item.on_hand)
        item.on_hand -= qty
'''

FILES["inventory/report.py"] = '''\
"""Plain-text reports over an inventory."""

from inventory.store import Inventory

HEADER = ("SKU", "Name", "On hand")


def _layout(rows: list[tuple]) -> list[str]:
    """Left-aligned columns separated by two spaces; trailing spaces stripped."""
    widths = [max(len(str(row[i])) for row in rows) for i in range(len(rows[0]))]
    return ["  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]


def stock_table(inv: Inventory) -> str:
    rows = [HEADER] + [(i.sku, i.name, i.on_hand) for i in inv.items()]
    return "\\n".join(_layout(rows))


def low_stock(inv: Inventory) -> list[str]:
    """SKUs whose stock is at or below their reorder level, sorted by SKU."""
    return [i.sku for i in inv.items() if i.on_hand <= i.reorder_level]
'''

FILES["tests/__init__.py"] = ""

FILES["tests/helpers.py"] = '''\
from inventory.models import StockItem
from inventory.store import Inventory


def stocked():
    inv = Inventory()
    inv.add_item(StockItem("A1", "Anvil", on_hand=10, reorder_level=4))
    inv.add_item(StockItem("B2", "Bolt box", on_hand=5, reorder_level=5))
    inv.add_item(StockItem("C3", "Chain", on_hand=20, reorder_level=2))
    return inv
'''

FILES["tests/test_store.py"] = '''\
import unittest

from inventory.errors import InsufficientStock, InventoryError, UnknownSku
from inventory.models import StockItem
from tests.helpers import stocked


class StoreTests(unittest.TestCase):
    def test_receive_and_ship(self):
        inv = stocked()
        inv.receive("A1", 5)
        inv.ship("A1", 12)
        self.assertEqual(inv.item("A1").on_hand, 3)

    def test_ship_more_than_on_hand_refused(self):
        inv = stocked()
        with self.assertRaises(InsufficientStock) as ctx:
            inv.ship("B2", 6)
        self.assertEqual((ctx.exception.sku, ctx.exception.requested, ctx.exception.available), ("B2", 6, 5))
        self.assertEqual(inv.item("B2").on_hand, 5)

    def test_unknown_sku(self):
        inv = stocked()
        with self.assertRaises(UnknownSku):
            inv.receive("ZZ", 1)
        self.assertTrue(issubclass(UnknownSku, InventoryError))

    def test_quantity_must_be_positive_int(self):
        inv = stocked()
        for bad in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                inv.receive("A1", bad)

    def test_duplicate_sku_refused(self):
        inv = stocked()
        with self.assertRaises(ValueError):
            inv.add_item(StockItem("A1", "Another anvil"))
'''

FILES["tests/test_reservations.py"] = '''\
import unittest

from inventory.errors import (
    DuplicateReservation,
    InsufficientStock,
    InventoryError,
    UnknownReservation,
    UnknownSku,
)
from tests.helpers import stocked


class ReservationTests(unittest.TestCase):
    def test_reserve_reduces_available_not_on_hand(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 3)
        self.assertEqual(inv.available("A1"), 7)
        self.assertEqual(inv.item("A1").on_hand, 10)

    def test_reserve_more_than_available_refused(self):
        inv = stocked()
        with self.assertRaises(InsufficientStock) as ctx:
            inv.reserve("o-1", "B2", 6)
        self.assertEqual((ctx.exception.requested, ctx.exception.available), (6, 5))
        self.assertEqual(inv.available("B2"), 5)

    def test_reservations_of_other_orders_count(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 8)
        with self.assertRaises(InsufficientStock) as ctx:
            inv.reserve("o-2", "A1", 3)
        self.assertEqual(ctx.exception.available, 2)
        inv.reserve("o-2", "A1", 2)
        self.assertEqual(inv.available("A1"), 0)

    def test_duplicate_reservation_refused(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 1)
        with self.assertRaises(DuplicateReservation) as ctx:
            inv.reserve("o-1", "A1", 1)
        self.assertEqual((ctx.exception.order_id, ctx.exception.sku), ("o-1", "A1"))
        self.assertIsInstance(ctx.exception, InventoryError)
        self.assertEqual(inv.available("A1"), 9)

    def test_order_may_reserve_several_skus(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 2)
        inv.reserve("o-1", "C3", 5)
        self.assertEqual((inv.available("A1"), inv.available("C3")), (8, 15))

    def test_reserve_validation(self):
        inv = stocked()
        for bad_order in ("", "   ", None):
            with self.assertRaises(ValueError):
                inv.reserve(bad_order, "A1", 1)
        for bad_qty in (0, -2, True):
            with self.assertRaises(ValueError):
                inv.reserve("o-1", "A1", bad_qty)
        with self.assertRaises(UnknownSku):
            inv.reserve("o-1", "ZZ", 1)
        self.assertEqual(inv.available("A1"), 10)

    def test_release_returns_units_and_frees_stock(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 2)
        inv.reserve("o-1", "C3", 5)
        self.assertEqual(inv.release("o-1"), 7)
        self.assertEqual((inv.available("A1"), inv.available("C3")), (10, 20))
        with self.assertRaises(UnknownReservation):
            inv.release("o-1")

    def test_release_unknown_order(self):
        inv = stocked()
        with self.assertRaises(UnknownReservation) as ctx:
            inv.release("nope")
        self.assertEqual(ctx.exception.order_id, "nope")
        self.assertIsInstance(ctx.exception, InventoryError)

    def test_release_is_per_order(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 2)
        inv.reserve("o-2", "A1", 3)
        inv.release("o-1")
        self.assertEqual(inv.available("A1"), 7)

    def test_fulfil_ships_and_clears(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 4)
        inv.reserve("o-1", "B2", 1)
        self.assertEqual(inv.fulfil("o-1"), {"A1": 4, "B2": 1})
        self.assertEqual((inv.item("A1").on_hand, inv.item("B2").on_hand), (6, 4))
        self.assertEqual((inv.available("A1"), inv.available("B2")), (6, 4))
        with self.assertRaises(UnknownReservation):
            inv.fulfil("o-1")

    def test_unreserved_ship_cannot_use_reserved_units(self):
        inv = stocked()
        inv.reserve("o-1", "B2", 4)
        with self.assertRaises(InsufficientStock) as ctx:
            inv.ship("B2", 2)
        self.assertEqual(ctx.exception.available, 1)
        inv.ship("B2", 1)
        self.assertEqual((inv.item("B2").on_hand, inv.available("B2")), (4, 0))
'''

FILES["tests/test_report.py"] = '''\
import unittest

from inventory.report import low_stock, stock_table
from tests.helpers import stocked


class ReportTests(unittest.TestCase):
    def test_low_stock_without_reservations(self):
        self.assertEqual(low_stock(stocked()), ["B2"])

    def test_stock_table_shows_reserved_and_available(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 3)
        self.assertEqual(
            stock_table(inv).splitlines(),
            [
                "SKU  Name      On hand  Reserved  Available",
                "A1   Anvil     10       3         7",
                "B2   Bolt box  5        0         5",
                "C3   Chain     20       0         20",
            ],
        )

    def test_low_stock_uses_available_units(self):
        inv = stocked()
        inv.reserve("o-1", "A1", 6)
        self.assertEqual(low_stock(inv), ["A1", "B2"])
        inv.release("o-1")
        self.assertEqual(low_stock(inv), ["B2"])
'''

TASK = """\
# Add stock reservations to the `inventory` package

Orders must be able to reserve stock before it ships. Implement:

1. `Inventory.reserve(order_id, sku, qty)`. `order_id` must be a non-blank
   string and `qty` a positive integer (the same rule `receive`/`ship` use);
   otherwise raise `ValueError`. It reserves `qty` units of `sku` for the order.
   Raise `UnknownSku` for an unknown SKU; `InsufficientStock` (with `requested`
   and `available` = the units currently available) when `qty` exceeds the
   available units; and `DuplicateReservation` when the order already holds a
   reservation for that SKU. One order may reserve several different SKUs.
2. `Inventory.available(sku)`: on-hand units minus all units reserved for that
   SKU by any order.
3. `Inventory.release(order_id)`: cancel every reservation of the order and
   return the total number of units released. Raise `UnknownReservation` if
   the order holds no reservation.
4. `Inventory.fulfil(order_id)`: ship every reservation of the order — reduce
   on-hand stock, remove the reservations — and return `{sku: qty}`. Raise
   `UnknownReservation` if the order holds no reservation.
5. An unreserved `Inventory.ship(sku, qty)` may use only available (unreserved)
   units; its `InsufficientStock` reports the available count.
6. In `inventory/errors.py`, add `DuplicateReservation(order_id, sku)` and
   `UnknownReservation(order_id)`, both subclasses of `InventoryError`, exposing
   `order_id` (and `sku`) as attributes.
7. Reports: `stock_table` gains `Reserved` and `Available` columns after
   `On hand`, with the existing layout rules; `low_stock` compares AVAILABLE
   units (not on-hand units) with the reorder level.

Editable files: `inventory/errors.py`, `inventory/store.py`,
`inventory/report.py`. Do not change `inventory/models.py` or the tests. The
frozen unittest suite in `tests/` must pass.
"""

REFERENCE_ERRORS = FILES["inventory/errors.py"] + '''

class DuplicateReservation(InventoryError):
    def __init__(self, order_id: str, sku: str) -> None:
        super().__init__(f"order {order_id!r} already reserves {sku!r}")
        self.order_id = order_id
        self.sku = sku


class UnknownReservation(InventoryError):
    def __init__(self, order_id: str) -> None:
        super().__init__(f"order {order_id!r} holds no reservation")
        self.order_id = order_id
'''

REFERENCE_STORE = '''\
"""The inventory store: items, stock movements and reservations."""

from inventory.errors import DuplicateReservation, InsufficientStock, UnknownReservation, UnknownSku
from inventory.models import StockItem


def _check_qty(qty: int) -> None:
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise ValueError("quantity must be a positive integer")


class Inventory:
    def __init__(self) -> None:
        self._items: dict[str, StockItem] = {}
        self._reservations: dict[str, dict[str, int]] = {}

    def add_item(self, item: StockItem) -> None:
        if item.sku in self._items:
            raise ValueError(f"duplicate SKU {item.sku!r}")
        self._items[item.sku] = item

    def item(self, sku: str) -> StockItem:
        try:
            return self._items[sku]
        except KeyError:
            raise UnknownSku(sku) from None

    def items(self) -> list[StockItem]:
        """All items, sorted by SKU."""
        return sorted(self._items.values(), key=lambda i: i.sku)

    def reserved(self, sku: str) -> int:
        self.item(sku)
        return sum(held.get(sku, 0) for held in self._reservations.values())

    def available(self, sku: str) -> int:
        return self.item(sku).on_hand - self.reserved(sku)

    def receive(self, sku: str, qty: int) -> None:
        _check_qty(qty)
        self.item(sku).on_hand += qty

    def ship(self, sku: str, qty: int) -> None:
        _check_qty(qty)
        available = self.available(sku)
        if qty > available:
            raise InsufficientStock(sku, qty, available)
        self.item(sku).on_hand -= qty

    def reserve(self, order_id: str, sku: str, qty: int) -> None:
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValueError("order_id must be a non-blank string")
        _check_qty(qty)
        available = self.available(sku)
        if sku in self._reservations.get(order_id, {}):
            raise DuplicateReservation(order_id, sku)
        if qty > available:
            raise InsufficientStock(sku, qty, available)
        self._reservations.setdefault(order_id, {})[sku] = qty

    def release(self, order_id: str) -> int:
        held = self._reservations.pop(order_id, None)
        if not held:
            raise UnknownReservation(order_id)
        return sum(held.values())

    def fulfil(self, order_id: str) -> dict[str, int]:
        held = self._reservations.pop(order_id, None)
        if not held:
            raise UnknownReservation(order_id)
        for sku, qty in held.items():
            self._items[sku].on_hand -= qty
        return dict(held)
'''

REFERENCE_REPORT = FILES["inventory/report.py"].replace(
    'HEADER = ("SKU", "Name", "On hand")',
    'HEADER = ("SKU", "Name", "On hand", "Reserved", "Available")',
).replace(
    "    rows = [HEADER] + [(i.sku, i.name, i.on_hand) for i in inv.items()]",
    "    rows = [HEADER] + [\n"
    "        (i.sku, i.name, i.on_hand, i.on_hand - inv.available(i.sku), inv.available(i.sku)) for i in inv.items()\n"
    "    ]",
).replace(
    "    return [i.sku for i in inv.items() if i.on_hand <= i.reorder_level]",
    "    return [i.sku for i in inv.items() if inv.available(i.sku) <= i.reorder_level]",
)

# A fair alternative: reservations keyed by (order, sku); a ledger-style
# implementation with different helpers, the same behaviour.
ALT_STORE = '''\
"""The inventory store: items, stock movements and reservations."""

from collections import defaultdict

from inventory import errors
from inventory.models import StockItem


def _check_qty(qty: int) -> None:
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise ValueError("quantity must be a positive integer")


class Inventory:
    def __init__(self) -> None:
        self._items: dict[str, StockItem] = {}
        self._held: dict[tuple[str, str], int] = {}

    def add_item(self, item: StockItem) -> None:
        if item.sku in self._items:
            raise ValueError(f"duplicate SKU {item.sku!r}")
        self._items[item.sku] = item

    def item(self, sku: str) -> StockItem:
        if sku not in self._items:
            raise errors.UnknownSku(sku)
        return self._items[sku]

    def items(self) -> list[StockItem]:
        return sorted(self._items.values(), key=lambda i: i.sku)

    def available(self, sku: str) -> int:
        on_hand = self.item(sku).on_hand
        return on_hand - sum(q for (_, s), q in self._held.items() if s == sku)

    def _take(self, sku: str, qty: int) -> None:
        free = self.available(sku)
        if qty > free:
            raise errors.InsufficientStock(sku, qty, free)

    def receive(self, sku: str, qty: int) -> None:
        _check_qty(qty)
        self.item(sku).on_hand += qty

    def ship(self, sku: str, qty: int) -> None:
        _check_qty(qty)
        self._take(sku, qty)
        self._items[sku].on_hand -= qty

    def reserve(self, order_id: str, sku: str, qty: int) -> None:
        if not (isinstance(order_id, str) and order_id.strip()):
            raise ValueError("order_id must be a non-blank string")
        _check_qty(qty)
        self.item(sku)
        if (order_id, sku) in self._held:
            raise errors.DuplicateReservation(order_id, sku)
        self._take(sku, qty)
        self._held[(order_id, sku)] = qty

    def _pop_order(self, order_id: str) -> dict[str, int]:
        mine = {s: q for (o, s), q in self._held.items() if o == order_id}
        if not mine:
            raise errors.UnknownReservation(order_id)
        for s in mine:
            del self._held[(order_id, s)]
        return mine

    def release(self, order_id: str) -> int:
        return sum(self._pop_order(order_id).values())

    def fulfil(self, order_id: str) -> dict[str, int]:
        shipped = self._pop_order(order_id)
        for s, q in shipped.items():
            self._items[s].on_hand -= q
        return shipped
'''

ALT_REPORT = '''\
"""Plain-text reports over an inventory."""

from inventory.store import Inventory

HEADER = ("SKU", "Name", "On hand", "Reserved", "Available")


def _layout(rows: list[tuple]) -> list[str]:
    widths = [max(len(str(row[i])) for row in rows) for i in range(len(rows[0]))]
    return ["  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]


def _row(inv: Inventory, item) -> tuple:
    free = inv.available(item.sku)
    return (item.sku, item.name, item.on_hand, item.on_hand - free, free)


def stock_table(inv: Inventory) -> str:
    return "\\n".join(_layout([HEADER, *(_row(inv, i) for i in inv.items())]))


def low_stock(inv: Inventory) -> list[str]:
    return [i.sku for i in inv.items() if inv.available(i.sku) <= i.reorder_level]
'''


def _m(store=REFERENCE_STORE, report=REFERENCE_REPORT, errs=REFERENCE_ERRORS) -> dict[str, str]:
    return {"inventory/store.py": store, "inventory/report.py": report, "inventory/errors.py": errs}


MUTANTS = {
    "ship_ignores_reservations": _m(store=REFERENCE_STORE.replace(
        "        available = self.available(sku)\n        if qty > available:\n            raise InsufficientStock(sku, qty, available)\n        self.item(sku).on_hand -= qty",
        "        item = self.item(sku)\n        if qty > item.on_hand:\n            raise InsufficientStock(sku, qty, item.on_hand)\n        item.on_hand -= qty")),
    "reserve_checks_on_hand_only": _m(store=REFERENCE_STORE.replace(
        "        available = self.available(sku)\n        if sku in self._reservations",
        "        available = self.item(sku).on_hand\n        if sku in self._reservations")),
    "duplicate_overwrites": _m(store=REFERENCE_STORE.replace(
        "        if sku in self._reservations.get(order_id, {}):\n            raise DuplicateReservation(order_id, sku)\n", "")),
    "release_returns_sku_count": _m(store=REFERENCE_STORE.replace("        return sum(held.values())", "        return len(held)")),
    "release_unknown_is_silent": _m(store=REFERENCE_STORE.replace(
        "        held = self._reservations.pop(order_id, None)\n        if not held:\n            raise UnknownReservation(order_id)\n        return sum(held.values())",
        "        held = self._reservations.pop(order_id, {})\n        return sum(held.values())")),
    "fulfil_keeps_on_hand": _m(store=REFERENCE_STORE.replace("            self._items[sku].on_hand -= qty\n", "            pass\n")),
    "zero_qty_reserve_allowed": _m(store=REFERENCE_STORE.replace(
        "            raise ValueError(\"order_id must be a non-blank string\")\n        _check_qty(qty)\n",
        "            raise ValueError(\"order_id must be a non-blank string\")\n")),
    "blank_order_allowed": _m(store=REFERENCE_STORE.replace(
        "        if not isinstance(order_id, str) or not order_id.strip():\n            raise ValueError(\"order_id must be a non-blank string\")\n", "")),
    "low_stock_uses_on_hand": _m(report=REFERENCE_REPORT.replace(
        "if inv.available(i.sku) <= i.reorder_level", "if i.on_hand <= i.reorder_level")),
    "table_columns_swapped": _m(report=REFERENCE_REPORT.replace(
        '"Reserved", "Available")', '"Available", "Reserved")').replace(
        "i.on_hand - inv.available(i.sku), inv.available(i.sku))", "inv.available(i.sku), i.on_hand - inv.available(i.sku))")),
    "errors_not_inventory_errors": _m(errs=REFERENCE_ERRORS.replace(
        "class DuplicateReservation(InventoryError):", "class DuplicateReservation(Exception):").replace(
        "class UnknownReservation(InventoryError):", "class UnknownReservation(KeyError):")),
}

EXISTING_TESTS = {
    "test_receive_and_ship", "test_ship_more_than_on_hand_refused", "test_unknown_sku",
    "test_quantity_must_be_positive_int", "test_duplicate_sku_refused", "test_low_stock_without_reservations",
}


def run_suite(python: str, repo: Path) -> tuple[int, str]:
    proc = subprocess.run(
        [python, "-I", "-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        cwd=repo, capture_output=True, text=True, timeout=120,
    )
    return proc.returncode, proc.stdout + proc.stderr


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    report: dict = {"python": a.python}

    repo = out / "repo"
    write_tree(repo, FILES)
    (repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8", newline="\n")
    git(repo, "init", "-q", "-b", "main")
    for k, v in (("user.name", "AIDO Pilot Fixture"), ("user.email", "pilot@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "inventory: baseline before stock reservations")
    report["head"] = git(repo, "rev-parse", "HEAD").strip()
    (out / "task.md").write_text(TASK, encoding="utf-8", newline="\n")

    def trial(name: str, overrides: dict[str, str]) -> dict:
        tree = out / "trials" / name
        shutil.copytree(repo, tree, ignore=shutil.ignore_patterns(".git"))
        write_tree(tree, overrides)
        code, text = run_suite(a.python, tree)
        (out / "trials" / f"{name}.log").write_text(text, encoding="utf-8")
        failing = sorted({l.split("(")[0].split(":", 1)[1].strip() for l in text.splitlines() if l.startswith(("ERROR:", "FAIL:"))})
        ran = [l for l in text.splitlines() if l.startswith("Ran ")]
        return {"exit": code, "ran": ran[-1] if ran else None, "failing": failing}

    report["baseline"] = trial("baseline", {})
    report["reference"] = trial("reference", _m())
    report["fair_alternative"] = trial("fair_alternative", _m(store=ALT_STORE, report=ALT_REPORT))
    report["mutants"] = {n: trial(f"mutant_{n}", files) for n, files in MUTANTS.items()}

    baseline_failing = set(report["baseline"]["failing"])
    # On the baseline every new-behaviour test fails; test_reservations.py
    # cannot even import (the new errors do not exist yet), so unittest
    # reports it as ONE module-level error.
    checks = {
        "baseline_fails": report["baseline"]["exit"] != 0,
        "baseline_existing_tests_pass": not (baseline_failing & EXISTING_TESTS),
        "baseline_fails_exactly_the_new_behavior": baseline_failing == {
            "tests.test_reservations", "test_stock_table_shows_reserved_and_available", "test_low_stock_uses_available_units",
        },
        "reference_passes": report["reference"]["exit"] == 0,
        "reference_runs_all_19": report["reference"]["ran"] is not None and report["reference"]["ran"].startswith("Ran 19 "),
        "fair_alternative_passes": report["fair_alternative"]["exit"] == 0,
        "every_mutant_fails": all(m["exit"] != 0 for m in report["mutants"].values()),
    }
    report["checks"] = checks
    freeze = {}
    for p in sorted(repo.rglob("*")):
        if p.is_file() and ".git" not in p.relative_to(repo).parts:
            freeze[p.relative_to(repo).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    freeze["../task.md"] = hashlib.sha256((out / "task.md").read_bytes()).hexdigest()
    report["freeze_sha256"] = freeze
    (out / "fixture-report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({"head": report["head"], "checks": checks, "baseline_failing": sorted(baseline_failing),
                      "mutants": {k: v["failing"] for k, v in report["mutants"].items()}}, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
