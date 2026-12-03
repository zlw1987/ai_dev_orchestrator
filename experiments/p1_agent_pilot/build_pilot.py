"""Build and freeze the P1-AGENT-1 pilot fixture (offline; no model).

Creates a disposable Git repository with a small `shop` package and a frozen
unittest suite, then proves the suite is a fair judge of the task:

- baseline: the existing tests pass and ONLY the new coupon tests fail;
- a reference solution and an independently written fair alternative pass;
- every mutant (a plausible wrong implementation) fails at least one test.

The task needs context from several files (money.py, cart.py, catalog.py,
the tests) and coordinated changes to two existing files (pricing.py and
receipt.py). Nothing here is ever given to a model; only the repository is.

Usage:
    py -3.14 -I -B experiments\\p1_agent_pilot\\build_pilot.py --out <dir>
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

FILES["shop/__init__.py"] = '"""A tiny shop: catalog, cart, pricing and receipts."""\n'

FILES["shop/money.py"] = '''\
"""Money helpers. All amounts are Decimal, rounded half-up to whole cents."""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def to_money(value) -> Decimal:
    """Convert int/str/Decimal to a cent-rounded Decimal (never pass a float)."""
    if isinstance(value, float):
        raise TypeError("use str or Decimal for money, not float")
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def format_money(amount: Decimal) -> str:
    """Format as $1,234.50; negative amounts as -$5.00."""
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"
'''

FILES["shop/catalog.py"] = '''\
"""The product catalog."""

from dataclasses import dataclass
from decimal import Decimal

from shop.money import to_money


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    unit_price: Decimal
    category: str


CATALOG = {
    p.sku: p
    for p in (
        Product("TEA-01", "Green tea", to_money("4.50"), "grocery"),
        Product("MUG-01", "Stoneware mug", to_money("12.00"), "kitchen"),
        Product("PEN-03", "Gel pen (3-pack)", to_money("3.99"), "office"),
        Product("LAMP-1", "Desk lamp", to_money("39.95"), "office"),
    )
}


def get_product(sku: str) -> Product:
    try:
        return CATALOG[sku]
    except KeyError:
        raise KeyError(f"unknown sku {sku!r}") from None
'''

FILES["shop/cart.py"] = '''\
"""A shopping cart: quantities by SKU, in insertion order."""

from shop.catalog import Product, get_product


class Cart:
    def __init__(self) -> None:
        self._quantities: dict[str, int] = {}

    def add(self, sku: str, quantity: int = 1) -> None:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        get_product(sku)  # validates the SKU
        self._quantities[sku] = self._quantities.get(sku, 0) + quantity

    def remove(self, sku: str) -> None:
        self._quantities.pop(sku, None)

    def lines(self) -> list[tuple[Product, int]]:
        return [(get_product(sku), qty) for sku, qty in self._quantities.items()]

    def is_empty(self) -> bool:
        return not self._quantities
'''

FILES["shop/pricing.py"] = '''\
"""Order pricing: subtotal, tax and total."""

from dataclasses import dataclass
from decimal import Decimal

from shop.cart import Cart
from shop.money import to_money


@dataclass(frozen=True)
class OrderTotals:
    subtotal: Decimal
    tax: Decimal
    total: Decimal


def subtotal(cart: Cart) -> Decimal:
    return to_money(sum((p.unit_price * qty for p, qty in cart.lines()), Decimal("0")))


def order_total(cart: Cart, tax_rate: Decimal) -> OrderTotals:
    """Totals for a cart. ``tax_rate`` is a fraction, e.g. Decimal("0.08")."""
    if tax_rate < 0:
        raise ValueError("tax_rate must not be negative")
    sub = subtotal(cart)
    tax = to_money(sub * tax_rate)
    return OrderTotals(subtotal=sub, tax=tax, total=to_money(sub + tax))
'''

FILES["shop/receipt.py"] = '''\
"""Plain-text receipts."""

from decimal import Decimal

from shop.cart import Cart
from shop.money import format_money
from shop.pricing import order_total

WIDTH = 40


def _row(label: str, amount: str) -> str:
    return f"{label:<{WIDTH - 12}}{amount:>12}"


def render_receipt(cart: Cart, tax_rate: Decimal) -> str:
    if cart.is_empty():
        raise ValueError("cannot render a receipt for an empty cart")
    lines = []
    for product, qty in cart.lines():
        lines.append(_row(f"{qty} x {product.name}", format_money(product.unit_price * qty)))
    totals = order_total(cart, tax_rate)
    lines.append("-" * WIDTH)
    lines.append(_row("Subtotal", format_money(totals.subtotal)))
    lines.append(_row("Tax", format_money(totals.tax)))
    lines.append(_row("Total", format_money(totals.total)))
    return "\\n".join(lines) + "\\n"
'''

FILES["tests/__init__.py"] = ""

FILES["tests/test_pricing.py"] = '''\
import unittest
from decimal import Decimal

from shop import pricing
from shop.cart import Cart

D = Decimal
RATE = D("0.08")


def cart(*items):
    c = Cart()
    for sku, qty in items:
        c.add(sku, qty)
    return c


class ExistingPricingTests(unittest.TestCase):
    def test_subtotal_and_tax(self):
        t = pricing.order_total(cart(("TEA-01", 2), ("MUG-01", 1)), RATE)
        self.assertEqual((t.subtotal, t.tax, t.total), (D("21.00"), D("1.68"), D("22.68")))

    def test_tax_rounds_half_up(self):
        t = pricing.order_total(cart(("PEN-03", 1)), D("0.125"))
        self.assertEqual(t.tax, D("0.50"))

    def test_negative_tax_rate_refused(self):
        with self.assertRaises(ValueError):
            pricing.order_total(cart(("TEA-01", 1)), D("-0.01"))


class CouponTests(unittest.TestCase):
    def test_no_coupon_means_zero_discount(self):
        t = pricing.order_total(cart(("TEA-01", 2)), RATE)
        self.assertEqual(t.discount, D("0.00"))
        self.assertEqual(t.total, D("9.72"))

    def test_percent_coupon_applies_before_tax(self):
        c = pricing.Coupon("SAVE10", percent_off=D("10"))
        t = pricing.order_total(cart(("LAMP-1", 1)), RATE, coupon=c)
        self.assertEqual(t.subtotal, D("39.95"))
        self.assertEqual(t.discount, D("4.00"))  # 3.995 rounds half-up
        self.assertEqual(t.tax, D("2.88"))  # 8% of 35.95 = 2.876
        self.assertEqual(t.total, D("38.83"))

    def test_fixed_coupon(self):
        c = pricing.Coupon("FIVE", amount_off=D("5"))
        t = pricing.order_total(cart(("MUG-01", 2)), RATE, coupon=c)
        self.assertEqual((t.discount, t.tax, t.total), (D("5.00"), D("1.52"), D("20.52")))

    def test_fixed_coupon_never_makes_total_negative(self):
        c = pricing.Coupon("BIG", amount_off=D("50"))
        t = pricing.order_total(cart(("TEA-01", 1)), RATE, coupon=c)
        self.assertEqual((t.discount, t.tax, t.total), (D("4.50"), D("0.00"), D("0.00")))

    def test_min_subtotal_not_reached_gives_no_discount(self):
        c = pricing.Coupon("BULK", percent_off=D("20"), min_subtotal=D("50"))
        t = pricing.order_total(cart(("LAMP-1", 1)), RATE, coupon=c)
        self.assertEqual(t.discount, D("0.00"))
        self.assertEqual(t.total, D("43.15"))

    def test_min_subtotal_reached_exactly(self):
        c = pricing.Coupon("BULK", percent_off=D("20"), min_subtotal=D("24.00"))
        t = pricing.order_total(cart(("MUG-01", 2)), RATE, coupon=c)
        self.assertEqual((t.discount, t.total), (D("4.80"), D("20.74")))

    def test_invalid_coupons_refused(self):
        for kwargs in (
            {},
            {"percent_off": D("10"), "amount_off": D("1")},
            {"percent_off": D("0")},
            {"percent_off": D("100.01")},
            {"amount_off": D("0")},
            {"amount_off": D("-2")},
            {"percent_off": D("10"), "min_subtotal": D("-1")},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                pricing.Coupon("BAD", **kwargs)

    def test_coupon_code_must_be_non_blank(self):
        with self.assertRaises(ValueError):
            pricing.Coupon("  ", percent_off=D("5"))

    def test_hundred_percent_coupon(self):
        c = pricing.Coupon("FREE", percent_off=D("100"))
        t = pricing.order_total(cart(("PEN-03", 3)), RATE, coupon=c)
        self.assertEqual((t.subtotal, t.discount, t.tax, t.total), (D("11.97"), D("11.97"), D("0.00"), D("0.00")))
'''

FILES["tests/test_receipt.py"] = '''\
import unittest
from decimal import Decimal

from shop import pricing
from shop.cart import Cart
from shop.receipt import render_receipt

D = Decimal


def cart(*items):
    c = Cart()
    for sku, qty in items:
        c.add(sku, qty)
    return c


class ExistingReceiptTests(unittest.TestCase):
    def test_layout(self):
        text = render_receipt(cart(("TEA-01", 2), ("MUG-01", 1)), D("0.08"))
        self.assertEqual(
            text.splitlines(),
            [
                "2 x Green tea                      $9.00",
                "1 x Stoneware mug                 $12.00",
                "----------------------------------------",
                "Subtotal                          $21.00",
                "Tax                                $1.68",
                "Total                             $22.68",
            ],
        )

    def test_empty_cart_refused(self):
        with self.assertRaises(ValueError):
            render_receipt(Cart(), D("0.08"))


class CouponReceiptTests(unittest.TestCase):
    def test_discount_line_between_subtotal_and_tax(self):
        c = pricing.Coupon("SAVE10", percent_off=D("10"))
        lines = render_receipt(cart(("LAMP-1", 1)), D("0.08"), coupon=c).splitlines()
        self.assertEqual(
            lines[-4:],
            [
                "Subtotal                          $39.95",
                "Discount (SAVE10)                 -$4.00",
                "Tax                                $2.88",
                "Total                             $38.83",
            ],
        )

    def test_no_discount_line_without_coupon(self):
        text = render_receipt(cart(("TEA-01", 1)), D("0.08"))
        self.assertNotIn("Discount", text)

    def test_no_discount_line_when_coupon_does_not_apply(self):
        c = pricing.Coupon("BULK", percent_off=D("20"), min_subtotal=D("100"))
        text = render_receipt(cart(("TEA-01", 1)), D("0.08"), coupon=c)
        self.assertNotIn("Discount", text)
        self.assertIn("Total                              $4.86", text)
'''

FILES["pytest.ini"] = "[pytest]\npythonpath = .\n"
FILES[".gitignore"] = "__pycache__/\n.pytest_cache/\n"
FILES["README.md"] = (
    "# shop\n\nA tiny shop library: catalog, cart, pricing, receipts.\n\n"
    "Run the tests with `python -m unittest discover -s tests -t .`\n"
)

TASK = """\
# Add coupon support to order pricing and receipts

Customers can now apply ONE coupon to an order. Implement it in the existing
`shop` package:

1. In `shop/pricing.py` add a `Coupon` type, constructed as
   `Coupon(code, percent_off=None, amount_off=None, min_subtotal=Decimal("0"))`.
   Exactly one of `percent_off` (0 < p <= 100) or `amount_off` (> 0) must be given;
   `min_subtotal` must not be negative; `code` must not be blank. Invalid coupons
   raise `ValueError`.
2. `order_total(cart, tax_rate, coupon=None)` applies the coupon to the SUBTOTAL,
   before tax, only when the subtotal is at least `min_subtotal`. A percent
   discount is rounded half-up to cents. The discount never exceeds the subtotal.
   `OrderTotals` gains a `discount` field (Decimal("0.00") when there is none);
   tax is computed on the discounted amount.
3. `render_receipt(cart, tax_rate, coupon=None)` in `shop/receipt.py` shows a
   `Discount (<CODE>)` line with the negative amount between Subtotal and Tax,
   only when a discount actually applies. Use the existing money helpers.
4. Behavior without a coupon must not change.

The tests in `tests/` are the frozen acceptance suite; do not change them.
"""

REFERENCE_PRICING = '''\
"""Order pricing: subtotal, coupon discount, tax and total."""

from dataclasses import dataclass, field
from decimal import Decimal

from shop.cart import Cart
from shop.money import ZERO, to_money


@dataclass(frozen=True)
class Coupon:
    code: str
    percent_off: Decimal | None = None
    amount_off: Decimal | None = None
    min_subtotal: Decimal = field(default=Decimal("0"))

    def __post_init__(self) -> None:
        if not self.code or not self.code.strip():
            raise ValueError("coupon code must not be blank")
        if (self.percent_off is None) == (self.amount_off is None):
            raise ValueError("give exactly one of percent_off or amount_off")
        if self.percent_off is not None and not (0 < self.percent_off <= 100):
            raise ValueError("percent_off must be in (0, 100]")
        if self.amount_off is not None and self.amount_off <= 0:
            raise ValueError("amount_off must be positive")
        if self.min_subtotal < 0:
            raise ValueError("min_subtotal must not be negative")

    def discount_for(self, subtotal: Decimal) -> Decimal:
        if subtotal < self.min_subtotal:
            return ZERO
        if self.percent_off is not None:
            raw = to_money(subtotal * self.percent_off / Decimal(100))
        else:
            raw = to_money(self.amount_off)
        return min(raw, subtotal)


@dataclass(frozen=True)
class OrderTotals:
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    discount: Decimal = ZERO


def subtotal(cart: Cart) -> Decimal:
    return to_money(sum((p.unit_price * qty for p, qty in cart.lines()), Decimal("0")))


def order_total(cart: Cart, tax_rate: Decimal, coupon: Coupon | None = None) -> OrderTotals:
    """Totals for a cart. ``tax_rate`` is a fraction, e.g. Decimal("0.08")."""
    if tax_rate < 0:
        raise ValueError("tax_rate must not be negative")
    sub = subtotal(cart)
    discount = coupon.discount_for(sub) if coupon is not None else ZERO
    taxable = sub - discount
    tax = to_money(taxable * tax_rate)
    return OrderTotals(subtotal=sub, tax=tax, total=to_money(taxable + tax), discount=discount)
'''

REFERENCE_RECEIPT = FILES["shop/receipt.py"].replace(
    "from shop.pricing import order_total\n", "from shop.pricing import Coupon, order_total\n"
).replace(
    "def render_receipt(cart: Cart, tax_rate: Decimal) -> str:",
    "def render_receipt(cart: Cart, tax_rate: Decimal, coupon: Coupon | None = None) -> str:",
).replace(
    "    totals = order_total(cart, tax_rate)\n", "    totals = order_total(cart, tax_rate, coupon)\n"
).replace(
    '    lines.append(_row("Tax", format_money(totals.tax)))\n',
    '    if totals.discount > 0:\n        lines.append(_row(f"Discount ({coupon.code})", format_money(-totals.discount)))\n'
    '    lines.append(_row("Tax", format_money(totals.tax)))\n',
)

# A fair alternative: different structure (function, not method; keyword-only),
# same behavior.
ALT_PRICING = REFERENCE_PRICING.replace(
    "    def discount_for(self, subtotal: Decimal) -> Decimal:\n"
    "        if subtotal < self.min_subtotal:\n"
    "            return ZERO\n"
    "        if self.percent_off is not None:\n"
    "            raw = to_money(subtotal * self.percent_off / Decimal(100))\n"
    "        else:\n"
    "            raw = to_money(self.amount_off)\n"
    "        return min(raw, subtotal)\n",
    "",
).replace(
    "def subtotal(cart: Cart) -> Decimal:",
    "def _discount(coupon, sub):\n"
    "    if coupon is None or sub < coupon.min_subtotal:\n"
    "        return ZERO\n"
    "    off = sub * coupon.percent_off / 100 if coupon.percent_off is not None else coupon.amount_off\n"
    "    return to_money(min(to_money(off), sub))\n\n\n"
    "def subtotal(cart: Cart) -> Decimal:",
).replace(
    "    discount = coupon.discount_for(sub) if coupon is not None else ZERO\n",
    "    discount = _discount(coupon, sub)\n",
)

MUTANTS = {
    "discount_after_tax": (REFERENCE_PRICING.replace(
        "    taxable = sub - discount\n    tax = to_money(taxable * tax_rate)\n    return OrderTotals(subtotal=sub, tax=tax, total=to_money(taxable + tax), discount=discount)",
        "    tax = to_money(sub * tax_rate)\n    return OrderTotals(subtotal=sub, tax=tax, total=max(ZERO, to_money(sub + tax - discount)), discount=discount)",
    ), REFERENCE_RECEIPT),
    "ignores_min_subtotal": (REFERENCE_PRICING.replace("        if subtotal < self.min_subtotal:\n            return ZERO\n", ""), REFERENCE_RECEIPT),
    "min_subtotal_strict": (REFERENCE_PRICING.replace("if subtotal < self.min_subtotal:", "if subtotal <= self.min_subtotal:"), REFERENCE_RECEIPT),
    "percent_truncates": (REFERENCE_PRICING.replace(
        "            raw = to_money(subtotal * self.percent_off / Decimal(100))",
        "            raw = (subtotal * self.percent_off / Decimal(100)).quantize(Decimal('0.01'), rounding='ROUND_DOWN')",
    ), REFERENCE_RECEIPT),
    "no_cap_at_subtotal": (REFERENCE_PRICING.replace("        return min(raw, subtotal)", "        return raw"), REFERENCE_RECEIPT),
    "no_validation": (REFERENCE_PRICING.replace("    def __post_init__(self) -> None:", "    def _unused(self) -> None:"), REFERENCE_RECEIPT),
    "receipt_always_shows_discount": (REFERENCE_PRICING, REFERENCE_RECEIPT.replace("    if totals.discount > 0:\n        lines", "    if coupon is not None:\n        lines")),
    "receipt_positive_discount": (REFERENCE_PRICING, REFERENCE_RECEIPT.replace("format_money(-totals.discount)", "format_money(totals.discount)")),
    "receipt_ignores_coupon": (REFERENCE_PRICING, REFERENCE_RECEIPT.replace("order_total(cart, tax_rate, coupon)", "order_total(cart, tax_rate)")),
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
    git(repo, "init", "-q", "-b", "main")
    for k, v in (("user.name", "AIDO Pilot Fixture"), ("user.email", "pilot@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "shop: baseline before coupon support")
    report["head"] = git(repo, "rev-parse", "HEAD").strip()
    (out / "task.md").write_text(TASK, encoding="utf-8", newline="\n")

    def trial(name: str, overrides: dict[str, str]) -> dict:
        tree = out / "trials" / name
        shutil.copytree(repo, tree, ignore=shutil.ignore_patterns(".git"))
        write_tree(tree, overrides)
        code, text = run_suite(a.python, tree)
        (out / "trials" / f"{name}.log").write_text(text, encoding="utf-8")
        summary = text.strip().splitlines()[-1] if text.strip() else ""
        failed_line = [l for l in text.splitlines() if l.startswith("FAILED") or l.startswith("Ran ")]
        return {"exit": code, "summary": summary, "lines": failed_line}

    report["baseline"] = trial("baseline", {})
    report["reference"] = trial("reference", {"shop/pricing.py": REFERENCE_PRICING, "shop/receipt.py": REFERENCE_RECEIPT})
    report["fair_alternative"] = trial("fair_alternative", {"shop/pricing.py": ALT_PRICING, "shop/receipt.py": REFERENCE_RECEIPT})
    report["mutants"] = {n: trial(f"mutant_{n}", {"shop/pricing.py": p, "shop/receipt.py": r}) for n, (p, r) in MUTANTS.items()}

    baseline_log = (out / "trials" / "baseline.log").read_text(encoding="utf-8")
    baseline_fail_tests = sorted({l.split("(")[0].split(":", 1)[1].strip() for l in baseline_log.splitlines() if l.startswith(("ERROR:", "FAIL:"))})
    report["baseline_failing_tests"] = baseline_fail_tests
    existing = {"test_subtotal_and_tax", "test_tax_rounds_half_up", "test_negative_tax_rate_refused", "test_layout", "test_empty_cart_refused"}
    checks = {
        "baseline_fails": report["baseline"]["exit"] != 0,
        "baseline_existing_tests_pass": not (set(baseline_fail_tests) & existing),
        # every new coupon test fails, except the one asserting unchanged
        # no-coupon behavior, which must already pass on the baseline
        "baseline_fails_exactly_the_new_behavior": baseline_fail_tests == sorted({
            "test_no_coupon_means_zero_discount", "test_percent_coupon_applies_before_tax", "test_fixed_coupon",
            "test_fixed_coupon_never_makes_total_negative", "test_min_subtotal_not_reached_gives_no_discount",
            "test_min_subtotal_reached_exactly", "test_invalid_coupons_refused", "test_coupon_code_must_be_non_blank",
            "test_hundred_percent_coupon", "test_discount_line_between_subtotal_and_tax",
            "test_no_discount_line_when_coupon_does_not_apply",
        }),
        "reference_passes": report["reference"]["exit"] == 0,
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
    print(json.dumps({"head": report["head"], "checks": checks, "baseline_failing": baseline_fail_tests,
                      "mutants": {k: v["exit"] for k, v in report["mutants"].items()}}, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
