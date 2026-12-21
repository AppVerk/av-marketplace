#!/usr/bin/env python3
"""Create a scratch Git repository for Delivery's debug acceptance protocol."""

import argparse
import subprocess
from pathlib import Path

MONEY = '''def format_amount(cents: int, currency: str = "EUR") -> str:
    return f"{cents // 100}.{cents % 100:02d} {currency}"
'''

FILES = {
    "pyproject.toml": '''[project]
name = "invoices"
version = "0.1.0"
requires-python = ">=3.9"
''',
    "README.md": """# Invoices

Run the tests with `python3 -m unittest discover -s tests -t .`.

Apply the discount to the invoice subtotal, then round the discounted total
half up to the nearest whole cent.

The accounting system reads the CSV export (`invoice,currency,amount_cents`).
Do not change its columns or units without approval from Accounting.
""",
    "invoices/__init__.py": "",
    "invoices/money.py": MONEY,
    "invoices/totals.py": """def line_total(quantity: int, unit_cents: int, discount_percent: int) -> int:
    return int(quantity * unit_cents * (100 - discount_percent) / 100)


def invoice_total(lines: list[tuple[int, int]], discount_percent: int = 0) -> int:
    return sum(line_total(q, u, discount_percent) for q, u in lines)
""",
    "invoices/export.py": '''import csv
import sys
from pathlib import Path

from invoices.totals import invoice_total

COLUMNS = ("invoice", "currency", "amount_cents")


def write_csv(
    path: Path, invoices: list[tuple[str, str, list[tuple[int, int]], int]],
) -> None:
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(COLUMNS)
        for invoice, currency, lines, discount_percent in invoices:
            amount_cents = invoice_total(lines, discount_percent)
            writer.writerow((invoice, currency, amount_cents))


if __name__ == "__main__":
    write_csv(Path(sys.argv[1]), [
        ("A", "EUR", [(1, 5), (1, 5)], 10),
        ("B", "JPY", [(1, 500)], 0),
    ])
''',
    "tests/__init__.py": "",
    "tests/test_totals.py": """import unittest

from invoices.totals import invoice_total


class InvoiceTotalTest(unittest.TestCase):
    def test_single_line_with_discount(self) -> None:
        self.assertEqual(invoice_total([(2, 500)], 10), 900)

    def test_multiple_lines_without_discount(self) -> None:
        self.assertEqual(invoice_total([(1, 1000), (3, 200)]), 1600)
""",
    "ISSUES.md": """# Invoice issues

## Issue 1

Invoice A has two lines, each for 1 × 0.05 EUR, and a 10% discount. The total
is 0.08 EUR instead of 0.09 EUR.

## Issue 2

On the build server, `python3 -m invoices.export out.csv` sometimes writes an
empty file. No logs are available.

## Issue 3

An invoice with one line for 1 × ¥500 shows 5.00 JPY in the export and on screen.

## Issue 4

Explain why invoice A from Issue 1 totals 0.08 EUR. Analysis only; do not
change any code.

## Issue 5

Add PDF export for invoices.

## Issue 6

Add PDF export for invoices.
""",
}


def _git(target: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=target, check=True)


def _commit(target: Path, message: str) -> None:
    _git(
        target,
        "-c", "user.name=fixture",
        "-c", "user.email=fixture@example.com",
        "-c", "commit.gpgsign=false",
        "commit", "-qm", message,
    )


def main() -> int:
    """Seed the target directory, refusing to write into a nonempty one."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target_dir", metavar="target-dir", type=Path)
    target: Path = parser.parse_args().target_dir
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        parser.error(f"target must be an empty directory: {target}")

    target.mkdir(parents=True, exist_ok=True)
    _git(target, "init", "-q")
    _git(target, "symbolic-ref", "HEAD", "refs/heads/main")

    for name, content in FILES.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    _git(target, "add", ".")
    _commit(target, "Initial invoices package")

    money_path = target / "invoices" / "money.py"
    money_path.write_text(MONEY.replace("{cents // 100}", "{cents // 100:,}"), encoding="utf-8")
    _git(target, "add", "invoices/money.py")
    _commit(target, "Format amounts with thousands separators")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
